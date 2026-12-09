import pytest

from report_catalog import portal_models, read_catalog
from report_excerpt import editorial_excerpt
from report_resolution import technical_excerpt


@pytest.mark.parametrize("noise", [
    "> [!Tip] > For users seeking managed, scalable inference, use [Qwen Cloud](https://example.test).",
    "Training ........................................................................................ 7",
    "LongCat-Video Technical Report Contents 1 Introduction 3 2 Method 4 2.1 Pipeline . . . . . . . . 4",
    "[Model Details](#model-details) · [Model Sources](#model-sources) · [Uses](#uses)",
    "[GitHub](https://example.test) · [Evaluation](#evaluation) · [Usage](#usage)",
    "*Equal contribution. †Corresponding authors. author@example.test",
])
def test_boilerplate_is_not_an_excerpt(noise):
    assert editorial_excerpt(noise) == ""


def test_prose_preserves_markup_contents_and_punctuation():
    body = ("<!-- ignore this -->\n> **Text model** uses *simple training* and "
            "[optimized layers](https://example.test/a_(b)). Run " + chr(96) + "eval" + chr(96) + " &amp; compare. -->")
    assert editorial_excerpt(body) == "Text model uses simple training and optimized layers. Run eval & compare."
    assert editorial_excerpt("A token from model_base_v2.") == "A token from model_base_v2."


def test_resolver_moves_past_alert_and_toc_to_real_technical_prose():
    real = ("We present a reasoning model architecture with reproducible training and evaluation protocols "
            "designed to assess technical benchmarks on varied workloads.")
    body = ("---\nlibrary_name: demo\n---\n\n> [!TIP]\n> Managed inference is available.\n\n"
            "[Model Details](#model-details) · [Evaluation](#evaluation)\n\n"
            "## Actual model details\n" + real)
    assert technical_excerpt(body) == real


def test_published_catalog_preserves_source_and_uses_real_sico_abstract():
    rows = read_catalog()
    source = next(r for r in rows if r["model"] == "Sico-GUI-9B")
    before = source["report"]["highlights"]
    actual = {m["model"]: m["highlights"] for m in portal_models(rows)["models"]}
    assert actual["Sico-GUI-9B"].startswith("We introduce Sico-GUI1, a framework")
    assert "Equal contribution" in before and source["report"]["highlights"] == before
    assert actual["DR-Tulu2-4B"] == ""
    assert actual["Qwen4-A3B"] == ""
    assert actual["LongCat-Video-Avatar-1.6"] == ""


def test_generated_card_excerpts_contain_no_truncated_markdown_after_cleanup():
    for model in portal_models(read_catalog())["models"]:
        prose = model["highlights"]
        assert not any(mark in prose for mark in ("**", "> [!", "](", "-->", chr(96))), model["model"]


def test_publisher_community_preface_is_not_a_technical_abstract():
    preface = ("Since the release of Qwen3.8-Flash-Next, the community has embraced the Qwen4 architecture "
               "with remarkable creativity. Built for efficient inference, the Qwen4 architecture has already "
               "found its way into a wide range of new use cases through community-driven work.")
    statement = "The new checkpoint uses a sparse expert layer and was measured with fixed token budgets."
    assert editorial_excerpt(preface) == ""
    assert editorial_excerpt(preface + "\n\n" + statement) == statement
