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

```bash
uv run pytest
```

By default the pipeline uses an embedded SurrealDB file at `data/health-graph.db`, so no database server is needed. Each step is safe to re-run.

```bash
uv run python -m pipelines.run schema
```

```bash
uv run python -m pipelines.run seed
```

```bash
uv run python -m pipelines.run ingest --limit 50
```

For each intervention, ingest adds up to `--limit` studies from each of four searches, skipping studies already stored:

- the newest PubMed papers;
- recent, impactful studies: PubMed meta-analyses, systematic reviews and randomised trials from the last three years, most cited first, with citation counts from NIH's [iCite](https://icite.od.nih.gov/);
- PubMed meta-analyses, systematic reviews and randomised trials, most relevant first, so established studies come in, not only recent ones;
- ClinicalTrials.gov trials that have posted results, most recently updated first. Their results (each group's numbers and the comparisons between groups) become part of the study text, so they can be extracted like an abstract.

Each run reaches further back than the last, since stored studies are skipped. `--only` limits it to interventions whose name contains a word.

Triage, extraction and describe call the Claude API and need `ANTHROPIC_API_KEY` to be set.

```bash
uv run python -m pipelines.run triage --limit 100
```

```bash
uv run python -m pipelines.run extract --limit 100
```

After the extraction prompt changes (its `VERSION` in `extract/prompts.py`), re-extract studies done by an older version with `--redo`, then run `aggregate`, which also removes conditions that no claim uses any more:

```bash
uv run python -m pipelines.run extract --redo --limit 100
```

Both print a line per study with its title and outcome. Each line has a fold mark (▸ folded, ▾ unfolded); press `d` while they run to unfold or fold each study's abstract and the model's reason, or pass `--details` to start unfolded.

Seeded interventions and conditions come with plain-language descriptions. Extraction adds conditions under the names papers use, and `describe` asks the model to explain each new one in words a 10-year-old can follow, for the search page:

```bash
uv run python -m pipelines.run describe
```

```bash
uv run python -m pipelines.run aggregate
```

Studies name the same condition in different ways, which splits its evidence. `duplicates` asks the model which conditions look like the same one and prints a `merge` command for each, changing nothing:

```bash
uv run python -m pipelines.run duplicates
```

Run the ones you agree with. A merge moves the claims, keeps the old name as a synonym so later extractions land on the kept condition, and recomputes the links. Seeded conditions can't be merged away; to make a name a synonym of one, add it in `ontology/seeds.json` and run `seed`.

```bash
uv run python -m pipelines.run merge "Seizures" --into "Epilepsy"
```

Then start the API and search page at http://localhost:8000:

```bash
uv run uvicorn api.app:app
```

### Publishing the site

Run locally, the page gets its data from the API, which reads SurrealDB. The public site on GitHub Pages has no server, so `export` asks the API every question the page can need and saves the answers as JSON files, together with a copy of the page marked to read them:

```bash
uv run python -m pipelines.run export --out site
```

```bash
python3 -m http.server 8090 --directory site
```

Studies are filtered and paged, and search runs, in the browser from two full lists, so search matches names and synonyms by their letters rather than with the database's full-text search.

The `Publish site` workflow (`.github/workflows/pages.yml`) runs the export against the hosted database and deploys it on each push to `main`, every morning at 06:00 UTC to pick up pipeline runs, and by hand from the Actions tab. To set it up, once:

1. In the repository's Settings → Secrets and variables → Actions, add `HG_DB_URL`, `HG_DB_USER` and `HG_DB_PASS`, and `HG_DB_NAMESPACE` or `HG_DB_DATABASE` if they aren't the defaults. The export only reads, so a database user with the viewer role is enough, and safer than the user the pipeline writes with.
2. In Settings → Pages, set Source to GitHub Actions.

The site is then at https://tayfun.github.io/health-graph/.

### Checking extraction quality

`evals/extraction.json` lists 27 studies with the findings a careful reader would extract from each, including traps: expected vaccine reactions, farm-animal and plant studies, measurements that should become conditions, and results reported only within one group. The eval runs the extractor on them, applies the same checks as the pipeline, and reports recall, precision, direction accuracy and weak-hint accuracy, with what went wrong in each study. It reads studies from the database but writes nothing to it, and offers the model only the seeded condition names so results don't depend on earlier runs. Run it after changing the prompt or the model:

```bash
uv run --env-file .env python -m evals.extraction --runs 3
```

`--runs` repeats the test to measure how stable the output is, `--model` tries another model, and `--only` limits it to some studies. Each run's claims are saved under `data/evals/`. The expected findings are judgement calls; correct them in the JSON file when they are wrong.

### Configuration

| Variable | Purpose | Default |
|---|---|---|
| `HG_DB_URL` | `mem://`, `file://path` or `wss://host/rpc` | `file://data/health-graph.db` |
| `HG_DB_NAMESPACE`, `HG_DB_DATABASE` | Namespace and database | `health_graph`, `main` |
| `HG_DB_USER`, `HG_DB_PASS` | Database user for a hosted instance | none |
| `HG_DB_TOKEN` | Bearer token, as an alternative to a user | none |
| `HG_RAW_DIR` | Where unchanged source responses are stored | `data/raw` |
| `ANTHROPIC_API_KEY` | Claude API key for triage and extraction | none |
| `HG_TRIAGE_MODEL`, `HG_EXTRACT_MODEL` | Models used | `claude-haiku-5-5`, `claude-opus-5-5` |
| `HG_LLM_WORKERS` | Model calls run at once in triage and extract | `8` |
