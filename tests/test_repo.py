import pytest
from surrealdb import RecordID
from surrealdb.errors import SurrealError

from db import repo


def _seed(db):
    zoster = repo.upsert_intervention(
        db, "Recombinant zoster vaccine", "vaccine", ["Shingrix", "shingles vaccine"]
    )
    ad = repo.upsert_condition(db, "Alzheimer's disease", ["Alzheimer disease"], broader=["Dementia"])
    study, _ = repo.upsert_study(
        db, {"title": "A natural experiment", "source": "pubmed", "pmid": "1", "doi": "10.1/ABC"}
    )
    return zoster, ad, study


def _claim(zoster, ad, **extra):
    return {
        "intervention": zoster,
        "condition": ad,
        "relation": "prevention",
        "direction": "beneficial",
        "quote": "reduced dementia diagnoses",
        "confidence": 0.9,
        "extractor": "test",
        **extra,
    }


class _Dropping:
    """A connection that drops under the nth statement it is given, after running it
    or before, and works again afterwards."""

    def __init__(self, db, nth, applied):
        self.db, self.left, self.applied = db, nth, applied

    def query(self, sql, params=None):
        self.left -= 1
        if self.left:
            return self.db.query(sql, params)
        from types import SimpleNamespace

        from surrealdb.errors import ConnectionUnavailableError

        def execute():
            if self.applied:
                self.db.query(sql, params).execute()
            raise ConnectionUnavailableError("WebSocket connection closed")
        return SimpleNamespace(execute=execute)


@pytest.mark.parametrize("applied", [False, True])
def test_a_dropped_connection_is_retried_without_storing_twice(db, monkeypatch, applied):
    monkeypatch.setattr("db.client.time.sleep", lambda seconds: None)
    zoster, ad, study = _seed(db)
    paper = {"title": "Another", "source": "pubmed", "pmid": "2"}
    for nth in (1, 2):  # the search for the study, then the statement that creates it
        dropping = _Dropping(db, nth, applied)
        assert repo.upsert_study(dropping, {**paper, "pmid": str(nth + 1)})[1]
    assert repo.counts(db)["study"] == 3
    for nth in (1, 2, 3):  # the delete, and each of the two claims
        claims = [_claim(zoster, ad), _claim(zoster, ad, relation="treatment")]
        assert repo.replace_claims(_Dropping(db, nth, applied), study, claims) == 2
        assert repo.counts(db)["claim"] == 2


def test_retries_do_not_multiply_and_give_up(monkeypatch):
    from surrealdb.errors import TransportTimeoutError

    from db import client

    waits = []
    monkeypatch.setattr(client.time, "sleep", waits.append)
    calls = []

    def away():
        calls.append(1)
        raise TransportTimeoutError("not back within 30s")

    with pytest.raises(TransportTimeoutError):
        client.retry(lambda: client.retry(away))
    assert waits == list(client.RETRY_WAITS) and len(calls) == len(waits) + 1


def test_slug():
    assert repo.slug("Alzheimer's disease") == "alzheimers_disease"
    assert repo.slug("  BPC-157 ") == "bpc_157"


def test_upserts_are_idempotent(db):
    _seed(db)
    _seed(db)
    assert repo.counts(db) == {"intervention": 1, "condition": 2, "study": 1, "claim": 0, "link": 0}
    parents = db.query("SELECT VALUE ->subtype_of->condition.name FROM condition:alzheimers_disease").execute()[0]
    assert parents == [["Dementia"]]


def test_study_dedup_merges_identifiers(db):
    first, created = repo.upsert_study(db, {"title": "T", "source": "pubmed", "pmid": "9"})
    assert created
    repo.set_triage(db, first, "relevant")
    # Same paper from another source, matched by PMID, adds the DOI.
    second, created = repo.upsert_study(
        db, {"title": "Other title", "source": "europepmc", "pmid": "9", "doi": "10.5/XyZ"}
    )
    assert not created and second == first
    row = repo.get_record(db, first)
    assert row["doi"] == "10.5/xyz" and row["title"] == "T" and row["triage"] == "relevant"
    assert repo.find_study(db, doi="10.5/XYZ") == first


