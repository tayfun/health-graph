# Health Graph

Health Graph connects health conditions to the things that might help with them: drugs, vaccines, peptides, supplements and foods. It reads published research, pulls out the claims each study makes, and makes those links easy to find and check.

## Why

Useful findings are scattered across thousands of papers, trial registries and preprints, and many stay hard to find for years. A few examples of what we want to surface:

- **Early-stage links**, such as the association between the shingles vaccine and a lower risk of Alzheimer's disease.
- **Peptides**, where most of the evidence is still preclinical and hard to judge.
- **Supplements**, such as magnesium or creatine, where the evidence varies widely by condition.

## What it will do

- Collect research from open sources such as PubMed, ClinicalTrials.gov and preprint servers.
- Extract structured claims of the form "intervention X affects condition Y", each tied to a verbatim quote from the study.
- Grade the evidence, so that a mouse study never looks equivalent to a meta-analysis.
- Track trends, so that emerging links are shown separately from established ones.
- Let people search and browse by condition or by intervention, and drill down to the underlying studies.

## What it is not

Health Graph shows what the evidence says and how strong it is. It does not make recommendations and is not medical advice.

## Status

The first milestone is built end to end. It started with three seed interventions, the shingles vaccine, magnesium and creatine, and now also covers vitamin D, omega-3 fatty acids, melatonin, metformin, semaglutide, the peptide BPC-157 and coffee. Seeds live in `ontology/seeds.json`; to add an intervention, add it there with its search terms, then run `seed` and `ingest --only "<name>"`.

The seeds are no longer the limit of what it covers. `ingest --top` brings in the most cited recent studies on any topic, and extraction records whatever drug, vaccine, peptide, supplement or food a study tested and whatever condition it tested it on, creating both as it meets them.

- Ingestion from PubMed and ClinicalTrials.gov works and has loaded studies into the hosted database.
- Triage, claim extraction, evidence scoring, the API and the search page are built and tested with a stand-in for the language model.
- Triage and extraction have run with Claude over the hosted studies, which now have claims and links.
- A test set of 27 studies checks extraction quality (see below).

See [PLAN.md](PLAN.md) for the architecture, data model and what comes next.

## Running it

