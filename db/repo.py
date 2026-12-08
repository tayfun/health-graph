"""Queries. This is the only module that contains SurrealQL."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from surrealdb import RecordID, Surreal

from db.client import retry


def slug(text: str) -> str:
    """Stable record-ID key for a name: 'Alzheimer's disease' -> 'alzheimers_disease'."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"['’]", "", text.lower())
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def _clean(data: dict[str, Any]) -> dict[str, Any]:
    """Drop None values: optional fields must be absent, not NULL."""
    return {k: v for k, v in data.items() if v is not None}


def _one(db: Surreal, sql: str, params: dict[str, Any] | None = None) -> Any:
    """Run one statement and return its result. If the connection drops, it is run
    again, unless it adds a record: a CREATE or RELATE that was applied before the
    drop would add a second one, so their callers repeat the whole operation."""
    def run() -> Any:
        return db.query(sql, params or {}).execute()[0]

    return run() if sql.lstrip().startswith(("CREATE", "RELATE")) else retry(run)


# -- interventions and conditions -------------------------------------------


def upsert_intervention(
    db: Surreal,
    name: str,
    kind: str,
    synonyms: list[str] | None = None,
    xrefs: list[dict[str, str]] | None = None,
    description: str | None = None,
) -> RecordID:
    rid = RecordID("intervention", slug(name))
    data = _clean({"name": name, "kind": kind, "xrefs": xrefs or None,
                   "description": description})
    # Synonyms are added to, never replaced, so names learned or merged in are kept
    # on re-seeding.
    _one(db, "UPSERT $id MERGE $data", {"id": rid, "data": data})
    _one(db, "UPDATE $id SET synonyms = array::union(synonyms, $s)",
         {"id": rid, "s": synonyms or []})
    return rid


def upsert_condition(
    db: Surreal,
    name: str,
    synonyms: list[str] | None = None,
    xrefs: list[dict[str, str]] | None = None,
    broader: list[str] | None = None,
    description: str | None = None,
) -> RecordID:
    rid = RecordID("condition", slug(name))
    data = _clean({"name": name, "xrefs": xrefs or None, "description": description})
    # Synonyms are added to, never replaced, so names merged in are kept on re-seeding.
    _one(db, "UPSERT $id MERGE $data", {"id": rid, "data": data})
    _one(db, "UPDATE $id SET synonyms = array::union(synonyms, $s)",
         {"id": rid, "s": synonyms or []})
    for parent in broader or []:
        parent_id = RecordID("condition", slug(parent))
        _one(db, "UPSERT $id MERGE { name: $name }", {"id": parent_id, "name": parent})
        _one(
            db,
            "INSERT RELATION IGNORE INTO subtype_of { in: $child, out: $parent }",
            {"child": rid, "parent": parent_id},
        )
    return rid


def list_terms(db: Surreal, table: str) -> list[dict[str, Any]]:
    """Every intervention or condition with its synonyms, for entity linking."""
    if table not in ("intervention", "condition"):
        raise ValueError(table)
    return _one(db, f"SELECT id, name, synonyms, xrefs FROM {table}")


def add_names(db: Surreal, record: RecordID, synonyms: list[str],
              xref: dict[str, str] | None = None) -> None:
    """Add synonyms, and an identifier in an external vocabulary, to an
    intervention or condition."""
    _one(db, """UPDATE $id SET synonyms = array::union(synonyms, $s),
                               xrefs = array::union(xrefs, $x)""",
         {"id": record, "s": synonyms, "x": [xref] if xref else []})


def _claim_edge(table: str) -> str:
    """The graph step from an intervention or condition to its claims."""
    if table not in ("intervention", "condition"):
        raise ValueError(table)
    return "->claim" if table == "intervention" else "<-claim"


def known_terms(db: Surreal, table: str, seeded: list[str], extractor: str) -> list[str]:
    """Intervention or condition names to offer the extractor: the seeded ones, plus
    those used by claims from the current extractor. Names from older prompts are
    left out so their mistakes are not copied."""
    return _one(
        db,
        f"""SELECT VALUE name FROM {table}
            WHERE name INSIDE $seeded OR count({_claim_edge(table)}[WHERE extractor = $x]) > 0
            ORDER BY name""",
        {"seeded": seeded, "x": extractor},
    )


