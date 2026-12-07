"""Load the curated seed interventions and conditions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from surrealdb import Surreal

from db import repo

SEEDS_PATH = Path(__file__).with_name("seeds.json")


def load() -> dict[str, list[dict[str, Any]]]:
    return json.loads(SEEDS_PATH.read_text())


def condition_names() -> list[str]:
    """Every seeded condition, including broader ones named only as parents."""
    names = []
    for item in load()["conditions"]:
        names += [item["name"], *item.get("broader", [])]
    return sorted(set(names))


def intervention_names() -> list[str]:
    return sorted(item["name"] for item in load()["interventions"])


def apply(db: Surreal) -> dict[str, int]:
    seeds = load()
    for item in seeds["interventions"]:
        repo.upsert_intervention(
            db, item["name"], item["kind"], item.get("synonyms"), item.get("xrefs"),
            item.get("description"),
        )
    for item in seeds["conditions"]:
        repo.upsert_condition(
            db, item["name"], item.get("synonyms"), item.get("xrefs"), item.get("broader"),
            item.get("description"),
        )
    return {"interventions": len(seeds["interventions"]), "conditions": len(seeds["conditions"])}
