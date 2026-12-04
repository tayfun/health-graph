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

The project is at the planning stage. The first milestone is a thin end-to-end slice covering PubMed and ClinicalTrials.gov for three seed interventions: the shingles vaccine, magnesium and creatine.

See [PLAN.md](PLAN.md) for the architecture, data model and build plan.