def prune_terms(db: Surreal, table: str, keep: list[str]) -> int:
    """Delete interventions or conditions that no claim uses, except those named in
    keep (the seeds). Returns how many were deleted."""
    return len(_one(
        db,
        f"""DELETE {table} WHERE count({_claim_edge(table)}) = 0 AND name NOTINSIDE $keep
            RETURN BEFORE""",
        {"keep": keep},
    ))


def merge_term(db: Surreal, source: RecordID, target: RecordID) -> int:
    """Merge one condition into another, or one intervention into another: move every
    claim (and, for conditions, hierarchy edge) from source to target, keep source's
    names as synonyms of target, and delete source. Returns how many claims moved.

    Edges cannot be re-pointed, so each is created again and the old one deleted;
    if interrupted, running it again finishes the job."""
    table = source.table_name
    if source == target or table != target.table_name:
        raise ValueError(f"cannot merge {source} into {target}")
    end = "in" if _claim_edge(table) == "->claim" else "out"
    old = _one(db, "SELECT * FROM ONLY $id", {"id": source})
    if old is None or _one(db, "SELECT VALUE id FROM ONLY $id", {"id": target}) is None:
        raise LookupError(f"no such {table}: {source if old is None else target}")
    claims = _one(db, f"SELECT * FROM claim WHERE {end} = $s", {"s": source})
    for claim in claims:
        data = {k: v for k, v in claim.items() if k not in ("id", "in", "out")}
        _one(db, "RELATE $i->claim->$o CONTENT $data",
             {"i": claim["in"], "o": claim["out"], end[0]: target, "data": data})
        _one(db, "DELETE $id", {"id": claim["id"]})
    if table == "condition":
        _one(
            db,
            """FOR $e IN (SELECT in, out FROM subtype_of WHERE in = $s OR out = $s) {
                   LET $child = IF $e.in = $s { $t } ELSE { $e.in };
                   LET $up = IF $e.out = $s { $t } ELSE { $e.out };
                   IF $child != $up {
                       INSERT RELATION IGNORE INTO subtype_of { in: $child, out: $up };
                   };
               };
               DELETE subtype_of WHERE in = $s OR out = $s;""",
            {"s": source, "t": target},
        )
    _one(
        db,
        """UPDATE $t SET
               synonyms = array::union(synonyms, array::concat([$name], $syn)),
               xrefs = IF array::len(xrefs) = 0 { $xrefs } ELSE { xrefs },
               description = description ?? $desc ?? NONE""",
        {"t": target, "name": old["name"], "syn": old.get("synonyms") or [],
         "xrefs": old.get("xrefs") or [], "desc": old.get("description")},
    )
    _one(db, f"DELETE link WHERE {table} = $s", {"s": source})
    _one(db, "DELETE $s", {"s": source})
    return len(claims)


def list_entities(db: Surreal, table: str) -> list[dict[str, Any]]:
    """Every intervention or condition with what a reader needs to browse them."""
    if table not in ("intervention", "condition"):
        raise ValueError(table)
    kind = ", kind" if table == "intervention" else ""
    return _one(db, f"SELECT id, name{kind}, description FROM {table} ORDER BY name")


def missing_descriptions(db: Surreal, table: str, limit: int = 100) -> list[dict[str, Any]]:
    """Interventions or conditions that have no plain-language description yet."""
    if table not in ("intervention", "condition"):
        raise ValueError(table)
    return _one(db, f"SELECT * FROM {table} WHERE description = NONE ORDER BY name LIMIT $n",
                {"n": limit})


def set_description(db: Surreal, record: RecordID, description: str) -> None:
    _one(db, "UPDATE $id SET description = $d", {"id": record, "d": description})


# -- studies ------------------------------------------------------------------

_STUDY_KEYS = ("pmid", "doi", "nct_id")


def find_study(db: Surreal, *, pmid: str | None = None, doi: str | None = None,
               nct_id: str | None = None) -> RecordID | None:
    """Find an existing study by any external identifier."""
    rows = _one(
        db,
        """SELECT VALUE id FROM study
           WHERE ($pmid != NONE AND pmid = $pmid)
              OR ($doi != NONE AND doi = $doi)
              OR ($nct != NONE AND nct_id = $nct)
           LIMIT 1""",
        {"pmid": pmid, "doi": doi.lower() if doi else None, "nct": nct_id},
    )
    return rows[0] if rows else None


