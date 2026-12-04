from datetime import UTC, datetime

from ingest import ctgov, pubmed
from ontology import seed
from ontology.linker import Linker, normalise

PUBMED_XML = """<?xml version="1.0"?>
<PubmedArticleSet>
<PubmedArticle>
  <MedlineCitation>
    <PMID Version="1">111</PMID>
    <Article>
      <Journal><JournalIssue><PubDate><Year>2025</Year><Month>Apr</Month></PubDate></JournalIssue>
        <Title>Journal of Examples</Title></Journal>
      <ArticleTitle>Effect of <i>creatine</i> on memory.</ArticleTitle>
      <Abstract>
        <AbstractText Label="BACKGROUND">Creatine may help.</AbstractText>
        <AbstractText Label="RESULTS">Memory improved   (p = 0.01).</AbstractText>
      </Abstract>
      <PublicationTypeList>
        <PublicationType>Journal Article</PublicationType>
        <PublicationType>Randomized Controlled Trial</PublicationType>
      </PublicationTypeList>
      <ArticleDate DateType="Electronic"><Year>2025</Year><Month>03</Month><Day>09</Day></ArticleDate>
    </Article>
    <MeshHeadingList><MeshHeading><DescriptorName>Humans</DescriptorName></MeshHeading></MeshHeadingList>
  </MedlineCitation>
  <PubmedData><ArticleIdList>
    <ArticleId IdType="pubmed">111</ArticleId>
    <ArticleId IdType="doi">10.1/ABC</ArticleId>
    <ArticleId IdType="pmc">PMC9</ArticleId>
  </ArticleIdList></PubmedData>
</PubmedArticle>
<PubmedArticle>
  <MedlineCitation>
    <PMID>222</PMID>
    <Article>
      <Journal><JournalIssue><PubDate><MedlineDate>2024 Winter</MedlineDate></PubDate></JournalIssue></Journal>
      <ArticleTitle>Magnesium in rats.</ArticleTitle>
      <Abstract><AbstractText>Rats were given magnesium.</AbstractText></Abstract>
      <PublicationTypeList><PublicationType>Preprint</PublicationType></PublicationTypeList>
    </Article>
    <MeshHeadingList><MeshHeading><DescriptorName>Animals</DescriptorName></MeshHeading></MeshHeadingList>
  </MedlineCitation>
  <PubmedData><ArticleIdList><ArticleId IdType="pubmed">222</ArticleId></ArticleIdList></PubmedData>
</PubmedArticle>
<PubmedArticle>
  <MedlineCitation><PMID>333</PMID>
    <Article><ArticleTitle>No abstract here.</ArticleTitle></Article>
  </MedlineCitation>
</PubmedArticle>
</PubmedArticleSet>"""


def test_pubmed_parse():
    first, second = pubmed.parse(PUBMED_XML)  # the article without an abstract is skipped
    assert first["title"] == "Effect of creatine on memory."
    assert first["abstract"] == "BACKGROUND: Creatine may help.\nRESULTS: Memory improved (p = 0.01)."
    assert (first["pmid"], first["doi"], first["pmcid"]) == ("111", "10.1/ABC", "PMC9")
    assert first["design"] == "rct" and first["journal"] == "Journal of Examples"
    assert first["published_at"] == datetime(2025, 3, 9, tzinfo=UTC)
    assert first["url"] == "https://pubmed.ncbi.nlm.nih.gov/111/"
    assert not first["is_preprint"] and not first["is_retracted"]

    assert second["design"] == "animal" and second["is_preprint"]
    assert second["published_at"] is None and second["doi"] is None


def test_pubmed_query():
    assert pubmed.build_query(["a b", "c"]) == '("a b"[tiab] OR "c"[tiab]) AND hasabstract'
    strong = pubmed.build_query(["c"], strong=True)
    assert strong.startswith('("c"[tiab]) AND hasabstract AND (meta-analysis[pt] OR ')
    assert "randomized controlled trial[pt]" in strong


RESULTS = {"outcomeMeasuresModule": {"outcomeMeasures": [
    {"type": "PRIMARY", "title": "Sleep score change", "timeFrame": "Day 15",
     "paramType": "MEAN", "unitOfMeasure": "score on a scale", "reportingStatus": "POSTED",
     "groups": [{"id": "OG000", "title": "Placebo"}, {"id": "OG001", "title": "Melatonin"}],
     "denoms": [{"counts": [{"groupId": "OG000", "value": "8"}, {"groupId": "OG001", "value": "6"}]}],
     "classes": [{"categories": [{"measurements": [
         {"groupId": "OG000", "value": "-1.5", "lowerLimit": "-5.0", "upperLimit": "0.0"},
         {"groupId": "OG001", "value": "-6.5", "spread": "1.2"}]}]}],
     "analyses": [{"groupIds": ["OG001", "OG000"], "pValue": "0.03",
                   "paramType": "Mean Difference (Final Values)", "paramValue": "-5.0",
                   "ciPctValue": "95", "ciLowerLimit": "-8.1", "ciUpperLimit": "-1.9"}]},
    {"type": "SECONDARY", "title": "Not posted", "reportingStatus": "NOT_POSTED"},
]}}


def test_ctgov_results_text():
    assert ctgov.results_text(RESULTS) == (
        "Primary outcome: Sleep score change (Day 15). Result as mean score on a scale:\n"
        "- Placebo: -1.5 (-5.0 to 0.0), 8 participants\n"
        "- Melatonin: -6.5 (spread 1.2), 6 participants\n"
        "- Comparison of Melatonin vs Placebo: Mean Difference (Final Values) -5.0 "
        "(95% CI -8.1 to -1.9), p = 0.03")
    assert ctgov.results_text({}) == ""