You need [uv](https://docs.astral.sh/uv/) and Python 3.12 or later.

```bash
uv sync
```

Settings are read from a `.env` file, which the commands below load with `--env-file .env`. Nothing loads it otherwise, so a command run without the flag uses the defaults. Create it once from the example:

```bash
cp .env.example .env
```

```bash
uv run pytest
```

As the example file comes, the pipeline uses an embedded SurrealDB file at `data/health-graph.db`, so no database server is needed. To use a hosted database, set `HG_DB_URL`, `HG_DB_USER` and `HG_DB_PASS` in `.env` (see Configuration below). Each step is safe to re-run. If a hosted database drops the connection mid-run, the statement that was under way is tried again with growing waits, for about eight minutes in all, before the run fails.

One command runs every step in order: schema, seed, ingest, mesh, triage, extract, describe and aggregate.

```bash
uv run --env-file .env python -m pipelines.run all --top 500
```

With `--top` it ingests the most cited recent studies on any topic; without it, it searches for the seeded interventions, `--limit` studies from each search. Either way it then triages, extracts and describes everything that is waiting, not only what this run ingested; `--limit` does not hold those steps back here.

In a terminal every step shows a status bar on the last line, with the share done, the count and roughly how long is left, under the line it prints for each study:

```
▸ [125/500] 2 claims   Finerenone in Persons with Chronic Kidney Disease without Diabetes.
extract ━━━━━━──────────────────  25%  125 of 500 studies  about 3 min left
```

Ingest shows a bar for the PubMed search, one for the citation lookups and another for storing the studies. When the output is not a terminal there is no bar, only the lines.

It ends with a summary: how long each step took and what it got done, the total time, and what the database now holds with how much this run added. The summary is also printed for the steps that finished when a run fails or is stopped with Ctrl-C.

```
Summary
  schema            4 s  95 statements applied
  seed              5 s  10 interventions and 27 conditions seeded
  ingest     3 min 41 s  500 studies stored, the most cited of 195,210 new among 198,842 found
  mesh             12 s  38 of 61 studies without MeSH terms got them
  triage     2 min 08 s  412 relevant, 88 irrelevant, 0 skipped
  extract   24 min 30 s  861 claims from 412 studies, 37 claims dropped, 0 studies skipped
  describe   1 min 15 s  143 terms described, 0 skipped
  aggregate         9 s  1,204 links, 2 unused conditions and 0 unused interventions removed
  total     32 min 04 s

Database
  interventions       214  +122
  conditions          391  +92
  studies           4,132  +500
  claims            3,273  +861
  links             1,204  +473
```

The numbers above are an example. Triage, extract and describe cover any backlog from earlier runs, and with `--redo` every study extracted by an older prompt, so check `stats` first if model cost matters. The steps are described one by one below.

```bash
uv run --env-file .env python -m pipelines.run schema
```

```bash
uv run --env-file .env python -m pipelines.run seed
```

```bash
uv run --env-file .env python -m pipelines.run ingest --limit 50
```

For each intervention, ingest adds up to `--limit` studies from each of four searches, skipping studies already stored:

- the newest PubMed papers;
- recent, impactful studies: PubMed meta-analyses, systematic reviews and randomised trials from the last three years, most cited first, with citation counts from NIH's [iCite](https://icite.od.nih.gov/);
- PubMed meta-analyses, systematic reviews and randomised trials, most relevant first, so established studies come in, not only recent ones;
- ClinicalTrials.gov trials that have posted results, most recently updated first. Their results (each group's numbers and the comparisons between groups) become part of the study text, so they can be extracted like an abstract.

Each run reaches further back than the last, since stored studies are skipped. `--only` limits it to interventions whose name contains a word.

To ingest without a list of interventions or diseases, ask for the most important recent studies on any topic:

```bash
uv run --env-file .env python -m pipelines.run ingest --top 500
```

This takes every PubMed meta-analysis, systematic review and randomised trial from the last three years (about 200,000; `--days` changes the span), ranks them by citations per year from iCite, and stores the top 500 that aren't stored yet. The next run takes the next 500. The first run looks up a citation rate for every candidate, which takes around ten minutes; the rates are kept in `data/raw/icite/` for two weeks. Triage then drops studies whose intervention is out of scope, such as surgery, devices, exercise or psychological therapy.

Studies are stored with their MeSH terms, the standard index terms PubMed and ClinicalTrials.gov file them under. Papers get theirs some time after they appear, so `mesh` fetches the terms for stored studies that have none:

```bash
uv run --env-file .env python -m pipelines.run mesh
```

Triage, extraction and describe call the Claude API and need `ANTHROPIC_API_KEY` to be set.

```bash
uv run --env-file .env python -m pipelines.run triage --limit 100
```

```bash
uv run --env-file .env python -m pipelines.run extract --limit 100
```

After the extraction prompt changes (its `VERSION` in `extract/prompts.py`), re-extract studies done by an older version with `--redo`, then run `aggregate`, which also removes conditions that no claim uses any more:

```bash
uv run --env-file .env python -m pipelines.run extract --redo --limit 100
```

Both print a line per study with its title and outcome. Each line has a fold mark (▸ folded, ▾ unfolded); press `d` while they run to unfold or fold each study's abstract and the model's reason, or pass `--details` to start unfolded.

Extraction creates the interventions and conditions it meets, under a generic name for an intervention ("Semaglutide", not "Ozempic") and the broadest accurate name for a condition. Where one of the study's MeSH terms means the same thing, the record takes that term's ID, and a later name with the same ID lands on the same record as a synonym. So MeSH is the standard that conditions and interventions are identified by; the `xrefs` field can hold ICD or other codes beside it. Claims about other kinds of intervention, and about comparison groups such as placebo, are dropped.

Seeded interventions and conditions come with plain-language descriptions, and `describe` asks the model to explain each new one in words a 10-year-old can follow, for the search page:

```bash
uv run --env-file .env python -m pipelines.run describe
```

```bash
uv run --env-file .env python -m pipelines.run aggregate
```

Studies name the same condition or intervention in different ways, which splits its evidence, and MeSH terms only catch some of it. `duplicates` asks the model which conditions, and which interventions, look like the same one and prints a `merge` command for each, changing nothing:

```bash
uv run --env-file .env python -m pipelines.run duplicates
```

Run the ones you agree with. A merge moves the claims, keeps the old name as a synonym so later extractions land on the kept one, and recomputes the links. It works for interventions too. Seeded ones can't be merged away; to make a name a synonym of one, add it in `ontology/seeds.json` and run `seed`.

```bash
uv run --env-file .env python -m pipelines.run merge "Seizures" --into "Epilepsy"
```

Then start the API and search page at http://localhost:8000:

```bash
uv run --env-file .env uvicorn api.app:app
```

The API keeps each answer from the database for five minutes (`HG_API_CACHE_SECONDS`), since a hosted database can take seconds to answer and the data only changes when the pipeline runs. It reads what the main pages need once when it starts, which can take half a minute. A request that finds an older answer gets it at once, and the API fetches a new one for the next request, so the database is only asked while somebody is using the site. Restart it to see a pipeline run's results at once.

### Publishing the site

Run locally, the page gets its data from the API, which reads SurrealDB. The public site on GitHub Pages has no server, so `export` asks the API every question the page can need and saves the answers as JSON files, together with a copy of the page marked to read them:

```bash
uv run --env-file .env python -m pipelines.run export --out site
```

```bash
python3 -m http.server 8090 --directory site
```

Studies are filtered and paged, and search runs, in the browser from two full lists, so search matches names and synonyms by their letters rather than with the database's full-text search.

The site is one page that draws everything with JavaScript, which search engines and AI assistants mostly don't run. So the export also writes, for them:

- a plain HTML page for each health problem and each treatment that has a finding (`condition/<id>/`, `intervention/<id>/`), with every finding as a sentence, its evidence grade, the newest studies behind it and schema.org data, and a list of all of them (`conditions/`, `treatments/`);
- `sitemap.xml` and `robots.txt`;
- `llms.txt`, which tells AI assistants what the site is and where the plain pages and the JSON data are.

These pages name their own full addresses, taken from `HG_SITE_URL` (default `https://tayfun.github.io/health-graph/`). Set it if the site moves to another address. The picture shown when a link to the site is shared is `web/og.png`.

The `Publish site` workflow (`.github/workflows/pages.yml`) runs the export against the hosted database and deploys it on each push to `main`, every morning at 06:00 UTC to pick up pipeline runs, and by hand from the Actions tab. To set it up, once:

1. In the repository's Settings → Secrets and variables → Actions, add `HG_DB_URL`, `HG_DB_USER` and `HG_DB_PASS`, and `HG_DB_NAMESPACE` or `HG_DB_DATABASE` if they aren't the defaults. The export only reads, so a database user with the viewer role is enough, and safer than the user the pipeline writes with.
2. In Settings → Pages, set Source to GitHub Actions.

The site is then at https://tayfun.github.io/health-graph/.

### Checking extraction quality

`evals/extraction.json` lists 27 studies with the findings a careful reader would extract from each, including traps: expected vaccine reactions, farm-animal and plant studies, measurements that should become conditions, and results reported only within one group. The eval runs the extractor on them, applies the same checks as the pipeline, and reports recall, precision, direction accuracy and weak-hint accuracy, with what went wrong in each study. It reads studies from the database but writes nothing to it, offers the model only the seeded names, and scores only claims about the seeded interventions, so results don't depend on earlier runs. Run it after changing the prompt or the model:

```bash
uv run --env-file .env python -m evals.extraction --runs 3
```

`--runs` repeats the test to measure how stable the output is, `--model` tries another model, and `--only` limits it to some studies. Each run's claims are saved under `data/evals/`. The expected findings are judgement calls; correct them in the JSON file when they are wrong.

### Configuration

Set these in `.env`, or in the environment.

| Variable | Purpose | Default |
|---|---|---|
| `HG_DB_URL` | `mem://`, `file://path` or `wss://host/rpc` | `file://data/health-graph.db` |
| `HG_DB_NAMESPACE`, `HG_DB_DATABASE` | Namespace and database | `health_graph`, `main` |
| `HG_DB_USER`, `HG_DB_PASS` | Database user for a hosted instance | none |
| `HG_DB_TOKEN` | Bearer token, as an alternative to a user | none |
| `HG_API_CACHE_SECONDS` | How long the API keeps an answer from the database; `0` turns it off | `300` |
| `HG_SITE_URL` | Address the exported site is published at | `https://tayfun.github.io/health-graph/` |
| `HG_RAW_DIR` | Where unchanged source responses are stored | `data/raw` |
| `ANTHROPIC_API_KEY` | Claude API key for triage and extraction | none |
| `HG_TRIAGE_MODEL`, `HG_EXTRACT_MODEL` | Models used | `claude-haiku-5-5`, `claude-opus-5-5` |
| `HG_LLM_WORKERS` | Model calls run at once in triage and extract | `8` |
