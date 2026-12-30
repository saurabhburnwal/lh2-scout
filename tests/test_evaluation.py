"""Offline fixtures for the benchmark. No website, sheet, provider, or DB."""

import json

import pytest

from evaluation import benchmark
from scout.discovery import Blocked, Page, public_url


def test_predeclared_indicators_are_public_and_distinct():
    cases = benchmark.cases()
    assert len(cases) == len({c["company"] for c in cases}) == 20
    assert len({c["url"] for c in cases}) == 20
    holdout = benchmark.cases(benchmark.HOLDOUT)
    assert len(holdout) == 8
    assert len({c["company"] for c in cases + holdout}) == 28
    for case in cases + holdout:
        assert case["url"].startswith("https://")
        assert public_url(case["url"]) == case["url"]
        assert case["focus"] and len(case["required_patterns"].split(";")) >= 2


def test_indicator_ranks_require_one_real_contiguous_passage():
    patterns = "audit logs?;180 days"
    page = Page("https://example.org", "", "Audit logs are stored for 180 days.")
    assert benchmark.rank(page, patterns, ["Audit logs", "180 days"]) is None
    assert benchmark.rank(page, patterns, ["Imagined audit logs covering 180 days"]) is None
    assert benchmark.rank(page, patterns, ["Audit logs", page.text]) == 2


def test_capture_and_measure_keep_failures_and_never_print_raw_text(tmp_path, monkeypatch):
    signals = benchmark.cases()[:4]
    monkeypatch.setattr(benchmark, "cases", lambda manifest: signals)
    lines = [
        "Shutterstock entered into a training data agreement with OpenAI for image records.",
        "Other data is retained for an unspecified and potentially long period.",
        "Shutterstock licensed data for a 3D model.",
    ]

    def fetch(url, budget, *, allowed_site):
        if url == signals[3]["url"]:
            raise Blocked("Source HTTP 403")
        assert allowed_site
        return Page(
            url, "fixture", lines[next(i for i, c in enumerate(signals) if c["url"] == url)]
        )

    monkeypatch.setattr(benchmark, "http_page", fetch)
    dest = tmp_path / "snapshot.json"
    benchmark.capture(dest)
    with pytest.raises(FileExistsError):
        benchmark.capture(dest)
    monkeypatch.setattr(benchmark, "http_page", lambda *args: pytest.fail("Replay used network"))
    monkeypatch.setattr(benchmark, "_passages", lambda p: [p.text] if "OpenAI" in p.text else [])
    report = benchmark.measure(dest)
    assert report["total"] == 4 and report["top_two"] == 1
    assert [row["result"] for row in report["cases"]] == [
        "top_two",
        "absent",
        "miss",
        "unavailable",
    ]
    assert "Source HTTP 403" in json.dumps(report)
    assert all(line not in json.dumps(report) for line in lines)
    with pytest.raises(ValueError, match="manifest"):
        benchmark.measure(dest, benchmark.HOLDOUT)


def test_assessment_metrics_distinguish_partial_and_absent_review():
    data = [
        {
            "id": "one",
            "status": "COMPLETE",
            "evidence": [
                {"id": "E01", "source_group": "vendor.example"},
                {"id": "E02", "source_group": "vendor.example"},
                {"id": "E03", "source_group": "partner.example"},
            ],
            "opportunities": [
                {
                    "dataset": "traces",
                    "fit": "INVESTIGATE",
                    "facts": [
                        {"evidence_ids": ["E01"]},
                        {"evidence_ids": ["E02"]},
                    ],
                },
                {
                    "dataset": "tests",
                    "fit": "PRIORITIZE",
                    "facts": [
                        {"evidence_ids": ["E01", "E03"]},
                    ],
                },
            ],
            "elapsed_ms": 4000,
            "duplicate_writes": 2,
        },
        {"id": "two", "status": "PROVIDER_ERROR"},
        {"id": "three", "status": "INSUFFICIENT_EVIDENCE"},
    ]
    metrics = benchmark.assess(
        data,
        [
            {"id": "one", "dataset": "traces", "expected_fit": "DEPRIORITIZE", "support": "YN"},
            {"id": "three", "dataset": "", "expected_fit": "INSUFFICIENT_EVIDENCE", "support": ""},
            {"id": "missing", "dataset": "logs", "expected_fit": "PRIORITIZE", "support": ""},
        ],
    )
    assert metrics["fit_agreement"] == {"count": 1, "of": 2, "rate": 0.5}
    assert metrics["unmatched_labels"] == metrics["unlabelled_predictions"] == 1
    assert metrics["claim_support"] == {"count": 1, "of": 2, "rate": 0.5}
    assert metrics["unreviewed_claims"] == 1
    assert metrics["multiple_source_groups"] == {"count": 1, "of": 2, "rate": 0.5}
    assert metrics["provider_error"]["of"] == metrics["decision_or_abstention"]["of"] == 3
    assert metrics["provider_error"]["count"] == 1
    assert metrics["decision_or_abstention"]["count"] == 2
    assert metrics["mean_elapsed_ms"] == 4000
    assert metrics["timed_assessments"] == 1
    assert metrics["duplicate_writes"] == 2
    assert metrics["write_audits"] == 1


