from copy import deepcopy

import pytest

from report_observatory import DATA, load
from report_observatory_research import build
from report_observatory_topics import build as build_topics, render


def test_question_register_stays_separate_from_observations():
    topics = load(DATA / "topics.json")
    corpus = load(DATA / "corpus.json")
    ledger = load(DATA / "experiments.json")
    questions = load(DATA / "research-questions.json")
    draft = build_topics(topics, corpus, b"catalog", ledger=ledger, questions=questions)
    control = build_topics(topics, corpus, b"catalog", ledger=ledger)
    assert draft["experiments"] == control["experiments"]
    assert draft["topics"] == control["topics"]
    assert draft["research_register"]["counts"] == {
        "proposals": 10, "by_topic": {"inference-efficiency": 5, "agent-evaluation": 5}, "primary_sources": 9,
    }
    assert draft["research_register"]["policy"]["state"] == "draft_not_run"
    html = render(draft)
    assert html.count('id="rq-') == 10
    assert "Not a forecast, backtest, or result" in html


def test_claim_promotion_and_broken_evidence_are_rejected():
    topics = load(DATA / "topics.json")["topics"]
    questions = load(DATA / "research-questions.json")
    for field, value, message in [
        ("status", "result", "remain proposals"),
        ("evidence_cases", ["unknown-case"], "Unknown or duplicate"),
        ("evidence_cases", ["step-adr"], "outside topic"),
        ("related_work", [], "Missing or unknown"),
        ("outcome", 1, "unexpected or missing"),
    ]:
        edited = deepcopy(questions)
        edited["questions"][0][field] = value
        with pytest.raises(ValueError, match=message):
            build(edited, topics)
