from datetime import UTC, datetime, timedelta

from scoring.grade import compute_links

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def claim(study, design, direction="beneficial", days_ago=30, **extra):
    return {
        "intervention": "i", "condition": "c", "direction": direction, "study_id": study,
        "design": design, "published_at": NOW - timedelta(days=days_ago),
        "is_preprint": False, "is_retracted": False, **extra,
    }


def one(claims):
    (link,) = compute_links(claims, NOW)
    return link


def test_counts_studies_not_claims():
    link = one([claim("a", "rct"), claim("a", "rct"), claim("b", "cohort", days_ago=900)])
    assert (link["claim_count"], link["study_count"]) == (3, 2)
    assert link["design_counts"] == {"rct": 1, "cohort": 1}
    assert link["recent_study_count"] == 1
    assert link["first_seen"] == NOW - timedelta(days=900)
    assert link["last_seen"] == NOW - timedelta(days=30)


def test_grades():
    assert one([claim("a", "meta_analysis")])["evidence_grade"] == "high"
    assert one([claim(s, "rct") for s in "abc"])["evidence_grade"] == "high"
    assert one([claim("a", "rct")])["evidence_grade"] == "moderate"
    assert one([claim("a", "systematic_review")])["evidence_grade"] == "moderate"
    assert one([claim("a", "natural_experiment")])["evidence_grade"] == "low"
    assert one([claim("a", "case_report")])["evidence_grade"] == "very_low"
    assert one([claim("a", None)])["evidence_grade"] == "very_low"
    assert one([claim("a", "animal"), claim("b", "in_vitro")])["evidence_grade"] == "preclinical"
    assert one([claim("a", "animal"), claim("b", "cohort")])["evidence_grade"] == "low"


def test_disagreement_and_preprints_cap_the_grade():
    mixed = one([claim("a", "rct"), claim("b", "rct", "no_effect"), claim("c", "rct", "harmful")])
    assert mixed["direction"] == "mixed" and mixed["evidence_grade"] == "moderate"
    preprint = one([claim("a", "meta_analysis", is_preprint=True)])
    assert preprint["evidence_grade"] == "low"
    within_study = one([claim("a", "rct"), claim("a", "rct", "no_effect")])
    assert within_study["direction"] == "mixed"


def test_direction_needs_agreement():
    rows = [claim(s, "cohort") for s in "abc"] + [claim("d", "cohort", "no_effect")]
    assert one(rows)["direction"] == "beneficial"  # 3 of 4
    rows = [claim(s, "cohort") for s in "ab"] + [claim("d", "cohort", "no_effect")]
    assert one(rows)["direction"] == "mixed"  # 2 of 3


def test_retracted_studies_are_ignored():
    assert compute_links([claim("a", "rct", is_retracted=True)], NOW) == []
    link = one([claim("a", "rct", is_retracted=True), claim("b", "cohort")])
    assert link["study_count"] == 1 and link["evidence_grade"] == "low"


def test_emerging():
    assert one([claim("a", "natural_experiment")])["is_emerging"]
    # Established: strong evidence is not "emerging" even if recent.
    assert not one([claim("a", "meta_analysis")])["is_emerging"]
    # Old link with no recent activity.
    assert not one([claim("a", "cohort", days_ago=2000)])["is_emerging"]
    # Old link, but most studies are recent.
    rows = [claim("a", "cohort", days_ago=3000), claim("b", "cohort"), claim("c", "cohort")]
    assert one(rows)["is_emerging"]
    # Old link with a little recent activity among much older work.
    rows = [claim(s, "cohort", days_ago=3000) for s in "abcd"] + [claim("e", "cohort")]
    assert not one(rows)["is_emerging"]


def test_pairs_are_separate():
    rows = [claim("a", "rct"), {**claim("a", "rct"), "condition": "other"}]
    assert len(compute_links(rows, NOW)) == 2


def test_weak_hints_do_not_raise_the_grade():
    # A randomised trial whose only finding is a weak hint is just a hint.
    link = one([claim("a", "rct", confidence=0.4)])
    assert (link["evidence_grade"], link["direction"]) == ("very_low", "beneficial")
    # A firm finding from the same study decides its direction.
    link = one([claim("a", "rct", confidence=0.4), claim("a", "rct", "no_effect", confidence=0.6)])
    assert (link["evidence_grade"], link["direction"]) == ("moderate", "no_effect")
    # Weak hints from animal studies stay preclinical.
    assert one([claim("a", "animal", confidence=0.3)])["evidence_grade"] == "preclinical"
