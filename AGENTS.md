# Agent instructions

## Git workflow

- Work only on the `main` branch. Do not create feature branches or pull requests.
- Always commit and push completed changes to `origin/main` straight away. Do not wait for a go-ahead before committing or pushing.

## Database

- The database is SurrealDB 4. Write SurrealQL for version 4 and check the current docs before relying on remembered syntax, which may be from an older version.
- SurrealDB agent skills are installed in `.agents/skills/` (tracked by `skills-lock.json`). Read the relevant skill before writing database code: `surrealql` for queries and schema, `surrealdb-python` for the SDK and embedded mode, `surrealdb-vector` for vector search, `surrealql-performance` for indexing, and `surrealkit` for migrations and testing.
- Docs index for agents: https://surrealdb.com/docs/llms.txt
- Agent skills and MCP server setup: https://surrealdb.com/docs/agents/instructions.md
- Keep all SurrealQL inside `db/`.

## Development

- Install with `uv sync`. Run `uv run pytest` and `uv run ruff check .` before committing.
- Tests use the embedded in-memory database and a stand-in for the language model, so they need no network or credentials.
- Pipeline steps run with `uv run --env-file .env python -m pipelines.run <step>`; see the README.
- Bump `VERSION` in `extract/prompts.py` whenever a prompt changes.

## Project

See [PLAN.md](PLAN.md) for the architecture and build plan.