def existing_ids(db: Surreal, field: str, values: list[str]) -> set[str]:
    """Which of these PubMed or ClinicalTrials.gov IDs are stored already."""
    if field not in ("pmid", "nct_id"):
        raise ValueError(field)
    return set(_one(db, f"SELECT VALUE {field} FROM study WHERE {field} INSIDE $v",
                    {"v": values}))


def stored_pmids(db: Surreal) -> set[str]:
    """The PubMed ID of every stored study that has one."""
    return set(_one(db, "SELECT VALUE pmid FROM study WHERE pmid != NONE"))


def pmids_without_mesh(db: Surreal) -> list[str]:
    """PubMed studies stored without MeSH terms: from before they were kept, or
    too new to have been indexed when they were fetched."""
    return _one(db, "SELECT VALUE pmid FROM study WHERE pmid != NONE AND mesh = NONE")


def set_mesh(db: Surreal, pmid: str, mesh: list[dict[str, Any]]) -> None:
    _one(db, "UPDATE study SET mesh = $m WHERE pmid = $p", {"p": pmid, "m": mesh})


def upsert_study(db: Surreal, study: dict[str, Any]) -> tuple[RecordID, bool]:
    """Insert a study, or merge into the existing one with the same identifier.

    Returns the record ID and whether it was newly created. Merging only fills
    fields the existing record lacks, so pipeline state is preserved.
    """
    data = _clean(study)
    created = False

    def find_or_create() -> RecordID:
        # Run again after a dropped connection, this finds the study if it was stored.
        nonlocal created
        existing = find_study(db, **{k: data.get(k) for k in _STUDY_KEYS})
        if existing is None:
            created = True
            return _one(db, "CREATE study CONTENT $data", {"data": data})[0]["id"]
        return existing

    existing = retry(find_or_create)
    if created:
        return existing, True
    current = _one(db, "SELECT * FROM ONLY $id", {"id": existing})
    missing = {k: v for k, v in data.items() if current.get(k) is None}
    if missing:
        _one(db, "UPDATE $id MERGE $data", {"id": existing, "data": missing})
    return existing, False


def studies_by_triage(db: Surreal, triage: str, limit: int = 100) -> list[dict[str, Any]]:
    return _one(
        db,
        "SELECT * FROM study WHERE triage = $t ORDER BY created_at LIMIT $n",
        {"t": triage, "n": limit},
    )


def studies_to_extract(db: Surreal, limit: int = 100,
                       redo_before: str | None = None) -> list[dict[str, Any]]:
    """Relevant studies not extracted yet. With redo_before set to the current
    extractor, also those extracted by any other model or prompt version."""
    return _one(
        db,
        """SELECT * FROM study WHERE triage = 'relevant'
               AND (extracted_at = NONE OR ($redo != NONE AND extractor != $redo))
           ORDER BY created_at LIMIT $n""",
        {"n": limit, "redo": redo_before},
    )


def set_triage(db: Surreal, study_id: RecordID, triage: str) -> None:
    _one(db, "UPDATE $id SET triage = $t", {"id": study_id, "t": triage})


def mark_extracted(db: Surreal, study_id: RecordID, design: str | None = None,
                   sample_size: int | None = None, extractor: str | None = None) -> None:
    """Record that extraction ran, and by which extractor. Design and sample size
    only fill gaps."""
    _one(
        db,
        """UPDATE $id SET extracted_at = time::now(),
               extractor = $extractor ?? extractor ?? NONE,
               design = design ?? $design ?? NONE,
               sample_size = sample_size ?? $n ?? NONE""",
        {"id": study_id, "design": design, "n": sample_size, "extractor": extractor},
    )


# -- claims -------------------------------------------------------------------


def replace_claims(db: Surreal, study_id: RecordID, claims: list[dict[str, Any]]) -> int:
    """Replace every claim from one study, so extraction can be re-run, and so it
    can start again from the delete if the connection drops part way."""
    def replace() -> None:
        _one(db, "DELETE claim WHERE study = $s", {"s": study_id})
        for claim in claims:
            data = _clean({**claim, "study": study_id})
            source, target = data.pop("intervention"), data.pop("condition")
            _one(
                db,
                "RELATE $source->claim->$target CONTENT $data",
                {"source": source, "target": target, "data": data},
            )

    retry(replace)
    return len(claims)


