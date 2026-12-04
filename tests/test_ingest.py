from datetime import datetime, timezone

from ingest import ctgov, pubmed
from ontology.linker import Linker, normalise
from ontology import seed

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
    assert first["published_at"] == datetime(2025, 3, 9, tzinfo=timezone.utc)
    assert first["url"] == "https://pubmed.ncbi.nlm.nih.gov/111/"
    assert not first["is_preprint"] and not first["is_retracted"]

    assert second["design"] == "animal" and second["is_preprint"]
    assert second["published_at"] is None and second["doi"] is None


def test_pubmed_query():
    assert pubmed.build_query(["a b", "c"]) == '("a b"[tiab] OR "c"[tiab]) AND hasabstract'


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
    study = ctgov.parse(raw)
    assert study["nct_id"] == "NCT01" and study["title"] == "Official title"
    assert study["design"] == "rct" and study["sample_size"] == 40 and study["has_results"]
    assert study["published_at"] == datetime(2020, 5, 1, tzinfo=timezone.utc)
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
