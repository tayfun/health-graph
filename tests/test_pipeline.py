"""End-to-end pipeline run on the embedded database with a stand-in for the model."""

import pytest

from db import repo
from extract.llm import Declined
from extract.schema import ExtractedClaim, Extraction, Triage
from extract.validate import quote_in_text
from ontology import seed
from ontology.linker import Linker
from pipelines import steps

ABSTRACT = (
    "BACKGROUND: Herpes zoster may be linked to dementia.\n"
    "RESULTS: Receiving the zoster vaccine reduced the probability of a new dementia "
    "diagnosis over a follow-up period of seven years by 3.5 percentage points.\n"
    "Creatine had no effect on blood pressure."
)


def make_claim(**changes):
    base = {
        "intervention": "Herpes zoster vaccine", "condition": "dementia", "relation": "prevention",
        "direction": "beneficial",
        "quote": "Receiving the zoster vaccine reduced the probability of a new dementia\n"
              "diagnosis over a follow-up period of seven years by 3.5 percentage points.",
        "explanation": "People just old enough to get the vaccine got dementia less often.",
        "outcome": "new dementia diagnosis", "population": None, "dose": None, "effect_measure": "RD",
        "effect_value": -3.5, "ci_low": None, "ci_high": None, "p_value": 7.0, "confidence": 1.4,
    }
    return ExtractedClaim(**{**base, **changes})


class FakeLLM:
    extractor = "fake/v0"

    def triage(self, title, abstract):
        if "refuse" in title:
            raise Declined("refusal")
        return Triage(relevant="survey" not in title, reason="test")

    def describe(self, name, kind=None):
        if name == "Refuse me":
            raise Declined("refusal")
        return f"About {name}."

    def extract(self, title, abstract, interventions, conditions):
        assert "Creatine" in interventions
        assert "Dementia" in conditions and "Vascular dementia" in conditions
        return Extraction(design="natural_experiment", sample_size=280000, claims=[
            make_claim(),
            make_claim(intervention="Aspirin"),                       # not tracked
            make_claim(quote="The vaccine prevents dementia in everyone."),  # invented
            make_claim(condition="Adverse Events"),                      # not a condition
            make_claim(condition="Injection-site pain"),                 # expected reaction
            make_claim(intervention="creatine supplementation", condition="High blood pressure",
                       direction="no_effect", relation="treatment",
                       quote="Creatine had no effect on blood pressure.", p_value=0.4),
        ])


def study(title, **extra):
    return {"title": title, "source": "pubmed", "abstract": ABSTRACT, **extra}


def test_quote_matching():
    assert quote_in_text("reduced the  probability of a new\ndementia diagnosis", ABSTRACT)
    assert quote_in_text('"Creatine had no effect on blood pressure."', ABSTRACT)
    assert not quote_in_text("reduced the probability of dementia diagnosis", ABSTRACT)
    assert not quote_in_text("dementia", ABSTRACT)  # too short to be evidence


def test_pipeline(db):
    seed.apply(db)
    main, _ = repo.upsert_study(db, study("A natural experiment", pmid="1"))
    repo.upsert_study(db, study("A survey of attitudes", pmid="2"))
    repo.upsert_study(db, study("Please refuse", pmid="3"))
    repo.upsert_study(db, {"title": "Registered trial", "source": "ctgov", "nct_id": "NCT1",
                           "abstract": "Summary.", "has_results": False, "design": "rct"})
    repo.upsert_study(db, {"title": "No abstract", "source": "medrxiv"})

    llm = FakeLLM()
    assert steps.triage(db, llm) == {"relevant": 1, "irrelevant": 3, "skipped": 1}
    assert steps.triage(db, llm) == {"relevant": 0, "irrelevant": 0, "skipped": 1}

    assert steps.extract(db, llm) == {"studies": 1, "claims": 2, "dropped": 4, "skipped": 0}
    assert steps.extract(db, llm) == {"studies": 0, "claims": 0, "dropped": 0, "skipped": 0}

    row = repo.get_record(db, main)
    assert row["design"] == "natural_experiment" and row["sample_size"] == 280000
    assert row["extractor"] == "fake/v0"

    zoster = repo.search(db, "shingles")["intervention"][0]["id"]
    dementia = repo.search(db, "dementia")["condition"][0]["id"]
    (stored,) = repo.claims_for_pair(db, zoster, dementia)
    assert stored["confidence"] == 1.0 and "p_value" not in stored  # clamped, out of range dropped
    assert "\n" not in stored["quote"] and stored["extractor"] == "fake/v0"
    assert stored["explanation"].startswith("People just old enough")
    assert stored["study_title"] == "A natural experiment"

    assert steps.aggregate(db) == {"links": 2, "conditions_removed": 0}
    assert steps.aggregate(db) == {"links": 2, "conditions_removed": 0}
    (link,) = repo.links_for(db, dementia)
    assert link["evidence_grade"] == "low" and link["direction"] == "beneficial"
    assert link["design_counts"] == {"natural_experiment": 1}
    # "High blood pressure" resolved to the seeded Hypertension record via its synonym.
    names = {l["condition_name"] for l in repo.all_links(db)}
    assert names == {"Dementia", "Hypertension"}


