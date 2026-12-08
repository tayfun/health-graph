-- Health Graph schema for SurrealDB 4.
--
-- Run inside a namespace and database (hosted: NS health_graph, DB main).
-- Every statement uses OVERWRITE, so the file can be re-applied safely.
--
-- Shape: intervention -[claim]-> condition, where each claim points at the
-- study it came from. `link` holds the aggregate per intervention-condition
-- pair and is recomputed from claims by the pipeline.

-- ---------------------------------------------------------------------------
-- Text search
-- ---------------------------------------------------------------------------

DEFINE ANALYZER OVERWRITE hg_text
    TOKENIZERS blank, class
    FILTERS lowercase, ascii, snowball(english);

-- ---------------------------------------------------------------------------
-- intervention: a drug, vaccine, peptide, supplement or food
-- ---------------------------------------------------------------------------

DEFINE TABLE OVERWRITE intervention SCHEMAFULL
    COMMENT 'A drug, vaccine, peptide, supplement or food';

DEFINE FIELD OVERWRITE name ON TABLE intervention TYPE string
    ASSERT string::len(string::trim($value)) > 0;
DEFINE FIELD OVERWRITE kind ON TABLE intervention
    TYPE 'drug' | 'vaccine' | 'peptide' | 'supplement' | 'food';
DEFINE FIELD OVERWRITE synonyms ON TABLE intervention TYPE array<string> DEFAULT [];
DEFINE FIELD OVERWRITE description ON TABLE intervention TYPE option<string>;
-- Identifiers in external vocabularies, e.g. { system: 'rxnorm', code: '6574' }.
DEFINE FIELD OVERWRITE xrefs ON TABLE intervention TYPE array<object> DEFAULT [];
DEFINE FIELD OVERWRITE xrefs[*].system ON TABLE intervention
    TYPE 'rxnorm' | 'mesh' | 'chebi' | 'dsld' | 'unii' | 'cvx' | 'custom';
DEFINE FIELD OVERWRITE xrefs[*].code ON TABLE intervention TYPE string;
DEFINE FIELD OVERWRITE created_at ON TABLE intervention TYPE datetime
    DEFAULT time::now() READONLY;
DEFINE FIELD OVERWRITE updated_at ON TABLE intervention TYPE datetime
    VALUE time::now();

DEFINE INDEX OVERWRITE intervention_name ON TABLE intervention FIELDS name UNIQUE;
DEFINE INDEX OVERWRITE intervention_kind ON TABLE intervention FIELDS kind;
DEFINE INDEX OVERWRITE intervention_name_text ON TABLE intervention
    FIELDS name FULLTEXT ANALYZER hg_text BM25;
DEFINE INDEX OVERWRITE intervention_synonyms_text ON TABLE intervention
    FIELDS synonyms FULLTEXT ANALYZER hg_text BM25;

-- ---------------------------------------------------------------------------
-- condition: a disease, symptom or health outcome
-- ---------------------------------------------------------------------------

DEFINE TABLE OVERWRITE condition SCHEMAFULL
    COMMENT 'A disease, symptom or health outcome';

DEFINE FIELD OVERWRITE name ON TABLE condition TYPE string
    ASSERT string::len(string::trim($value)) > 0;
DEFINE FIELD OVERWRITE synonyms ON TABLE condition TYPE array<string> DEFAULT [];
DEFINE FIELD OVERWRITE description ON TABLE condition TYPE option<string>;
DEFINE FIELD OVERWRITE xrefs ON TABLE condition TYPE array<object> DEFAULT [];
DEFINE FIELD OVERWRITE xrefs[*].system ON TABLE condition
    TYPE 'mesh' | 'mondo' | 'icd10' | 'snomed' | 'custom';
DEFINE FIELD OVERWRITE xrefs[*].code ON TABLE condition TYPE string;
DEFINE FIELD OVERWRITE created_at ON TABLE condition TYPE datetime
    DEFAULT time::now() READONLY;
DEFINE FIELD OVERWRITE updated_at ON TABLE condition TYPE datetime
    VALUE time::now();

DEFINE INDEX OVERWRITE condition_name ON TABLE condition FIELDS name UNIQUE;
DEFINE INDEX OVERWRITE condition_name_text ON TABLE condition
    FIELDS name FULLTEXT ANALYZER hg_text BM25;
DEFINE INDEX OVERWRITE condition_synonyms_text ON TABLE condition
    FIELDS synonyms FULLTEXT ANALYZER hg_text BM25;

-- condition -[subtype_of]-> broader condition,
-- e.g. Alzheimer's disease -> dementia.
DEFINE TABLE OVERWRITE subtype_of SCHEMAFULL
    TYPE RELATION IN condition OUT condition ENFORCED
    COMMENT 'Condition hierarchy: narrower condition to broader condition';
