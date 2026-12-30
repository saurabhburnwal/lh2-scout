"""Fictional evidence checks. Scores describe documented coverage, independently of fit."""

import json

import pytest
from assessment_cases import COMPANY, MIXED
from fastapi.testclient import TestClient
from test_mutations import _exercise

from scout import judge
from scout.web import app


def evidence():
    return [dict(r, page_text=r["passage"]) for r in json.loads(COMPANY)["evidence"]]


def decision(*passages, fit="INVESTIGATE"):
    ticket = json.loads(MIXED)["opportunities"][2]
    ticket.update(fit=fit, facts=[])
    rows = []
    for i, passage in enumerate(passages, 1):
        eid = f"E{i:02}"
        rows.append(
            {
                "id": eid,
                "passage": passage,
                "page_text": passage,
                "method": "playwright",
                "source_group": "vendor",
            }
        )
        ticket["facts"].append({"claim": passage, "evidence_ids": [eid]})
    raw = json.dumps({"opportunities": [ticket], "abstention": None})
    return judge.parse(raw, rows)["opportunities"][0]


def factors(item):
    return {f["key"]: f for f in item["scorecard"]["factors"]}


def test_mixed_coverage_is_specific_to_each_opportunity():
    synthetic, tickets, videos = judge.parse(MIXED, evidence())["opportunities"]
    for item in (synthetic, tickets, videos):
        card = item["scorecard"]
        cited = {eid for fact in item["facts"] for eid in fact["evidence_ids"]}
        assert [f["weight"] for f in card["factors"]] == [25, 20, 15, 10, 10, 10, 10]
        for f in card["factors"]:
            assert f["reason"]
            assert bool(f["evidence_ids"]) == (f["state"] != "unknown")
            assert set(f["evidence_ids"]) <= cited
        assert 0 <= card["score"] <= card["covered_weight"] <= 100
    assert factors(synthetic)["rights"]["state"] == "unknown"
    assert factors(synthetic)["utility"]["state"] == "supported"
    assert factors(tickets)["quality"]["state"] == "partial"
    assert factors(videos)["rights"]["state"] == "restricted"
    assert videos["scorecard"]["blockers"] and not synthetic["scorecard"]["blockers"]
    assert [item["fit"] for item in (synthetic, tickets, videos)] == [
        "PRIORITIZE",
        "INVESTIGATE",
        "DEPRIORITIZE",
    ]


@pytest.mark.parametrize(
    "terms",
    [
        "We process tagged support tickets for the sole purpose of providing the service.",
        "We will not use tagged support tickets for model training.",
        "We do not license tagged support tickets to third parties.",
    ],
)
def test_scoped_use_restriction_stops_priority_and_supports_a_negative(terms):
    assert decision(terms, fit="PRIORITIZE")["fit"] == "INVESTIGATE"
    item = decision(terms, fit="DEPRIORITIZE")
    assert item["fit"] == "DEPRIORITIZE"
    assert factors(item)["rights"]["state"] == "restricted"
    assert factors(item)["partnership"]["state"] == "unknown"


def test_unknown_rights_and_rate_limits_do_not_become_scale_or_permission():
    item = decision(
        "We support CSV export of tagged support tickets at up to 5,000 tickets per day."
    )
    assert factors(item)["access"]["state"] == "supported"
    assert factors(item)["scale"]["state"] == "unknown"
    assert factors(item)["rights"]["state"] == "unknown"
    assert factors(item)["partnership"]["state"] == "unknown"


def test_unanswered_questions_cannot_establish_a_restriction():
    item = decision("The support team tags incoming support tickets before routing.")
    row = {"passage": item["facts"][0]["claim"] + " Why are support tickets not licensed?"}
    card = judge.scorecard(item, {"E01": row})
    assert not card["blockers"]
    assert not judge._has_barrier(row["passage"], {"support", "ticket"})


def test_step_history_is_partial_utility_until_the_outcome_is_documented():
    partial = decision("We record each support ticket run with the status of every step.")
    steps = decision("We log each support ticket run with the history of every step.")
    generic = decision("Our team can guide customers through each support ticket step.")
    for item in (partial, steps):
        assert factors(item)["utility"]["state"] == "partial"
    assert factors(generic)["utility"]["state"] == "unknown"


def test_cited_volume_and_licensing_do_not_promote_the_verdict():
    item = decision(
        "Our proprietary archive contains 2 million tagged support tickets.",
        "We license tagged support tickets for external model training.",
    )
    dimensions = factors(item)
    assert dimensions["scale"]["evidence_ids"] == ["E01"]
    assert dimensions["proprietary"]["evidence_ids"] == ["E01"]
    assert dimensions["rights"]["evidence_ids"] == ["E02"]
    assert dimensions["partnership"]["evidence_ids"] == ["E02"]
    assert item["fit"] == "INVESTIGATE" and item["confidence"] == "MEDIUM"


def test_full_coverage_cannot_override_an_explicit_access_barrier():
    item = decision(
        "The proprietary archive contains 300,000 tagged support tickets.",
        "We license tagged support tickets for external model training.",
        "Reviewers verified the resolution labels on support tickets.",
        "Tagged support tickets cannot be exported.",
        fit="PRIORITIZE",
    )
    assert item["scorecard"]["score"] == 100
    assert factors(item)["access"]["state"] == "restricted"
    assert item["scorecard"]["blockers"]
    assert item["fit"] == "INVESTIGATE"


