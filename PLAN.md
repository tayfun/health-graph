# Health Graph: plan

Health Graph links health conditions to potential interventions (drugs, vaccines, peptides, supplements and foods) by extracting claims from published research and making them easy to discover.

The core of the project is an **evidence graph**, not a crawler. Every record is a claim that "intervention X affects condition Y", tied to the exact passage in a study that supports it. Everything else is built around that record.

## Data sources: use APIs, not scraping

Most journal sites prohibit crawling, and the open sources cover almost everything.

| Source | What it gives us |
|---|---|
| PubMed (E-utilities) / Europe PMC | Abstracts and metadata for nearly all biomedical papers |
| PMC Open Access subset | Legally reusable full text |
| OpenAlex | Citation graph, for citation counts and trend detection |
| ClinicalTrials.gov API | Registered trials, including ones in progress, which is an early signal |
| medRxiv / bioRxiv | Preprints, the earliest signal, flagged as not peer-reviewed |
| openFDA / DailyMed | Drug labels and adverse events |
| NIH Office of Dietary Supplements / DSLD | Supplement fact sheets and ingredients |
| Crossref (includes Retraction Watch) | Retraction status |

## Pipeline

1. **Ingest**: pull from each source on a schedule and store the raw responses unchanged, so extraction can be re-run later without re-fetching.
2. **Normalise and deduplicate**: merge the same paper across sources by DOI or PMID.
3. **Triage**: use a cheap classifier or small LLM to decide whether a paper reports an intervention–outcome relationship at all.
4. **Extract**: use a stronger LLM to produce a structured claim: intervention, condition, direction of effect, effect size, study type, sample size, population, dose and a verbatim supporting quote.
5. **Link entities**: map names to standard IDs: RxNorm for drugs, MeSH/MONDO for conditions, ChEBI/DSLD for supplements. Peptides such as BPC-157 are poorly covered, so we curate our own dictionary of synonyms.
6. **Aggregate**: roll claims up into one record per intervention–condition pair, with an evidence score and a trend.
7. **Serve**: search and browse over the pairs, drilling down to the claims and their quotes.

## Data model

- **Intervention**: type (drug, vaccine, peptide, supplement or food), canonical ID, synonyms.
- **Condition**: canonical ID, synonyms, parent conditions.
- **Study**: design (meta-analysis, RCT, cohort, natural experiment, animal, in vitro), sample size, date, preprint and retraction flags.
- **Claim**: links a study to an intervention and a condition, with direction, effect size, dose, population, quote and extraction confidence.
- **Link**: the aggregate per intervention–condition pair, with an evidence grade, study counts by design, first-seen date and publication velocity.

The Link record is what makes early-stage discoveries findable. The shingles vaccine–Alzheimer's link, for example, shows up as a few recent, large natural-experiment studies with rising velocity and no RCTs yet. That supports an "emerging" view separate from an "established" one.

## Stack

- **Language**: Python for the pipeline, since the biomedical tooling lives there.
- **Database**: SurrealDB 4, which covers documents, graph edges, vector search (HNSW) and full-text search in one engine. See [Database](#database) below.
- **Raw storage**: object storage or the local disk.
- **Orchestration**: Dagster or Prefect; plain cron is enough to start.
- **App**: FastAPI with a Next.js frontend.

## Database

We use SurrealDB 4 (4.0.2 was the latest release when this was written).

- **Graph shape**: interventions, conditions and studies are records. A claim is a graph edge (`RELATE`) from an intervention to a condition that carries the study, direction, effect size, dose, population and quote. Condition hierarchies and intervention synonyms are edges too.
- **Schemafull tables**: every table is defined with a strict schema, so extraction errors fail loudly instead of being stored.
- **Thin data-access layer**: all queries live in `db/`. Nothing else in the codebase writes SurrealQL. Because raw source data is stored unchanged, the database can be rebuilt from scratch, or in another engine, if needed.
- **Local development and tests**: use the embedded in-memory or file-backed mode from the Python SDK, so no database server is needed.
- **Aggregation**: Link records are recomputed from claims by a pipeline step and stored, not calculated at query time.
- **Hosted instance**: a free SurrealDB Cloud instance named `health-graph` runs version 4.0.2 in AWS Ireland (`aws-euw1`), with 0.25 CPU, 512 MB memory and 1 GB storage. It is enough for the first milestone and will need a paid tier as the corpus grows.
- **To verify when we start building**: that the Python SDK (`surrealdb` 3.0.0 on PyPI when this was written) supports a SurrealDB 4 server and embedded mode.

Why not Postgres with pgvector: it is the more mature option and stronger at aggregation, but SurrealDB fits the graph model more directly and needs no extensions. The data-access layer keeps the choice reversible.

## Project layout

```
health-graph/
  ingest/        # one module per source (pubmed, ctgov, medrxiv, openfda…)
  normalize/     # dedup, study-design classification
  extract/       # LLM prompts, claim schema, validation
  ontology/      # entity linking, peptide/supplement dictionaries
  scoring/       # evidence grading, trend detection
  db/            # schema, migrations
  api/           # FastAPI
  web/           # frontend
  evals/         # hand-labelled gold set for extraction accuracy
  pipelines/     # orchestration definitions
```

## Risks to design for early

- **Extraction accuracy**: build a gold set of about 100 hand-labelled abstracts before scaling, and require every claim to carry its verbatim quote so users can verify it.
- **Evidence quality**: a mouse study and a meta-analysis must never look equivalent in the UI. Peptides in particular are mostly preclinical.
- **Framing**: present what the evidence says, with its grade, not recommendations. Include a clear disclaimer that the site is not medical advice.

## First milestone

Build one thin vertical slice before adding more sources:

- Sources: PubMed and ClinicalTrials.gov only.
- Seed interventions: zoster (shingles) vaccine, magnesium and creatine.
- Scope: ingest, extract claims, aggregate into links, and show them on a basic search page.

This tests the claim schema and extraction quality end to end.