DEFINE INDEX OVERWRITE subtype_of_pair ON TABLE subtype_of FIELDS in, out UNIQUE;

-- ---------------------------------------------------------------------------
-- study: a paper, preprint or registered trial
-- ---------------------------------------------------------------------------

DEFINE TABLE OVERWRITE study SCHEMAFULL
    COMMENT 'A paper, preprint or registered trial';

DEFINE FIELD OVERWRITE title ON TABLE study TYPE string
    ASSERT string::len(string::trim($value)) > 0;
DEFINE FIELD OVERWRITE abstract ON TABLE study TYPE option<string>;
DEFINE FIELD OVERWRITE source ON TABLE study
    TYPE 'pubmed' | 'europepmc' | 'ctgov' | 'medrxiv' | 'biorxiv';
DEFINE FIELD OVERWRITE url ON TABLE study TYPE option<string>;
DEFINE FIELD OVERWRITE journal ON TABLE study TYPE option<string>;
DEFINE FIELD OVERWRITE published_at ON TABLE study TYPE option<datetime>;

-- External identifiers. A study merged across sources carries several.
DEFINE FIELD OVERWRITE pmid ON TABLE study TYPE option<string>;
DEFINE FIELD OVERWRITE pmcid ON TABLE study TYPE option<string>;
DEFINE FIELD OVERWRITE doi ON TABLE study TYPE option<string>
    VALUE IF $value = NONE { NONE } ELSE { string::lowercase($value) };
DEFINE FIELD OVERWRITE nct_id ON TABLE study TYPE option<string>;

DEFINE FIELD OVERWRITE design ON TABLE study
    TYPE option<'meta_analysis' | 'systematic_review' | 'rct' | 'cohort'
        | 'case_control' | 'cross_sectional' | 'natural_experiment'
        | 'case_report' | 'animal' | 'in_vitro' | 'other'>;
DEFINE FIELD OVERWRITE sample_size ON TABLE study TYPE option<int>
    ASSERT $value = NONE OR $value >= 0;
DEFINE FIELD OVERWRITE is_preprint ON TABLE study TYPE bool DEFAULT false;
DEFINE FIELD OVERWRITE is_retracted ON TABLE study TYPE bool DEFAULT false;
-- For registered trials, the registry status (e.g. 'RECRUITING').
DEFINE FIELD OVERWRITE registry_status ON TABLE study TYPE option<string>;
-- For registered trials, whether results have been posted to the registry.
DEFINE FIELD OVERWRITE has_results ON TABLE study TYPE option<bool>;
-- MeSH terms the source indexed the study under, e.g.
-- { code: 'D003924', name: 'Diabetes Mellitus, Type 2', major: true }. They tie the
-- names papers use to standard IDs. NONE until the source has indexed the study.
-- FLEXIBLE, not a field per key: SurrealDB 4 refuses to add a required key to a
-- table that already holds records.
DEFINE FIELD OVERWRITE mesh ON TABLE study TYPE option<array<object>> FLEXIBLE;

-- Pipeline state.
DEFINE FIELD OVERWRITE triage ON TABLE study
    TYPE 'pending' | 'relevant' | 'irrelevant' DEFAULT 'pending';
DEFINE FIELD OVERWRITE extracted_at ON TABLE study TYPE option<datetime>;
-- Model and prompt version of the last extraction, e.g. 'claude-opus-5-5/v3'.
DEFINE FIELD OVERWRITE extractor ON TABLE study TYPE option<string>;
-- Where the unchanged source response is stored (path or object key).
DEFINE FIELD OVERWRITE raw_ref ON TABLE study TYPE option<string>;

DEFINE FIELD OVERWRITE created_at ON TABLE study TYPE datetime
    DEFAULT time::now() READONLY;
DEFINE FIELD OVERWRITE updated_at ON TABLE study TYPE datetime
    VALUE time::now();

DEFINE INDEX OVERWRITE study_pmid ON TABLE study FIELDS pmid UNIQUE;
DEFINE INDEX OVERWRITE study_doi ON TABLE study FIELDS doi UNIQUE;
DEFINE INDEX OVERWRITE study_nct_id ON TABLE study FIELDS nct_id UNIQUE;
DEFINE INDEX OVERWRITE study_triage ON TABLE study FIELDS triage;
DEFINE INDEX OVERWRITE study_published_at ON TABLE study FIELDS published_at;
-- Counting the studies by walking the table took 10 seconds on the hosted database.
DEFINE INDEX OVERWRITE study_count ON TABLE study COUNT;
DEFINE INDEX OVERWRITE study_title_text ON TABLE study
    FIELDS title FULLTEXT ANALYZER hg_text BM25;

-- ---------------------------------------------------------------------------
-- claim: intervention -[claim]-> condition, as reported by one study
-- ---------------------------------------------------------------------------