@pytest.mark.parametrize(
    "sentence",
    [
        "We supply software licenses to employees who respond to support tickets.",
        "We license software from vendors to help organize incoming support tickets.",
        "We could offer support tickets for external AI training if authorized.",
        "Our support tickets are available for internal model training only.",
    ],
)
def test_no_inference_of_external_rights_from_software_or_internal_use(sentence):
    item = decision(sentence)
    assert factors(item)["rights"]["state"] != "supported"
    assert factors(item)["partnership"]["state"] == "unknown"


def test_unrelated_clauses_do_not_supply_independent_support():
    rows = evidence()
    reply = json.loads(MIXED)
    text = (
        "A new blog post discusses synthetic sessions. "
        "Its newsletter also shares expected screens and UI action histories for sponsors."
    )
    rows[1].update(passage=text, page_text=text)
    reply["opportunities"][1]["facts"][1]["claim"] = text.split(". ")[0]
    item = judge.parse(json.dumps(reply), rows)["opportunities"][0]
    assert item["confidence"] == "MEDIUM"


def test_production_restrictions_do_not_leak_to_synthetic_sessions():
    rows = evidence()
    rows[0]["passage"] += " Third-party training is prohibited for customer production sessions."
    rows[0]["page_text"] = rows[0]["passage"]
    item = judge.parse(MIXED, rows)["opportunities"][0]
    assert item["fit"] == "PRIORITIZE"
    assert not item["scorecard"]["blockers"]


def test_new_named_records_do_not_inherit_pronoun_scope():
    rows = evidence()
    rows[0]["passage"] += " These unrelated customer videos cannot be licensed."
    rows[0]["page_text"] = rows[0]["passage"]
    item = judge.parse(MIXED, rows)["opportunities"][0]
    assert item["fit"] == "PRIORITIZE" and not item["scorecard"]["blockers"]
    rows[0]["passage"] = evidence()[0]["passage"] + " These records cannot be licensed."
    rows[0]["page_text"] = rows[0]["passage"]
    item = judge.parse(MIXED, rows)["opportunities"][0]
    assert item["fit"] == "INVESTIGATE" and item["scorecard"]["blockers"]


def test_production_replay_is_not_corroboration_of_synthetic_replay():
    rows = evidence()
    reply = json.loads(MIXED)
    text = "Our analysts replayed customer production sessions against expected screens."
    rows[1].update(passage=text, page_text=text)
    reply["opportunities"][1]["facts"][1]["claim"] = text
    item = judge.parse(json.dumps(reply), rows)["opportunities"][0]
    assert item["confidence"] == "MEDIUM"
    assert factors(item)["utility"]["evidence_ids"] == ["E01"]


def test_abstention_must_not_append_an_unrelated_sentence():
    text = (
        "Our platform does not capture customer production sessions, historical logs, "
        "dashboard metrics, issue resolutions, reviews, or recordings for analysis."
    )
    docs = [{"id": "E01", "method": "playwright", "passage": text, "page_text": text}]
    reason = text + " Great minds think alike."
    raw = {
        "opportunities": [],
        "abstention": {
            "reason": reason,
            "evidence_ids": ["E01"],
            "follow_up": "Which recurring workflow captures outcome labels?",
        },
        "browser_observation": {"target": "abstention", "id": "E01", "claim": reason},
    }
    with pytest.raises(judge.InvalidOutput, match="abstention.reason"):
        judge.parse(json.dumps(raw), docs)


def test_score_is_local_reproducible_and_does_not_reward_repetition():
    text = "The archive contains 400,000 support tickets."
    single = decision(text)["scorecard"]
    duplicate = decision(text, text)["scorecard"]
    assert single["score"] == duplicate["score"] == single["covered_weight"] == 10
    reply = json.loads(MIXED)
    reply["opportunities"][1]["scorecard"] = {"score": 100}
    with pytest.raises(judge.InvalidOutput):
        judge.parse(json.dumps(reply), evidence())


def test_explicit_prohibition_is_a_blocker_even_with_an_export():
    item = decision(
        "Administrators can export tagged support tickets.",
        "These tagged support tickets cannot be licensed for training.",
        fit="PRIORITIZE",
    )
    assert item["fit"] == "INVESTIGATE"
    assert factors(item)["access"]["state"] == "supported"
    assert factors(item)["rights"]["evidence_ids"] == ["E02"]
    assert item["scorecard"]["blockers"]


def test_legacy_projection_is_read_only_and_matches_persisted_cards(database):
    detail, sheet, request = _exercise(database, MIXED)
    assert sheet[4] == 3
    assert "scorecard" not in request["generationConfig"]["responseJsonSchema"]["$defs"]
    legacy = []
    for saved in detail["opportunities"]:
        legacy.append({k: v for k, v in saved.items() if k != "scorecard"})
    database.execute("UPDATE assessments SET opportunities=%s::jsonb", (json.dumps(legacy),))
    with TestClient(app) as client:
        projected = client.get("/companies/" + detail["id"]).json()
    assert projected["opportunities"] == detail["opportunities"]
    assert (
        database.execute("SELECT opportunities FROM assessments").fetchone()["opportunities"]
        == legacy
    )


def test_scorecard_does_not_borrow_adjacent_sentences_or_uncited_sources():
    rows = evidence()
    rows[0]["passage"] += " We license support tickets for external model training."
    rows[0]["page_text"] = rows[0]["passage"]
    item = judge.parse(MIXED, rows)["opportunities"][0]
    assert factors(item)["rights"]["state"] == "unknown"