def claims_with_studies(db: Surreal) -> list[dict[str, Any]]:
    """Every claim joined to the study fields that scoring needs."""
    return _one(
        db,
        """SELECT in AS intervention, out AS condition, direction, relation, confidence,
                  study AS study_id, study.design AS design,
                  study.sample_size AS sample_size,
                  study.published_at AS published_at,
                  study.is_preprint AS is_preprint,
                  study.is_retracted AS is_retracted
           FROM claim""",
    )


# -- links --------------------------------------------------------------------


def replace_links(db: Surreal, links: list[dict[str, Any]]) -> int:
    """Replace the whole link table with freshly computed aggregates."""
    _one(db, "DELETE link")
    for link in links:
        rid = RecordID("link", [link["intervention"], link["condition"]])
        _one(db, "UPSERT $id CONTENT $data", {"id": rid, "data": _clean(link)})
    return len(links)


_LINK_FIELDS = """*, intervention.name AS intervention_name,
                  intervention.kind AS intervention_kind,
                  condition.name AS condition_name"""


def links_for(db: Surreal, record: RecordID) -> list[dict[str, Any]]:
    """Links for one intervention or one condition, strongest evidence first."""
    field = "intervention" if record.table_name == "intervention" else "condition"
    return _one(
        db,
        f"SELECT {_LINK_FIELDS} FROM link WHERE {field} = $r ORDER BY study_count DESC, id",
        {"r": record},
    )


def every_link(db: Surreal) -> list[dict[str, Any]]:
    """Every link, in the order links_for gives them, for exporting them all with
    one query instead of one per intervention and condition."""
    return _one(db, f"SELECT {_LINK_FIELDS} FROM link ORDER BY study_count DESC, id")


def every_record(db: Surreal, table: str) -> list[dict[str, Any]]:
    """Every intervention or condition, whole, as get_record gives one."""
    if table not in ("intervention", "condition"):
        raise ValueError(table)
    return _one(db, f"SELECT * FROM {table}")


def emerging_links(db: Surreal, limit: int = 50) -> list[dict[str, Any]]:
    return _one(
        db,
        f"""SELECT {_LINK_FIELDS} FROM link WHERE is_emerging = true
            ORDER BY recent_study_count DESC LIMIT $n""",
        {"n": limit},
    )


def all_links(db: Surreal, limit: int = 200) -> list[dict[str, Any]]:
    return _one(
        db,
        f"SELECT {_LINK_FIELDS} FROM link ORDER BY study_count DESC LIMIT $n",
        {"n": limit},
    )


def studies_with_findings(db: Surreal) -> list[dict[str, Any]]:
    """Studies that gave at least one finding, newest first, each with its findings
    as intervention-condition pairs.

    Claims and studies are read with two flat queries and joined here: a subquery
    per study that also looked up the intervention and condition names took over
    30 seconds on the hosted database."""
    findings: dict[Any, list[dict[str, Any]]] = {}
    for row in _one(db, """SELECT study, in AS intervention, in.name AS intervention_name,
                                  out AS condition, out.name AS condition_name,
                                  direction, confidence
                           FROM claim"""):
        findings.setdefault(row.pop("study"), []).append(row)
    if not findings:
        return []
    studies = _one(
        db,
        """SELECT id, title, url, design, journal, published_at, sample_size, is_preprint
           FROM $ids WHERE triage = 'relevant'
           ORDER BY published_at DESC""",
        {"ids": list(findings)},
    )
    return [{**study, "findings": findings[study["id"]]} for study in studies]


def studies_page(db: Surreal, page: int = 1, per_page: int = 25, words: str = "",
                 design: str = "") -> dict[str, Any]:
    """One page of studies_with_findings, newest first, keeping only titles that
    contain words and studies of one design ("unknown" for none). Also returns
    how many match and every design there is, for the filter."""
    return page_of_studies(studies_with_findings(db), page, per_page, words, design)