def test_existing_design_is_kept(db):
    seed.apply(db)
    sid, _ = repo.upsert_study(db, study("Trial", pmid="1", design="rct", sample_size=40))
    steps.triage(db, FakeLLM())
    steps.extract(db, FakeLLM())
    row = repo.get_record(db, sid)
    assert row["design"] == "rct" and row["sample_size"] == 40
    repo.mark_extracted(db, sid)  # no design or size supplied
    assert repo.get_record(db, sid)["design"] == "rct"


def test_describe(db):
    seed.apply(db)
    # Seeded terms come with hand-written descriptions.
    assert repo.missing_descriptions(db, "intervention") == []
    assert repo.missing_descriptions(db, "condition") == []
    assert repo.get_record(db, repo.upsert_condition(db, "Dementia"))["description"].startswith(
        "When a person's brain")

    # Conditions created during extraction get one from the model.
    new = repo.upsert_condition(db, "Muscle strength")
    repo.upsert_condition(db, "Refuse me")
    assert steps.describe(db, FakeLLM()) == {"described": 1, "skipped": 1}
    assert repo.get_record(db, new)["description"] == "About Muscle strength."
    assert steps.describe(db, FakeLLM()) == {"described": 0, "skipped": 1}


class NewerFakeLLM(FakeLLM):
    extractor = "fake/v1"


def test_redo_and_prune(db):
    seed.apply(db)
    sid, _ = repo.upsert_study(db, study("A natural experiment", pmid="1"))
    steps.triage(db, FakeLLM())
    steps.extract(db, FakeLLM())

    # Only claims from the current extractor feed the known conditions.
    assert "Dementia" in repo.known_conditions(db, seed.condition_names(), "fake/v1")
    unused = repo.upsert_condition(db, "Muscular Strength")
    assert "Muscular Strength" not in repo.known_conditions(db, ["Dementia"], "fake/v0")

    # A newer prompt re-extracts only when asked.
    assert steps.extract(db, NewerFakeLLM())["studies"] == 0
    assert steps.extract(db, NewerFakeLLM(), redo=True)["studies"] == 1
    assert repo.get_record(db, sid)["extractor"] == "fake/v1"
    assert steps.extract(db, NewerFakeLLM(), redo=True)["studies"] == 0

    # Aggregation removes conditions no claim uses, but keeps the seeded ones.
    assert steps.aggregate(db)["conditions_removed"] == 1
    assert repo.get_record(db, unused) is None
    assert repo.get_record(db, repo.upsert_condition(db, "Migraine")) is not None
    assert len(repo.list_terms(db, "condition")) == len(seed.condition_names())


def test_merge_and_duplicates(db):
    from extract.schema import DuplicateGroup, Duplicates
    from ontology.linker import normalise

    seed.apply(db)
    cramps = repo.upsert_condition(db, "Leg cramps")
    muscle = Linker(db, "condition").find("Muscle cramps")
    creatine = Linker(db, "intervention").find("Creatine")
    study_id, _ = repo.upsert_study(db, study("Creatine and cramps"))
    repo.replace_claims(db, study_id, [{
        "intervention": creatine, "condition": cramps, "relation": "treatment",
        "direction": "beneficial", "quote": "Creatine had no effect on blood pressure.",
        "confidence": 0.9, "extractor": "fake/v0"}])

    class Tidy:
        def duplicates(self, names, seeded):
            assert "Leg cramps" in names and "Dementia" in seeded
            return Duplicates(groups=[
                DuplicateGroup(keep="Muscle cramps", merge=["Leg cramps", "No such name"],
                               reason="Same thing."),
                DuplicateGroup(keep="Dementia", merge=["dementia"], reason="Itself."),
            ])

    assert steps.duplicates(db, Tidy()) == [
        {"merge": "Leg cramps", "into": "Muscle cramps", "reason": "Same thing."}]
    assert repo.get_record(db, cramps) is not None  # suggestions change nothing

    with pytest.raises(SystemExit, match="seeded"):
        steps.merge(db, "Dementia", "Muscle cramps")
    with pytest.raises(SystemExit, match="No condition"):
        steps.merge(db, "Fits", "Muscle cramps")
    result = steps.merge(db, "leg cramps", "Muscle cramps")
    assert result["claims_moved"] == 1 and result["links"] == 1
    assert Linker(db, "condition").find("Leg cramps") == muscle
    assert [link["condition"] for link in repo.links_for(db, creatine)] == [muscle]
    assert Linker(db, "condition").find("Seizures") == Linker(db, "condition").find("Epilepsy")
    assert normalise("Idiopathic inflammatory myopathies") == normalise(
        "idiopathic inflammatory myopathy")
    assert normalise("Diabetes mellitus") == "diabete mellitus"  # "us" is not a plural
    assert normalise("Osteoporosis") == "osteoporosis"
    linker = Linker(db, "condition")
    assert repo.get_record(db, linker.find_or_create_condition("α-synucleinopathy"))["name"] == (
        "α-synucleinopathy")
    assert repo.get_record(db, linker.find_or_create_condition("gout"))["name"] == "Gout"