DEFINE TABLE OVERWRITE claim SCHEMAFULL
    TYPE RELATION IN intervention OUT condition ENFORCED
    COMMENT 'One study reporting that an intervention affects a condition';

DEFINE FIELD OVERWRITE study ON TABLE claim TYPE record<study>;
-- What kind of relationship the study reports.
DEFINE FIELD OVERWRITE relation ON TABLE claim
    TYPE 'treatment' | 'prevention' | 'risk' | 'association';
DEFINE FIELD OVERWRITE direction ON TABLE claim
    TYPE 'beneficial' | 'harmful' | 'no_effect' | 'mixed';

-- Verbatim passage that supports the claim. Required.
DEFINE FIELD OVERWRITE quote ON TABLE claim TYPE string
    ASSERT string::len(string::trim($value)) > 0;

DEFINE FIELD OVERWRITE outcome ON TABLE claim TYPE option<string>;
DEFINE FIELD OVERWRITE population ON TABLE claim TYPE option<string>;
-- Plain-language account of what the study compared and how it reached the direction.
DEFINE FIELD OVERWRITE explanation ON TABLE claim TYPE option<string>;
DEFINE FIELD OVERWRITE dose ON TABLE claim TYPE option<string>;

-- Effect size, e.g. measure 'HR', value 0.80, CI 0.71 to 0.90.
DEFINE FIELD OVERWRITE effect_measure ON TABLE claim TYPE option<string>;
DEFINE FIELD OVERWRITE effect_value ON TABLE claim TYPE option<float>;
DEFINE FIELD OVERWRITE ci_low ON TABLE claim TYPE option<float>;
DEFINE FIELD OVERWRITE ci_high ON TABLE claim TYPE option<float>;
DEFINE FIELD OVERWRITE p_value ON TABLE claim TYPE option<float>
    ASSERT $value = NONE OR ($value >= 0 AND $value <= 1);

-- Extraction provenance.
DEFINE FIELD OVERWRITE confidence ON TABLE claim TYPE float
    ASSERT $value >= 0 AND $value <= 1;
DEFINE FIELD OVERWRITE extractor ON TABLE claim TYPE string;
DEFINE FIELD OVERWRITE created_at ON TABLE claim TYPE datetime
    DEFAULT time::now() READONLY;

DEFINE INDEX OVERWRITE claim_study ON TABLE claim FIELDS study;
DEFINE INDEX OVERWRITE claim_pair ON TABLE claim FIELDS in, out;

-- ---------------------------------------------------------------------------
-- link: aggregate per intervention-condition pair, recomputed from claims.
-- Use the record ID link:[intervention, condition].
-- ---------------------------------------------------------------------------

DEFINE TABLE OVERWRITE link SCHEMAFULL
    COMMENT 'Aggregate evidence for one intervention-condition pair';

DEFINE FIELD OVERWRITE intervention ON TABLE link TYPE record<intervention>;
DEFINE FIELD OVERWRITE condition ON TABLE link TYPE record<condition>;
DEFINE FIELD OVERWRITE evidence_grade ON TABLE link
    TYPE 'high' | 'moderate' | 'low' | 'very_low' | 'preclinical';
DEFINE FIELD OVERWRITE direction ON TABLE link
    TYPE 'beneficial' | 'harmful' | 'no_effect' | 'mixed';
DEFINE FIELD OVERWRITE claim_count ON TABLE link TYPE int ASSERT $value >= 0;
DEFINE FIELD OVERWRITE study_count ON TABLE link TYPE int ASSERT $value >= 0;
-- Study counts keyed by the direction each study found, e.g. { beneficial: 4, mixed: 1 }.
DEFINE FIELD OVERWRITE tally ON TABLE link TYPE option<object> FLEXIBLE;
-- Study counts keyed by study design, e.g. { rct: 2, cohort: 5 }.
DEFINE FIELD OVERWRITE design_counts ON TABLE link TYPE object FLEXIBLE DEFAULT {};
DEFINE FIELD OVERWRITE first_seen ON TABLE link TYPE option<datetime>;
DEFINE FIELD OVERWRITE last_seen ON TABLE link TYPE option<datetime>;
-- Studies published in the last 12 months.
DEFINE FIELD OVERWRITE recent_study_count ON TABLE link TYPE int DEFAULT 0
    ASSERT $value >= 0;
DEFINE FIELD OVERWRITE is_emerging ON TABLE link TYPE bool DEFAULT false;
DEFINE FIELD OVERWRITE computed_at ON TABLE link TYPE datetime VALUE time::now();

DEFINE INDEX OVERWRITE link_pair ON TABLE link FIELDS intervention, condition UNIQUE;
DEFINE INDEX OVERWRITE link_condition ON TABLE link FIELDS condition;
DEFINE INDEX OVERWRITE link_emerging ON TABLE link FIELDS is_emerging;
