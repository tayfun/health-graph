from fastapi.testclient import TestClient

from api.app import app
from db import repo
from ontology import seed
from pipelines import steps
from tests.test_pipeline import FakeLLM, study


def test_api(db):
    seed.apply(db)
    repo.upsert_study(db, study("A natural experiment", pmid="1", url="https://example.org/1"))
    steps.triage(db, FakeLLM())
    steps.extract(db, FakeLLM())
    steps.aggregate(db)

    app.state.db = db
    with TestClient(app) as client:
        assert client.get("/api/stats").json()["link"] == 2
        assert "Health Graph" in client.get("/").text

        found = client.get("/api/search", params={"q": "shingles"}).json()
        assert found["intervention"][0]["id"] == "herpes_zoster_vaccine"
        assert client.get("/api/search", params={"q": "x"}).status_code == 422
        # Half-typed words match too, exact names first.
        found = client.get("/api/search", params={"q": "magnes"}).json()
        assert [row["name"] for row in found["intervention"]] == ["Magnesium"]
        found = client.get("/api/search", params={"q": "dementia"}).json()
        assert found["condition"][0]["name"] == "Dementia" and len(found["condition"]) == 3

        terms = client.get("/api/terms").json()
        names = [row["name"] for row in terms["intervention"]]
        assert names == sorted(names, key=str.lower) or names == sorted(names)
        assert {"Creatine", "Herpes zoster vaccine", "Magnesium"} <= set(names)
        kinds = {row["name"]: row["kind"] for row in terms["intervention"]}
        assert kinds["Creatine"] == "supplement" and kinds["BPC-157"] == "peptide"
        assert all(row["description"] for row in terms["condition"])

        all_links = client.get("/api/links").json()
        assert {l["condition"] for l in all_links} == {"dementia", "hypertension"}
        assert all_links[0]["id"] == [all_links[0]["intervention"], all_links[0]["condition"]]
        assert client.get("/api/links", params={"emerging": True}).json() == []

        dementia = client.get("/api/condition/dementia").json()
        assert dementia["name"] == "Dementia"
        assert dementia["links"][0]["intervention_name"] == "Herpes zoster vaccine"
        assert client.get("/api/condition/nope").status_code == 404
        assert client.get("/api/study/x").status_code == 404

        (claim,) = client.get("/api/claims/herpes_zoster_vaccine/dementia").json()
        assert claim["study_url"] == "https://example.org/1" and claim["design"] == "natural_experiment"
        assert claim["quote"].startswith("Receiving the zoster vaccine")
        assert client.get("/api/claims/creatine/dementia").json() == []

        page = client.get("/api/studies").json()
        assert page["total"] == 1 and page["page"] == 1 and page["per_page"] == 25
        assert page["designs"] == ["natural_experiment"]
        (listed,) = page["studies"]
        assert listed["title"] == "A natural experiment"
        assert listed["design"] == "natural_experiment"
        assert {(f["intervention_name"], f["condition"]) for f in listed["findings"]} == {
            ("Herpes zoster vaccine", "dementia"), ("Creatine", "hypertension")}
        # Filters apply before paging; a page past the end is empty.
        assert client.get("/api/studies", params={"q": "NATURAL"}).json()["total"] == 1
        assert client.get("/api/studies", params={"q": "trial"}).json()["total"] == 0
        assert client.get("/api/studies", params={"design": "rct"}).json()["studies"] == []
        assert client.get("/api/studies", params={"page": 2}).json()["studies"] == []
        assert client.get("/api/studies", params={"page": 0}).status_code == 422

        counts = client.get("/api/counts").json()
        assert counts["studies"] == 1
        assert counts["condition"]["dementia"] == {"findings": 1, "studies": 1}
        assert counts["intervention"]["creatine"] == {"findings": 1, "studies": 1}


def test_query_signs_in_again_when_the_session_ends():
    import threading
    from types import SimpleNamespace

    from surrealdb.errors import NotAllowedError

    from api.app import query

    state = SimpleNamespace(lock=threading.Lock(), db="expired")
    state.reconnect = lambda: setattr(state, "db", "fresh")

    def fn(db):
        if db == "expired":
            raise NotAllowedError("NotAllowed", "Anonymous access not allowed")
        return db

    assert query(SimpleNamespace(app=SimpleNamespace(state=state)), fn) == "fresh"
