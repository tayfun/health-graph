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
        assert client.get("/api/stats").json()["link"] == 3  # with the unseeded aspirin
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
        assert {link["intervention_name"] for link in dementia["links"]} == {
            "Herpes zoster vaccine", "Aspirin"}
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
            ("Herpes zoster vaccine", "dementia"), ("Aspirin", "dementia"),
            ("Creatine", "hypertension")}
        # Filters apply before paging; a page past the end is empty.
        assert client.get("/api/studies", params={"q": "NATURAL"}).json()["total"] == 1
        assert client.get("/api/studies", params={"q": "trial"}).json()["total"] == 0
        assert client.get("/api/studies", params={"design": "rct"}).json()["studies"] == []
        assert client.get("/api/studies", params={"page": 2}).json()["studies"] == []
        assert client.get("/api/studies", params={"page": 0}).status_code == 422

        counts = client.get("/api/counts").json()
        assert counts["studies"] == 1
        assert counts["condition"]["dementia"] == {"findings": 2, "studies": 1}
        assert counts["intervention"]["creatine"] == {"findings": 1, "studies": 1}


def test_query_signs_in_again_when_the_session_ends():
    import threading
    from types import SimpleNamespace

    from surrealdb.errors import NotAllowedError

    from api.app import query

    state = SimpleNamespace(lock=threading.Lock(), cache={}, db="expired")
    state.reconnect = lambda: setattr(state, "db", "fresh")

    def fn(db):
        if db == "expired":
            raise NotAllowedError("NotAllowed", "Anonymous access not allowed")
        return db

    assert query(SimpleNamespace(app=SimpleNamespace(state=state)), fn) == "fresh"


def test_query_keeps_answers_for_a_while(monkeypatch):
    import threading
    from types import SimpleNamespace

    from api import app as api

    calls = []

    def fn(db, word):
        calls.append(word)
        return len(calls)

    request = SimpleNamespace(app=SimpleNamespace(
        state=SimpleNamespace(lock=threading.Lock(), cache={}, db=None)))
    assert api.query(request, fn, "a") == 1
    assert api.query(request, fn, "a") == 1  # not asked again
    assert api.query(request, fn, "b") == 2  # other arguments are another question
    monkeypatch.setattr(api, "CACHE_SECONDS", 0)
    assert api.query(request, fn, "c") == 3
    assert api.query(request, fn, "c") == 4  # kept for no time at all


def test_query_answers_with_an_old_answer_while_it_gets_a_new_one(monkeypatch):
    import threading
    import time
    from types import SimpleNamespace

    from api import app as api

    calls = []

    def fn(db):
        calls.append(1)
        return len(calls)

    request = SimpleNamespace(app=SimpleNamespace(
        state=SimpleNamespace(lock=threading.Lock(), cache={}, db=None)))
    monkeypatch.setattr(api, "CACHE_SECONDS", 0.05)
    assert api.query(request, fn) == 1
    time.sleep(0.1)
    assert api.query(request, fn) == 1  # too old, but answered without waiting
    deadline = time.monotonic() + 5
    while len(calls) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.02)
    assert api.query(request, fn) == 2


def test_export(db, tmp_path):
    import json

    from api.export import MARKER, export

    seed.apply(db)
    repo.upsert_study(db, study("A natural experiment", pmid="1", url="https://example.org/1"))
    steps.triage(db, FakeLLM())
    steps.extract(db, FakeLLM())
    steps.aggregate(db)

    result = export(db, tmp_path / "site", "https://example.org/hg")
    site = tmp_path / "site"
    page = (site / "index.html").read_text()
    assert MARKER in page and "<head>\n" + MARKER in page
    assert (site / ".nojekyll").exists()

    def read(name):
        return json.loads((site / "data" / f"{name}.json").read_text())

    # Each file holds what the API answers for the same question.
    app.state.db = db
    with TestClient(app) as client:
        assert read("terms") == client.get("/api/terms").json()
        assert read("condition/dementia") == client.get("/api/condition/dementia").json()
        assert read("claims/herpes_zoster_vaccine/dementia") == client.get(
            "/api/claims/herpes_zoster_vaccine/dementia").json()
        assert read("links-emerging") == client.get("/api/links?emerging=true").json()
        assert read("counts") == client.get("/api/counts").json()
        # The pages written from one query each hold what the API answers one by one.
        terms = read("terms")
        for table in ("intervention", "condition"):
            for row in terms[table]:
                name = f"{table}/{row['id']}"
                assert read(name) == client.get(f"/api/{name}").json()
        for link in client.get("/api/links").json():
            name = f"claims/{link['intervention']}/{link['condition']}"
            assert read(name) == client.get(f"/api/{name}").json()
    studies = read("studies")
    assert [s["title"] for s in studies["studies"]] == ["A natural experiment"]
    assert studies["designs"] == ["natural_experiment"]
    assert "shingles vaccine" in next(
        row for row in read("search")["intervention"]
        if row["id"] == "herpes_zoster_vaccine")["synonyms"]
    assert result["studies"] == 1
    # Crawlers get a plain page for each one with a finding, and the files that
    # lead them there.
    plain_page = (site / "condition" / "dementia" / "index.html").read_text()
    assert "<h1>Dementia</h1>" in plain_page
    assert "getting the herpes zoster vaccine may help with dementia" in plain_page
    assert '<link rel="canonical" href="https://example.org/hg/condition/dementia/">' in plain_page
    assert "https://example.org/1" in plain_page  # the study behind the finding
    assert '"@type":"MedicalCondition"' in plain_page
    assert not (site / "intervention" / "bpc_157" / "index.html").exists()  # no findings
    assert 'href="../condition/dementia/"' in (site / "conditions" / "index.html").read_text()
    sitemap = (site / "sitemap.xml").read_text()
    assert "<loc>https://example.org/hg/intervention/herpes_zoster_vaccine/</loc>" in sitemap
    assert "Sitemap: https://example.org/hg/sitemap.xml" in (site / "robots.txt").read_text()
    assert "(https://example.org/hg/condition/dementia/)" in (site / "llms.txt").read_text()
    assert '<link rel="canonical" href="https://example.org/hg/">' in page
    assert 'href="conditions/"' in page and (site / "og.png").exists()
    # Every condition and intervention has its own file.
    assert (site / "data" / "intervention" / "bpc_157.json").exists()