def page_of_studies(every: list[dict[str, Any]], page: int = 1, per_page: int = 25,
                    words: str = "", design: str = "") -> dict[str, Any]:
    """The page of studies_page, from a list of studies_with_findings already read."""
    words = words.strip().lower()
    picked = [s for s in every
              if (not design or (s.get("design") or "unknown") == design)
              and (not words or words in s["title"].lower())]
    start = (page - 1) * per_page
    return {"total": len(picked), "page": page, "per_page": per_page,
            "designs": sorted({s.get("design") or "unknown" for s in every}),
            "studies": picked[start:start + per_page]}


def term_counts(db: Surreal) -> dict[str, Any]:
    """For each intervention and condition, how many findings (links) and distinct
    studies it has, keyed by record key; and how many studies have findings."""
    counts: dict[str, dict[str, dict[str, Any]]] = {"intervention": {}, "condition": {}}

    def entry(rid: RecordID) -> dict[str, Any]:
        return counts[rid.table_name].setdefault(
            str(rid.id), {"findings": 0, "studies": set()})

    for link in _one(db, "SELECT intervention, condition FROM link"):
        entry(link["intervention"])["findings"] += 1
        entry(link["condition"])["findings"] += 1
    studies = set()
    for claim in _one(db, "SELECT in, out, study FROM claim"):
        studies.add(claim["study"])
        entry(claim["in"])["studies"].add(claim["study"])
        entry(claim["out"])["studies"].add(claim["study"])
    for table in counts.values():
        for row in table.values():
            row["studies"] = len(row["studies"])
    return {"studies": len(studies), **counts}


_CLAIM_FIELDS = """*, study.title AS study_title, study.url AS study_url,
                   study.design AS design, study.sample_size AS sample_size,
                   study.published_at AS published_at,
                   study.is_preprint AS is_preprint, study.journal AS journal"""


def claims_for_pair(db: Surreal, intervention: RecordID, condition: RecordID) -> list[dict]:
    """The claims behind one link, with their quotes and source studies."""
    return _one(
        db,
        f"""SELECT {_CLAIM_FIELDS} FROM claim WHERE in = $i AND out = $c
            ORDER BY published_at DESC, id""",
        {"i": intervention, "c": condition},
    )


def every_claim(db: Surreal) -> list[dict]:
    """Every claim as claims_for_pair gives them, and in that order, for exporting
    them all with one query instead of one per pair."""
    return _one(db, f"SELECT {_CLAIM_FIELDS} FROM claim ORDER BY published_at DESC, id")


def get_record(db: Surreal, record: RecordID) -> dict[str, Any] | None:
    return _one(db, "SELECT * FROM ONLY $id", {"id": record})


def search(db: Surreal, text: str, limit: int = 20) -> dict[str, list[dict[str, Any]]]:
    """Search intervention and condition names and synonyms.

    Full-text matching handles word forms ("vaccines" finds "vaccine"); substring
    matching handles half-typed words ("magnes" finds "Magnesium"). Results come in
    order: exact name, name starting with the text, then everything else."""
    out = {}
    for table in ("intervention", "condition"):
        out[table] = _one(
            db,
            f"""SELECT *,
                    IF string::lowercase(name) = $lq {{ 0 }}
                    ELSE IF string::starts_with(string::lowercase(name), $lq) {{ 1 }}
                    ELSE {{ 2 }} AS rank
                FROM {table}
                WHERE name @0@ $q OR synonyms @1@ $q
                    OR string::contains(string::lowercase(name), $lq)
                    OR synonyms.any(|$s| string::contains(string::lowercase($s), $lq))
                ORDER BY rank, name LIMIT $n""",
            {"q": text, "lq": text.strip().lower(), "n": limit},
        )
    return out


def search_index(db: Surreal) -> dict[str, list[dict[str, Any]]]:
    """Every intervention and condition with its synonyms, for searching in the
    browser when the site is exported as static files."""
    return {
        "intervention": _one(db, """SELECT id, name, kind, description, synonyms
                                    FROM intervention ORDER BY name"""),
        "condition": _one(db, """SELECT id, name, description, synonyms
                                 FROM condition ORDER BY name"""),
    }


def counts(db: Surreal) -> dict[str, int]:
    out = {}
    for table in ("intervention", "condition", "study", "claim", "link"):
        rows = _one(db, f"SELECT count() FROM {table} GROUP ALL")
        out[table] = rows[0]["count"] if rows else 0
    return out
