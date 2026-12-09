"""Budgeted OpenAI-compatible transport. The caller must validate every output."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import tempfile
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


PROMPT_VERSION = "phase2-1"
DEFAULT_BASE = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-6-luna"
MAX_OUTPUT = 2500
MAX_RESPONSE = 2_000_000
MILLION = Decimal(1_000_000)


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(data):
    return sha256(canonical(data).encode()).hexdigest()


def atomic_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(canonical(data) + "\n")
            out.flush()
            os.fsync(out.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


class BudgetExceeded(RuntimeError):
    pass


class ProviderError(RuntimeError):
    def __init__(self, code, *, stop=False):
        super().__init__(code)
        self.code, self.stop = code, stop


@dataclass(frozen=True, repr=False)
class Config:
    api_key: str
    base_url: str
    model: str
    input_per_million: Decimal
    output_per_million: Decimal

    @classmethod
    def from_env(cls, *, require_key=False):
        key = os.environ.get("LLM_API_KEY", "").strip()
        base = os.environ.get("LLM_BASE_URL", DEFAULT_BASE).strip().rstrip("/")
        model = os.environ.get("LLM_MODEL", DEFAULT_MODEL).strip()
        url = urlsplit(base)
        if (url.scheme != "https" or not url.hostname or url.username or url.password or url.query or
                url.fragment or not model or len(model) > 128):
            raise ValueError("Invalid LLM_BASE_URL or LLM_MODEL")
        if require_key and not key:
            raise ValueError("LLM_API_KEY is not configured in this process")
        a = os.environ.get("LLM_INPUT_USD_PER_MTOK")
        b = os.environ.get("LLM_OUTPUT_USD_PER_MTOK")
        if a is None and b is None and base == DEFAULT_BASE and model == DEFAULT_MODEL:
            # Standard, short-context pricing as documented 2026-12-08.
            a, b = "0.10", "0.50"
        if a is None or b is None:
            raise ValueError("Set both LLM_INPUT_USD_PER_MTOK and LLM_OUTPUT_USD_PER_MTOK for this endpoint/model")
        try:
            rates = Decimal(a), Decimal(b)
        except InvalidOperation as exc:
            raise ValueError("Invalid token price configuration") from exc
        if any(not x.is_finite() or x <= 0 for x in rates):
            raise ValueError("Token prices must be finite and positive")
        return cls(key, base, model, *rates)

    def estimate(self, body):
        # Byte count is deliberately conservative relative to token counts. Reject
        # very large requests rather than entering a higher price tier unnoticed.
        upper_input = len(canonical(body).encode()) + 2048
        if upper_input > 255_000:
            raise ValueError("Request is too large for the short-context budget policy")
        return self.cost(upper_input, body["max_completion_tokens"]) * Decimal("1.25")

    def cost(self, input_tokens, output_tokens):
        return (self.input_per_million * input_tokens + self.output_per_million * output_tokens) / MILLION


class Budget:
    """Atomic reservations cover concurrent dispatch and unknown billed attempts."""

    def __init__(self, cap):
        self.cap = None if cap is None else Decimal(str(cap))
        if self.cap is not None and (not self.cap.is_finite() or self.cap < 0):
            raise ValueError("Budget must be finite and nonnegative")
        self.spent = self.reserved = self.uncertain = Decimal(0)
        self.input_tokens = self.output_tokens = self.calls = self.cache_hits = 0
        self._lock = threading.Lock()

    def reserve(self, amount):
        with self._lock:
            if self.cap is not None and self.spent + self.uncertain + self.reserved + amount > self.cap:
                raise BudgetExceeded("budget reservation would exceed cap")
            self.reserved += amount
            self.calls += 1

    def finish(self, reservation, config, usage):
        with self._lock:
            self.reserved -= reservation
            if usage is not None:
                prompt, output = usage.get("prompt_tokens"), usage.get("completion_tokens")
                if type(prompt) is int and type(output) is int and min(prompt, output) >= 0:
                    self.input_tokens += prompt
                    self.output_tokens += output
                    self.spent += config.cost(prompt, output)
                    return
            self.uncertain += reservation

    def hit(self):
        with self._lock:
            self.cache_hits += 1

    def receipt(self):
        return {
            "budget_usd": None if self.cap is None else str(self.cap), "estimated_billed_usd": str(self.spent),
            "unreported_usage_reserve_usd": str(self.uncertain),
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "api_calls": self.calls, "cache_hits": self.cache_hits,
        }


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Prevent ever forwarding authorization credentials to a different endpoint.
        return None


def request_json(config, body):
    opener = build_opener(NoRedirect())
    request = Request(
        config.base_url + "/chat/completions",
        data=canonical(body).encode(),
        headers={"Authorization": "Bearer " + config.api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(request, timeout=70) as response:
            data = response.read(MAX_RESPONSE + 1)
    except HTTPError as exc:
        raise ProviderError(f"http_{exc.code}", stop=exc.code in {400, 401, 403, 404, 429}) from None
    except (URLError, TimeoutError, OSError):
        raise ProviderError("provider_transport") from None
    if len(data) > MAX_RESPONSE:
        raise ProviderError("oversized_response")
    try:
        result = json.loads(data)
        item = result["choices"][0]
        usage = result.get("usage")
        if item["finish_reason"] != "stop":
            return None, usage, "incomplete_or_filtered_response"
        try:
            payload = json.loads(item["message"]["content"], parse_constant=lambda _: None)
            return payload, usage, None
        except (TypeError, ValueError):
            return None, usage, "response_is_not_json"
    except (IndexError, KeyError, TypeError, ValueError):
        raise ProviderError("invalid_provider_response") from None


class Extractor:
    def __init__(self, root, config, budget, transport=request_json):
        self.config, self.budget, self.transport = config, budget, transport
        self.cache = root / ".cache/extractions"
        self.stopped = threading.Event()

    def call(self, document, taxonomy_hash, system, prompt, *, stage, attempt, response_schema=None):
        body = {
            "model": self.config.model, "max_completion_tokens": MAX_OUTPUT,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": canonical(prompt)}],
            "store": False,
        }
        if response_schema is not None:
            if response_schema.get("strict") is not True:
                raise ValueError("Structured extraction requires a strict schema")
            body["response_format"] = {"type": "json_schema", "json_schema": response_schema}
            body["max_completion_tokens"] = 8000
        if self.config.model.startswith("gpt-6"):
            body["reasoning_effort"] = "none"
        key = digest([
            document["doc_text_hash"], document["parser_version"], PROMPT_VERSION,
            taxonomy_hash, self.config.model, self.config.base_url, stage, attempt, digest(body),
        ])
        file = self.cache / f"{key}.json"
        journal = self.cache / "accounting" / f"{key}.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.with_suffix(".lock").open("a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if file.is_file():
                receipt = json.loads(file.read_text())
                if receipt.get("key") != key:
                    raise ValueError("Extraction cache key mismatch")
                self.budget.hit()
                return receipt["payload"], receipt["error"]
            if journal.is_file():
                raise ProviderError("prior_incomplete_request_requires_manual_review")
            if self.stopped.is_set():
                raise ProviderError("provider_already_stopped", stop=True)
            reservation = self.config.estimate(body)
            self.budget.reserve(reservation)
            usage = None
            # Persist before dispatch so a killed process does not lose its billing audit.
            atomic_json(journal, {"key": key, "state": "reserved_before_dispatch", "reserved_usd": str(reservation)})
            try:
                payload, usage, error = self.transport(self.config, body)
            except ProviderError as exc:
                if exc.stop:
                    self.stopped.set()
                raise
            finally:
                self.budget.finish(reservation, self.config, usage)
            tokens = {}
            for field in ("prompt_tokens", "completion_tokens"):
                count = usage.get(field) if isinstance(usage, dict) else None
                if type(count) is int and count >= 0:
                    tokens[field] = count
            atomic_json(file, {"key": key, "payload": payload, "error": error, "usage": tokens or None})
            atomic_json(journal, {"key": key, "state": "response_received", "reserved_usd": str(reservation),
                                  "usage": tokens or None})
            return payload, error
