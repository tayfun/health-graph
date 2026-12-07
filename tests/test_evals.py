import json

from db import repo
from evals.extraction import CASES, kept_claims
from evals.score import Got, case_id, score_case, stability, totals
from extract.schema import Extraction
from ontology import seed
from ontology.linker import Linker
from tests.test_pipeline import ABSTRACT, make_claim

CASE = {
    "pmid": "1",
    "findings": [
        {"intervention": "Creatine", "condition": ["Patellar tendinopathy", "Tendinopathy"],
         "direction": ["beneficial"], "weak": True},
        {"intervention": "Creatine", "condition": ["Muscle strength"],
         "direction": ["no_effect"]},
        {"intervention": "Creatine", "condition": ["Exercise performance"],
         "direction": ["beneficial"], "required": False},
    ],
    "not": ["Injection-site pain"],
}


def got(condition, direction="beneficial", confidence=0.9, intervention="Creatine"):
    return Got(intervention, condition, direction, confidence)


def test_perfect_case():
    result = score_case(CASE, [got("tendinopathy", confidence=0.4),
                               got("Muscle strength", "no_effect")])
    assert result.perfect
    t = totals([result])
    assert (t.recall, t.precision, t.direction, t.weak) == (1, 1, 1, 1)


def test_mistakes_are_counted():
    result = score_case(CASE, [
        got("Patellar tendinopathy", confidence=0.8),   # should be a weak hint
        got("Exercise performance", "harmful"),         # optional, but wrong direction
        got("Injection-site pain", "harmful"),          # never allowed
        got("Fatigue"),                                 # not expected
        got("Muscle strength", intervention="Magnesium"),  # wrong intervention
    ])
    assert [f.label for f in result.missed] == ["Creatine > Muscle strength"]
    assert [f.label for f in result.wrong_direction] == ["Creatine > Exercise performance"]
    assert [f.label for f in result.wrong_weak] == ["Creatine > Patellar tendinopathy"]
    assert [c.condition for c in result.forbidden] == ["Injection-site pain"]
    assert [c.condition for c in result.extras] == ["Fatigue", "Muscle strength"]
    t = totals([result])
    assert t.recall == 0.5 and t.precision == 2 / 5 and t.direction == 0.5 and t.weak == 0
    assert not result.perfect


def test_conflicting_duplicates_fail_the_direction():
    result = score_case(CASE, [got("Muscle strength", "no_effect"),
                               got("Muscle strength", "beneficial")])
    assert result.findings[1].direction_ok is False


def test_empty_case_and_errors():
    none = {"pmid": "2", "findings": []}
    assert score_case(none, []).perfect
    assert not score_case(none, [got("Growth")]).perfect
    failed = score_case(CASE, [], error="declined")
    assert not failed.perfect and len(failed.missed) == 2


def test_stability():
    one = [score_case(CASE, [got("Muscle strength", "no_effect")])]
    same = [score_case(CASE, [got("muscle strength", "no_effect")])]
    other = [score_case(CASE, [got("Muscle strength", "beneficial")])]
    assert stability([one, same]) == 1
    assert stability([one, same, other]) == 0


def test_kept_claims_match_the_pipeline(db):
    seed.apply(db)
    interventions, conditions = Linker(db, "intervention"), Linker(db, "condition")
    names = {r["id"]: r["name"] for t in ("intervention", "condition")
             for r in repo.list_terms(db, t)}
    extraction = Extraction(design=None, sample_size=None, claims=[
        make_claim(intervention="creatine", condition="blood pressure",
                   quote="Creatine had no effect on blood pressure.", direction="no_effect"),
        make_claim(condition="Adverse Events"),
        make_claim(quote="Invented text that is not in the abstract."),
        make_claim(intervention="Aspirin", intervention_kind="drug"),  # not seeded: not scored
        make_claim(intervention="Creatine", condition="Brand new condition",
                   quote="Creatine had no effect on blood pressure."),
    ])
    kept, dropped = kept_claims(extraction, ABSTRACT, interventions, conditions, names)
    assert [(g.intervention, g.condition) for g in kept] == [
        ("Creatine", "Hypertension"), ("Creatine", "Brand new condition")]
    assert len(dropped) == 3
    assert not any(r["name"] == "Brand new condition"
                   for r in repo.list_terms(db, "condition"))


def test_test_set_is_well_formed():
    cases = json.loads(CASES.read_text())["cases"]
    ids = [case_id(c) for c in cases]
    assert len(ids) == len(set(ids)) >= 25
    directions = {"beneficial", "harmful", "no_effect", "mixed"}
    tracked = {"Creatine", "Magnesium", "Herpes zoster vaccine", "Omega-3 fatty acids"}
    for case in cases:
        assert case.get("why"), case_id(case)
        for f in case["findings"]:
            assert f["intervention"] in tracked
            assert f["condition"] and set(f["direction"]) <= directions
            assert set(f) <= {"intervention", "condition", "direction", "weak", "required"}