def test_studies_without_identifiers_do_not_collide(db):
    repo.upsert_study(db, {"title": "A", "source": "medrxiv"})
    repo.upsert_study(db, {"title": "B", "source": "medrxiv"})
    assert repo.counts(db)["study"] == 2


def test_schema_rejects_bad_data(db):
    zoster, ad, study = _seed(db)
    with pytest.raises(SurrealError):
        repo.upsert_intervention(db, "Thing", "gadget")
    with pytest.raises(SurrealError):
        repo.upsert_study(db, {"title": "T", "source": "pubmed", "bogus": 1})
    with pytest.raises(SurrealError):  # empty quote
        repo.replace_claims(db, study, [_claim(zoster, ad, quote="  ")])
    with pytest.raises(SurrealError):  # condition does not exist
        repo.replace_claims(db, study, [_claim(zoster, RecordID("condition", "nope"))])


def test_claims_links_and_search(db):
    zoster, ad, study = _seed(db)
    assert repo.replace_claims(db, study, [_claim(zoster, ad), _claim(zoster, ad)]) == 2
    assert repo.replace_claims(db, study, [_claim(zoster, ad)]) == 1
    assert repo.counts(db)["claim"] == 1

    rows = repo.claims_with_studies(db)
    assert rows[0]["intervention"] == zoster and rows[0]["study_id"] == study

    link = {
        "intervention": zoster, "condition": ad, "evidence_grade": "low",
        "direction": "beneficial", "claim_count": 1, "study_count": 1,
        "design_counts": {"natural_experiment": 1}, "is_emerging": True,
        "recent_study_count": 1,
    }
    repo.replace_links(db, [link])
    repo.replace_links(db, [link])
    assert repo.counts(db)["link"] == 1
    got = repo.links_for(db, ad)[0]
    assert got["intervention_name"] == "Recombinant zoster vaccine"
    assert got["design_counts"] == {"natural_experiment": 1}
    assert len(repo.emerging_links(db)) == 1
    assert repo.claims_for_pair(db, zoster, ad)[0]["study_title"] == "A natural experiment"

    assert [r["id"] for r in repo.search(db, "shingles")["intervention"]] == [zoster]
    assert [r["id"] for r in repo.search(db, "alzheimer")["condition"]] == [ad]
    assert repo.search(db, "creatine") == {"intervention": [], "condition": []}


def test_merge_term(db):
    zoster, ad, study = _seed(db)
    alz = repo.upsert_condition(db, "Alzheimer dementia", ["AD dementia"],
                                broader=["Dementia"], description="Old words.")
    repo.replace_claims(db, study, [_claim(zoster, alz, outcome="diagnosis")])
    with pytest.raises(ValueError):
        repo.merge_term(db, alz, zoster)
    assert repo.merge_term(db, alz, ad) == 1
    assert repo.get_record(db, alz) is None
    rows = repo.claims_for_pair(db, zoster, ad)
    assert len(rows) == 1 and rows[0]["outcome"] == "diagnosis"
    assert rows[0]["study"] == study
    merged = repo.get_record(db, ad)
    assert {"Alzheimer disease", "Alzheimer dementia", "AD dementia"} <= set(merged["synonyms"])
    assert merged["description"] == "Old words."  # filled only because it had none
    parents = db.query("SELECT VALUE out FROM subtype_of WHERE in = $c",
                       {"c": ad}).execute()[0]
    assert parents == [RecordID("condition", "dementia")]
    # Seeding again adds to the synonyms instead of replacing them.
    repo.upsert_condition(db, "Alzheimer's disease", ["Alzheimer disease"])
    assert "Alzheimer dementia" in repo.get_record(db, ad)["synonyms"]
    with pytest.raises(LookupError):
        repo.merge_term(db, alz, ad)
