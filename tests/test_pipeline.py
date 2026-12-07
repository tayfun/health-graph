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
        "intervention": "Herpes zoster vaccine", "intervention_kind": "vaccine",
        "intervention_mesh": None, "condition": "dementia", "condition_mesh": None,
        "relation": "prevention",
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

    def extract(self, title, abstract, interventions, conditions, mesh=None):
        assert "Creatine" in interventions
        assert "Dementia" in conditions and "Vascular dementia" in conditions
        assert mesh in ([], ["Aspirin", "Dementia"])  # only one test's study has terms
        return Extraction(design="natural_experiment", sample_size=280000, claims=[
            make_claim(),
            # Not seeded: created, and tied to the study's MeSH term if it has one.
            make_claim(intervention="aspirin", intervention_kind="drug",
                       intervention_mesh="Aspirin", condition_mesh="Dementia"),
            make_claim(intervention="Knee surgery", intervention_kind="other"),  # out of scope
            make_claim(intervention="Placebo", intervention_kind="drug"),  # a comparison group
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
    main, _ = repo.upsert_study(db, study("A natural experiment", pmid="1", mesh=[
        {"code": "D001241", "name": "Aspirin", "major": True},
        {"code": "D003704", "name": "Dementia", "major": False}]))
    repo.upsert_study(db, study("A survey of attitudes", pmid="2"))
    repo.upsert_study(db, study("Please refuse", pmid="3"))
    repo.upsert_study(db, {"title": "Registered trial", "source": "ctgov", "nct_id": "NCT1",
                           "abstract": "Summary.", "has_results": False, "design": "rct"})
    repo.upsert_study(db, {"title": "No abstract", "source": "medrxiv"})

    llm = FakeLLM()
    assert steps.triage(db, llm) == {"relevant": 1, "irrelevant": 3, "skipped": 1}
    assert steps.triage(db, llm) == {"relevant": 0, "irrelevant": 0, "skipped": 1}

    assert steps.extract(db, llm) == {"studies": 1, "claims": 3, "dropped": 5, "skipped": 0}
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

    aspirin = repo.get_record(db, Linker(db, "intervention").find("Aspirin"))
    assert aspirin["kind"] == "drug" and aspirin["name"] == "Aspirin"
    assert aspirin["xrefs"] == [{"system": "mesh", "code": "D001241"}]
    assert len(repo.claims_for_pair(db, aspirin["id"], dementia)) == 1
    # The seeded Dementia already has a MeSH code, which is left as it was.
    assert len(repo.get_record(db, dementia)["xrefs"]) == 1

    done = {"links": 3, "conditions_removed": 0, "interventions_removed": 0}
    assert steps.aggregate(db) == done
    assert steps.aggregate(db) == done
    (link,) = repo.links_for(db, zoster)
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
    assert "Dementia" in repo.known_terms(db, "condition", seed.condition_names(), "fake/v1")
    unused = repo.upsert_condition(db, "Muscular Strength")
    assert "Muscular Strength" not in repo.known_terms(db, "condition", ["Dementia"], "fake/v0")
    assert repo.known_terms(db, "intervention", ["Creatine"], "fake/v0") == [
        "Aspirin", "Creatine", "Herpes zoster vaccine"]
    assert repo.known_terms(db, "intervention", ["Creatine"], "fake/v1") == ["Creatine"]
    idle = repo.upsert_intervention(db, "Ibuprofen", "drug")

    # A newer prompt re-extracts only when asked.
    assert steps.extract(db, NewerFakeLLM())["studies"] == 0
    assert steps.extract(db, NewerFakeLLM(), redo=True)["studies"] == 1
    assert repo.get_record(db, sid)["extractor"] == "fake/v1"
    assert steps.extract(db, NewerFakeLLM(), redo=True)["studies"] == 0

    # Aggregation removes conditions no claim uses, but keeps the seeded ones.
    assert steps.aggregate(db) == {"links": 3, "conditions_removed": 1,
                                   "interventions_removed": 1}
    assert repo.get_record(db, unused) is None and repo.get_record(db, idle) is None
    assert len(repo.list_terms(db, "intervention")) == len(seed.intervention_names()) + 1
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
        def duplicates(self, names, seeded, table):
            if table == "intervention":
                assert "Creatine" in names and "Creatine" in seeded
                return Duplicates(groups=[])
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

    # Interventions merge the same way.
    buffered = repo.upsert_intervention(db, "Buffered creatine", "supplement")
    repo.replace_claims(db, study_id, [{
        "intervention": buffered, "condition": muscle, "relation": "treatment",
        "direction": "beneficial", "quote": "Creatine had no effect on blood pressure.",
        "confidence": 0.9, "extractor": "fake/v0"}])
    with pytest.raises(SystemExit, match="seeded"):
        steps.merge(db, "Creatine", "Buffered creatine")
    assert steps.merge(db, "buffered creatine", "Creatine")["claims_moved"] == 1
    assert Linker(db, "intervention").find("Buffered creatine") == creatine
    assert [link["condition"] for link in repo.links_for(db, creatine)] == [muscle]
    assert Linker(db, "condition").find("Seizures") == Linker(db, "condition").find("Epilepsy")
    assert normalise("Idiopathic inflammatory myopathies") == normalise(
        "idiopathic inflammatory myopathy")
    assert normalise("Diabetes mellitus") == "diabete mellitus"  # "us" is not a plural
    assert normalise("Osteoporosis") == "osteoporosis"
    linker = Linker(db, "condition")
    assert repo.get_record(db, linker.find_or_create("α-synucleinopathy"))["name"] == (
        "α-synucleinopathy")
    assert repo.get_record(db, linker.find_or_create("gout"))["name"] == "Gout"


def test_mesh_ties_names_together(db):
    seed.apply(db)
    drugs = Linker(db, "intervention")
    mesh = {"code": "D000098860", "name": "Tirzepatide"}
    tirzepatide = drugs.find_or_create("tirzepatide", mesh, "drug")
    # Another name for the same MeSH term lands on the same record, as a synonym.
    assert drugs.find_or_create("Mounjaro", mesh, "drug") == tirzepatide
    assert Linker(db, "intervention").find("mounjaro") == tirzepatide
    assert repo.get_record(db, tirzepatide)["synonyms"] == ["Mounjaro"]

    conditions = Linker(db, "condition")
    diabetes, dementia = conditions.find("Type 2 diabetes"), conditions.find("Dementia")
    assert conditions.find_or_create(
        "Adult-onset diabetes", {"code": "D003924", "name": "Diabetes Mellitus, Type 2"}
    ) == diabetes
    # A known name wins over the MeSH term, and keeps the code it has.
    alzheimer = {"code": "D000544", "name": "Alzheimer Disease"}
    assert conditions.find_or_create("dementia", alzheimer) == dementia
    assert repo.get_record(db, dementia)["xrefs"] == [{"system": "mesh", "code": "D003704"}]
    # A record without a code takes the first one it is seen with.
    gout = conditions.find_or_create("Gout")
    assert repo.get_record(db, gout)["xrefs"] == []
    assert conditions.find_or_create("gout", {"code": "D006073", "name": "Gout"}) == gout
    assert repo.get_record(db, gout)["xrefs"] == [{"system": "mesh", "code": "D006073"}]
    assert Linker(db, "condition").find_or_create("Gouty arthritis", {"code": "D006073"}) == gout


def test_all_runs_every_step_until_nothing_is_waiting(db, monkeypatch, capsys):
    from types import SimpleNamespace

    from pipelines import run

    seed.apply(db)
    for n in range(3):
        repo.upsert_study(db, study(f"Trial {n}", pmid=str(n)))
    monkeypatch.setattr(run.steps, "ingest", lambda db, limit, only: {"Creatine": {"newest": 0}})
    monkeypatch.setattr(run.steps, "add_mesh", lambda db: {"without_mesh": 0, "updated": 0})
    monkeypatch.setattr("extract.llm.Claude", FakeLLM)
    run.run_all(db, SimpleNamespace(limit=2, only=None, top=None, details=False, redo=False))

    out = capsys.readouterr().out
    steps_out, _, summary = out.partition("\nSummary\n")
    printed = [line.split(":")[0] for line in steps_out.splitlines() if line]
    # The limit of two is lifted: each step does all three studies in one run, then
    # runs once more and finds nothing left. Describe has one new intervention.
    assert printed == ["schema", "seed", "ingest", "mesh", *["triage"] * 2, *["extract"] * 2,
                       *["describe"] * 2, "aggregate"]
    assert repo.studies_by_triage(db, "pending") == []
    assert repo.studies_to_extract(db) == []
    assert repo.counts(db)["link"] == 3
    # The summary has a line for each step, the total, and what the run added.
    lines = [" ".join(line.split()) for line in summary.splitlines()]
    assert [line.split()[0] for line in lines[:9]] == [*run.PIPELINE, "total"]
    assert "triage 0 s 3 relevant, 0 irrelevant, 0 skipped" in lines
    assert any(line.startswith("extract 0 s 9 claims from 3 studies") for line in lines)
    assert "claims 9 +9" in lines and "studies 3" in lines


def test_an_unreadable_answer_is_declined():
    from types import SimpleNamespace

    import pydantic
    import pytest

    from extract.llm import Declined, _ask
    from extract.schema import Triage

    def cut_off(**request):
        pydantic.TypeAdapter(Triage).validate_json('{"relevant": true, "reas')

    with pytest.raises(Declined, match="unreadable"):
        _ask(cut_off, model="any")
    with pytest.raises(Declined, match="max_tokens"):
        _ask(lambda **request: SimpleNamespace(stop_reason="max_tokens", parsed_output=None))
    answer = SimpleNamespace(stop_reason="end_turn", parsed_output="parsed")
    assert _ask(lambda **request: answer) == "parsed"


def test_took():
    from pipelines.progress import took

    assert [took(s) for s in (4.4, 185, 4320)] == ["4 s", "3 min 05 s", "1 h 12 min"]


def test_status_bar():
    from pipelines.progress import BAR_CELLS, Progress, bar_text

    text = bar_text("extract", 125, 500, "studies", elapsed=60)
    assert text == f"extract {'━' * 6}{'─' * (BAR_CELLS - 6)}  25%  125 of 500 studies  about 3 min left"
    assert bar_text("mesh", 0, 2000, "studies", 0).endswith("  0%  0 of 2,000 studies")
    assert bar_text("triage", 9, 9, "studies", 5).endswith("100%  9 of 9 studies")
    assert len(bar_text("extract", 1, 500, "studies", 60, columns=30)) == 29
    # Without a terminal there is no bar, and nothing breaks.
    with Progress("citations", 400, noun="papers", foldable=False) as progress:
        progress.tick(200)
        progress.tick(400)
        progress.report("stored", "A paper")
    assert progress.done == 401