def test_ctgov_parse():
    raw = {
        "hasResults": True,
        "protocolSection": {
            "identificationModule": {"nctId": "NCT01", "briefTitle": "Brief", "officialTitle": "Official  title"},
            "statusModule": {"overallStatus": "COMPLETED", "studyFirstPostDateStruct": {"date": "2020-05"}},
            "designModule": {"studyType": "INTERVENTIONAL", "designInfo": {"allocation": "RANDOMIZED"},
                             "enrollmentInfo": {"count": 40}},
            "descriptionModule": {"briefSummary": "Summary."},
            "conditionsModule": {"conditions": ["Sarcopenia"]},
            "armsInterventionsModule": {"interventions": [{"name": "Creatine"}, {"name": "Placebo"}]},
            "outcomesModule": {"primaryOutcomes": [{"measure": "Grip strength"}]},
        },
    }
    with_results = ctgov.parse({**raw, "resultsSection": RESULTS})
    assert "Comparison of Melatonin vs Placebo" in with_results["abstract"]
    assert "Primary outcomes:" not in with_results["abstract"]
    study = ctgov.parse(raw)
    assert study["nct_id"] == "NCT01" and study["title"] == "Official title"
    assert study["design"] == "rct" and study["sample_size"] == 40 and study["has_results"]
    assert study["published_at"] == datetime(2020, 5, 1, tzinfo=UTC)
    assert study["abstract"] == (
        "Summary.\nInterventions: Creatine; Placebo\nConditions: Sarcopenia\n"
        "Primary outcomes: Grip strength"
    )
    observational = {"protocolSection": {
        "identificationModule": {"nctId": "NCT02", "briefTitle": "Obs"},
        "designModule": {"studyType": "OBSERVATIONAL", "designInfo": {"observationalModel": "COHORT"}},
    }}
    parsed = ctgov.parse(observational)
    assert parsed["design"] == "cohort" and parsed["abstract"] is None and not parsed["has_results"]
    assert ctgov.parse({"protocolSection": {}}) is None


def test_linker(db):
    seed.apply(db)
    assert normalise("Alzheimer's Diseases") == "alzheimer disease"
    conditions = Linker(db, "condition")
    assert str(conditions.find("alzheimer disease")) == "condition:alzheimers_disease"
    assert str(conditions.find("SHINGLES")) == "condition:herpes_zoster"
    assert conditions.find("gout") is None
    created = conditions.find_or_create_condition("knee osteoarthritis")
    assert str(created) == "condition:knee_osteoarthritis"
    assert conditions.find_or_create_condition("Knee Osteoarthritis") == created
    interventions = Linker(db, "intervention")
    assert str(interventions.find("creatine supplements")) == "intervention:creatine"
    assert str(interventions.find("Shingrix")) == "intervention:herpes_zoster_vaccine"


def test_ingest_skips_stored_studies(db, monkeypatch):
    from db import repo
    from pipelines import steps

    seed.apply(db)
    repo.upsert_study(db, {"title": "Old", "source": "pubmed", "pmid": "2"})
    repo.upsert_study(db, {"title": "Old trial", "source": "ctgov", "nct_id": "NCT2"})
    pages = {0: ["1", "2", "3"], 3: ["4", "5"]}
    asked = []

    def search(http, query, limit, sort="pub_date", start=0, days=None):
        asked.append((sort, start, "[pt]" in query, days))
        if days:  # the recent strong studies: 6 is cited most, then 7
            return (["7", "1", "6", "8"], 4) if start == 0 else ([], 4)
        return pages.get(start, []), 5

    def fetch(http, pmids):
        return [{"title": f"Paper {p}", "source": "pubmed", "pmid": p} for p in pmids]

    def trials(http, terms):
        yield [{"protocolSection": {"identificationModule": {"nctId": n, "briefTitle": n}}}
               for n in ("NCT1", "NCT2", "NCT3")], "ctgov/raw.json"

    monkeypatch.setattr(steps.pubmed, "search", search)
    monkeypatch.setattr(steps.pubmed, "fetch", fetch)
    monkeypatch.setattr(steps.ctgov, "search", trials)
    monkeypatch.setattr(steps.icite, "citations",
                        lambda http, pmids: {p: {"6": 90, "7": 40}.get(p, 0) for p in pmids})
    monkeypatch.setattr(steps, "POOL", 1)
    stats = steps.ingest(db, limit=3, only="Creatine")
    # The newest search pages past the stored PMID 2 and stores 1, 3 and 4. Of the
    # recent strong studies, 7, 6 and 8 are new, and they come in most cited first.
    # The strongest search then finds only 5, since the rest are stored by then.
    assert stats == {"Creatine": {"newest": 3, "impactful": 3, "strongest": 1, "trials": 2}}
    assert ("pub_date", 3, False, None) in asked
    assert ("relevance", 0, True, steps.RECENT_DAYS) in asked
    assert ("relevance", 0, True, None) in asked
    assert repo.existing_ids(db, "pmid", ["1", "3", "4", "5", "6", "7", "8"]) == {
        "1", "3", "4", "5", "6", "7", "8"}
    assert repo.existing_ids(db, "nct_id", ["NCT1", "NCT3"]) == {"NCT1", "NCT3"}