def test_review_missing_data_is_unscored():
    report = benchmark.assess([], [])
    for metric in ("fit_agreement", "claim_support", "multiple_source_groups", "provider_error"):
        assert report[metric]["rate"] is None
    assert report["mean_elapsed_ms"] is None and report["duplicate_writes"] is None


def test_review_rejects_duplicate_labels_or_fabricated_claim_reviews():
    label = {"id": "a", "dataset": "logs", "expected_fit": "INVESTIGATE", "support": ""}
    with pytest.raises(ValueError, match="uplicate"):
        benchmark.assess([], [label, label])
    with pytest.raises(ValueError, match="support"):
        benchmark.assess([], [{**label, "support": "YY"}])


def test_review_cli_does_not_relay_saved_text(tmp_path, monkeypatch, capsys):
    observations = tmp_path / "sanitized.json"
    observations.write_text(
        json.dumps(
            [
                {
                    "id": "row-a",
                    "status": "COMPLETE",
                    "evidence": [{"id": "E01", "source_group": "repository.example"}],
                    "opportunities": [
                        {
                            "dataset": "Internal material",
                            "fit": "INVESTIGATE",
                            "facts": [{"evidence_ids": ["E01"]}],
                        }
                    ],
                }
            ]
        )
    )
    labels = tmp_path / "labels.csv"
    labels.write_text("id,dataset,expected_fit,support\nrow-a,internal material,INVESTIGATE,?\n")
    monkeypatch.setattr(
        "sys.argv", ["benchmark", "review", str(observations), "--labels", str(labels)]
    )
    benchmark.main()
    output = capsys.readouterr().out
    assert "Internal material" not in output and "row-a" not in output
    report = json.loads(output)
    assert report["fit_agreement"]["rate"] == 1
    assert report["claim_support"]["rate"] is None and report["unreviewed_claims"] == 1


def test_measure_runs_production_selector_on_offline_page(tmp_path, monkeypatch):
    manifest = tmp_path / "fixture.csv"
    manifest.write_text(
        "company,focus,url,required_patterns\n"
        "Example,permission,https://example.org/,submissions;sole purpose\n"
    )
    text = (
        "The team grants a limited license over user submissions for the sole purpose of "
        "providing the requested service."
    )
    monkeypatch.setattr(
        benchmark, "http_page", lambda *a, **kw: Page("https://example.org/", "", text)
    )
    snapshot = tmp_path / "snapshot.json"
    benchmark.capture(snapshot, manifest)
    result = benchmark.measure(snapshot, manifest)
    assert result["top_two"] == 1
    assert result["target_found"] == result["available"] == result["total"] == 1


def test_review_rejects_citations_missing_from_assessment():
    item = {
        "dataset": "recordings",
        "fit": "INVESTIGATE",
        "facts": [{"evidence_ids": ["E02"]}],
    }
    with pytest.raises(ValueError, match="unresolved citation"):
        benchmark.assess([{"id": "one", "status": "COMPLETE", "opportunities": [item]}], [])


def test_corrupt_snapshot_cannot_substitute_another_publisher(tmp_path, monkeypatch):
    manifest = tmp_path / "fixture.csv"
    manifest.write_text(
        "company,focus,url,required_patterns\n"
        "Example,permission,https://example.org/,history;duration\n"
    )
    other = Page("https://another.example.org.uk/", "fixture", "text")
    monkeypatch.setattr(benchmark, "http_page", lambda *args, **kwargs: other)
    snapshot = tmp_path / "snapshot.json"
    benchmark.capture(snapshot, manifest)
    with pytest.raises(ValueError, match="another case"):
        benchmark.measure(snapshot, manifest)
