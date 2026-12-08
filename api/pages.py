"""Plain pages for search engines and AI assistants.

The site itself is one page that draws everything with JavaScript, at addresses
after a "#", which crawlers neither run nor follow. So the export also writes
each health problem and each treatment as an ordinary HTML page at its own
address: its description, every finding about it as a sentence, the newest
studies behind each finding, and the same facts as schema.org data. With them
go a sitemap, robots.txt and llms.txt. People are pointed from these pages to
the full site, where they can open the studies' own words.

The wording follows the page's (web/index.html: sentence, tallyText, SURE), so
a finding reads the same in both places.
"""

from __future__ import annotations

import json
import re
from html import escape
from typing import Any

NAME = "Health Graph"
SUMMARY = ("Health Graph reads published medical studies and shows what each one found about "
           "medicines, vaccines, supplements and foods, and how strong the evidence is.")
DISCLAIMER = ("This is not medical advice. It shows what studies found, not what anyone should do. "
              "A computer program reads the studies, so it can make mistakes; every finding links "
              "to its studies so it can be checked.")

SURE = {
    "high": "Very sure: strong studies, like fair tests or many studies combined, agree",
    "moderate": "Fairly sure: at least one strong study found it",
    "low": "Not very sure: studies only watched what happened to people, without a fair test",
    "very_low": "Only a hint: weak evidence, like a report about one person",
    "preclinical": "Only tested in animals or cells, not in people yet",
}
ARROW = {"beneficial": "may help with", "harmful": "may be bad for",
         "no_effect": "made no difference to", "mixed": "studies disagree about"}
SPLIT = {"beneficial": "found it helped", "harmful": "found it harmed",
         "no_effect": "found no difference", "mixed": "found mixed results"}
KINDS = {"drug": "Medicine", "vaccine": "Vaccine", "peptide": "Peptide",
         "supplement": "Supplement", "food": "Food"}
SCHEMA_TYPES = {"drug": "Drug", "vaccine": "Drug", "peptide": "Drug",
                "supplement": "DietarySupplement", "food": "Substance"}
FOLDERS = {"condition": "conditions", "intervention": "treatments"}
PLURALS = {"condition": "Health problems", "intervention": "Treatments"}


def in_sentence(name: str) -> str:
    """Lower-case a name for use mid-sentence, keeping names like "Alzheimer's" and "CKD"."""
    first = name.split(" ")[0]
    if "'" in first or "’" in first or first[1:] != first[1:].lower():
        return name
    return name[0].lower() + name[1:]


def doing(name: str, kind: str | None) -> str:
    n = in_sentence(name)
    if kind == "vaccine":
        return f"getting the {n}" if "vaccin" in n.lower() else f"getting the {n} vaccine"
    return f"having {n}" if kind == "food" else f"taking {n}"


def tally_text(link: dict[str, Any]) -> str:
    """How the studies split: " 4 of 6 studies found it helped and 2 found no difference."."""
    tally = link.get("tally") or {}
    total = sum(tally.values())
    if total < 2:
        return ""
    order = sorted(SPLIT, key=lambda d: (d != link["direction"], -tally.get(d, 0)))
    parts = [f"{tally[d]} {SPLIT[d]}" for d in order if tally.get(d)]
    if len(parts) == 1:
        return f" All {total} studies {SPLIT[order[0]]}."
    parts[0] = re.sub(r"^(\d+)", rf"\1 of {total} studies", parts[0])
    return f" {', '.join(parts[:-1])} and {parts[-1]}."


def sentence(link: dict[str, Any]) -> str:
    what = doing(link["intervention_name"], link.get("intervention_kind"))
    c = in_sentence(link["condition_name"])
    most = "Most studies" if len(link.get("tally") or {}) > 1 else "Studies"
    return {
        "beneficial": f"{most} suggest that {what} may help with {c}.",
        "harmful": f"{most} suggest that {what} may make {c} worse or more likely.",
        "no_effect": f"{most} found that {what} made no clear difference to {c}.",
        "mixed": f"Studies disagree about whether {what} helps with {c}.",
    }[link["direction"]] + tally_text(link)


def plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n:,} {word if n == 1 else many or word + 's'}"


CSS = """
:root{color-scheme:light dark;--bg:light-dark(#f6f7f9,#0e1418);--text:light-dark(#14202b,#e7edf1);
--muted:light-dark(#5b6875,#98a6b0);--line:light-dark(#e1e6eb,#26323a);--accent:light-dark(#0f6e76,#6cc4c9);
--surface:light-dark(#fff,#151d22)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:16px/1.6 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.wrap{max-width:820px;margin:0 auto;padding:0 24px}a{color:var(--accent);text-underline-offset:2px}
header{padding:22px 0 12px;border-bottom:1px solid var(--line)}
header a{font:600 1.4rem Georgia,serif;color:var(--text);text-decoration:none}
nav{font-size:.875rem;color:var(--muted);margin:22px 0 4px}nav a{color:var(--muted)}
h1{font-size:2rem;line-height:1.2;letter-spacing:-.02em;margin:6px 0 10px}
h2{font-size:1.3rem;margin:36px 0 10px}h3{font-size:1.05rem;margin:0 0 4px}
.lead{font-size:1.1rem;color:var(--muted);margin:0 0 8px}.muted{color:var(--muted);font-size:.9rem}
ul{list-style:none;margin:0;padding:0}.card{background:var(--surface);border:1px solid var(--line);
border-radius:12px;padding:16px 18px;margin-bottom:12px}.card p{margin:4px 0}
.card ul{margin-top:8px;padding-left:18px;list-style:disc;font-size:.925rem}
.open{display:inline-block;margin:10px 0;padding:10px 18px;border-radius:10px;background:var(--accent);
color:var(--bg);font-weight:600;text-decoration:none}
.cols{columns:2 280px;gap:24px}.cols li{break-inside:avoid;padding:3px 0}
footer{margin-top:48px;padding:24px 0 40px;border-top:1px solid var(--line);color:var(--muted);font-size:.9rem}
"""


def _page(title: str, description: str, url: str, site: str, root: str,
          crumbs: list[tuple[str, str | None]], body: str, data: list[dict[str, Any]]) -> str:
    """One whole page. root is the way back to the site's top folder, such as "../../"."""
    trail = [("Home", root), *crumbs]
    listing = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "name": text}
        for i, (text, _) in enumerate(trail)]}
    scripts = "".join(
        '<script type="application/ld+json">'
        + json.dumps(item, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        + "</script>\n" for item in [*data, listing])
    crumb_html = " › ".join(
        f'<a href="{escape(href)}">{escape(text)}</a>' if href else escape(text)
        for text, href in trail)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<meta name="description" content="{escape(description)}">
<link rel="canonical" href="{escape(url)}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="{NAME}">
<meta property="og:title" content="{escape(title)}">
<meta property="og:description" content="{escape(description)}">
<meta property="og:url" content="{escape(url)}">
<meta property="og:image" content="{escape(site)}og.png">
<meta name="twitter:card" content="summary_large_image">
{scripts}<style>{CSS}</style>
</head>
<body>
<header><div class="wrap"><a href="{root}">{NAME}</a></div></header>
<main class="wrap">
<nav aria-label="Breadcrumb">{crumb_html}</nav>
{body}
</main>
<footer><div class="wrap"><p><strong>This is not medical advice.</strong> {escape(DISCLAIMER[27:])}</p>
<p><a href="{root}">{NAME}</a> · <a href="{root}conditions/">Health problems</a> ·
<a href="{root}treatments/">Treatments</a> · <a href="{root}#/about">How it works</a></p></div></footer>
</body>
</html>
"""


def _shorten(text: str, limit: int = 158) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "…"


def entity_page(table: str, record: dict[str, Any], links: list[dict[str, Any]],
                claims: dict[tuple[str, str], list[dict[str, Any]]], site: str,
                day: str) -> str:
    """The page for one health problem or one treatment: what it is, then every
    finding about it, most-studied first, each with its newest studies."""
    other = "intervention" if table == "condition" else "condition"
    name, key = record["name"], record["id"]
    url = f"{site}{table}/{key}/"
    studies = {c["study"] for link in links
               for c in claims.get((link["intervention"], link["condition"]), [])}
    things = "treatments" if table == "condition" else "health problems"
    title = (f"{name}: what studies found about {plural(len(links), things[:-1])}"
             if table == "condition" else
             f"{name}: what studies found for {plural(len(links), things[:-1])}") + f" | {NAME}"
    summary = (f"{plural(len(links), 'finding')} from {plural(len(studies), 'study', 'studies')} "
               f"on {name}, each graded by how strong the evidence is.")
    description = _shorten(f"{record.get('description') or ''} {summary}".strip())

    cards = []
    for link in links:
        pair = (link["intervention"], link["condition"])
        seen, cited = set(), []
        for claim in claims.get(pair, []):  # newest first
            if claim["study"] in seen or not claim.get("study_title"):
                continue
            seen.add(claim["study"])
            where = ", ".join(x for x in (claim.get("journal"),
                                          (claim.get("published_at") or "")[:4]) if x)
            source = (f'<a href="{escape(claim["study_url"])}" rel="noopener">'
                      f'{escape(claim["study_title"])}</a>' if claim.get("study_url")
                      else escape(claim["study_title"]))
            said = f' {escape(claim["explanation"])}' if claim.get("explanation") else ""
            cited.append(f"<li>{source}{f' ({escape(where)})' if where else ''}.{said}</li>")
            if len(cited) == 3:
                break
        newest = f", newest {link['last_seen'][:4]}" if link.get("last_seen") else ""
        cards.append(
            f'<li class="card"><h3><a href="../../{other}/{link[other]}/">'
            f'{escape(link[other + "_name"])}</a>: {ARROW[link["direction"]]} '
            f'{escape(in_sentence(link["condition_name"]))}</h3>'
            f"<p>{escape(sentence(link))}</p>"
            f'<p class="muted">How sure: {escape(SURE[link["evidence_grade"]])}. '
            f'From {plural(link["study_count"], "study", "studies")}{newest}. '
            f'<a href="../../#/claims/{link["intervention"]}/{link["condition"]}">'
            f"Read the studies' own words</a></p>"
            + (f"<ul>{''.join(cited)}</ul>" if cited else "") + "</li>")

    kind = record.get("kind")
    label = "Health problem" if table == "condition" else KINDS.get(kind, "Treatment")
    also = record.get("synonyms") or []
    body = (
        f'<p class="muted">{label}</p><h1>{escape(name)}</h1>'
        + (f'<p class="lead">{escape(record["description"])}</p>' if record.get("description") else "")
        + (f'<p class="muted">Also called: {escape(", ".join(also))}</p>' if also else "")
        + f"<p>{escape(summary)} Last updated {day}.</p>"
        + f'<a class="open" href="../../#/{table}/{key}">Open {escape(name)} in the full site</a>'
        + f"<h2>What studies found about {escape(in_sentence(name))}</h2>"
        + f"<ul>{''.join(cards)}</ul>")

    about: dict[str, Any] = {
        "@type": "MedicalCondition" if table == "condition" else SCHEMA_TYPES.get(kind, "Drug"),
        "name": name}
    if record.get("description"):
        about["description"] = record["description"]
    if also:
        about["alternateName"] = also
    mesh = [x["code"] for x in record.get("xrefs") or [] if x.get("system") == "mesh"]
    if mesh:
        about["code"] = {"@type": "MedicalCode", "codeValue": mesh[0], "codingSystem": "MeSH"}
    data = {"@context": "https://schema.org", "@type": "MedicalWebPage", "name": title,
            "description": description, "url": url, "dateModified": day, "inLanguage": "en",
            "isPartOf": {"@type": "WebSite", "name": NAME, "url": site}, "about": about,
            "audience": {"@type": "Audience", "audienceType": "General public"}}
    return _page(title, description, url, site, "../../",
                 [(PLURALS[table], f"../../{FOLDERS[table]}/"), (name, None)], body, [data])


def index_page(table: str, rows: list[dict[str, Any]], counts: dict[str, dict[str, int]],
               site: str) -> str:
    """Every health problem, or every treatment, that has a page, most-studied first."""
    what = PLURALS[table]
    url = f"{site}{FOLDERS[table]}/"
    title = f"{what}: all {len(rows):,} with findings from studies | {NAME}"
    description = _shorten(
        f"Every {'health problem' if table == 'condition' else 'treatment'} on {NAME} that "
        f"studies have reported a finding about, with how many findings and studies each has.")
    items = "".join(
        f'<li><a href="../{table}/{row["id"]}/">{escape(row["name"])}</a> '
        f'<span class="muted">{plural(counts[row["id"]]["findings"], "finding")}, '
        f'{plural(counts[row["id"]]["studies"], "study", "studies")}</span></li>' for row in rows)
    body = (f"<h1>{what}</h1><p class=\"lead\">{escape(description)}</p>"
            f'<a class="open" href="../#/{FOLDERS[table]}">Browse and filter in the full site</a>'
            f'<ul class="cols">{items}</ul>')
    data = {"@context": "https://schema.org", "@type": "CollectionPage", "name": title,
            "description": description, "url": url,
            "isPartOf": {"@type": "WebSite", "name": NAME, "url": site}}
    return _page(title, description, url, site, "../", [(what, None)], body, [data])


def sitemap(urls: list[str], day: str) -> str:
    rows = "".join(f"<url><loc>{escape(u)}</loc><lastmod>{day}</lastmod></url>\n" for u in urls)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{rows}</urlset>\n')


def robots(site: str) -> str:
    return f"User-agent: *\nAllow: /\n\nSitemap: {site}sitemap.xml\n"


def llms(site: str, tops: dict[str, list[dict[str, Any]]],
         counts: dict[str, dict[str, dict[str, int]]], totals: dict[str, int]) -> str:
    """llms.txt: what the site is and where its plain pages and data are, for AI
    assistants that read it instead of crawling."""
    def lines(table: str) -> str:
        return "\n".join(
            f"- [{row['name']}]({site}{table}/{row['id']}/): "
            f"{plural(counts[table][row['id']]['findings'], 'finding')} from "
            f"{plural(counts[table][row['id']]['studies'], 'study', 'studies')}"
            for row in tops[table])
    return f"""# {NAME}

> {SUMMARY}

{NAME} holds {totals['link']:,} findings drawn from {totals['studies']:,} published studies
(PubMed and ClinicalTrials.gov), about {totals['intervention']:,} treatments and
{totals['condition']:,} health problems. A language model extracts each finding with a
word-for-word quote from the study; findings whose quote is not in the study are discarded.

Each page below states its findings as sentences, grades them, and links to the studies.
Evidence grades, strongest first: very sure (strong studies such as randomised trials or
meta-analyses agree), fairly sure (at least one strong study), not very sure (observational
studies only), only a hint (weak evidence such as case reports), animals or cells only.

{DISCLAIMER} When citing a finding, cite the studies it links to.

## Most-studied health problems

{lines('condition')}

## Most-studied treatments

{lines('intervention')}

## Everything

- [All health problems]({site}conditions/): every health problem with at least one finding
- [All treatments]({site}treatments/): every treatment with at least one finding
- [Sitemap]({site}sitemap.xml)

## Data

The same facts as JSON, replacing the words in braces with an ID from the pages above:

- [{site}data/links.json]({site}data/links.json): the 200 most-studied findings
- {site}data/condition/{{id}}.json and {site}data/intervention/{{id}}.json: one health problem
  or treatment with all its findings
- {site}data/claims/{{intervention}}/{{condition}}.json: every study behind one finding, with
  the quoted sentence, the numbers and a link to the study
"""


def head(site: str) -> str:
    """What the exported home page adds to its <head>: its address, its picture
    for link previews, and what the site is, as schema.org data."""
    data = {"@context": "https://schema.org", "@type": "WebSite", "name": NAME, "url": site,
            "description": SUMMARY, "inLanguage": "en"}
    return (f'<link rel="canonical" href="{escape(site)}">\n'
            f'<meta property="og:url" content="{escape(site)}">\n'
            f'<meta property="og:image" content="{escape(site)}og.png">\n'
            f'<meta name="twitter:image" content="{escape(site)}og.png">\n'
            '<script type="application/ld+json">'
            + json.dumps(data, separators=(",", ":")).replace("</", "<\\/") + "</script>")


# Links from the exported home page to the plain lists, so crawlers find every page.
STATIC_LINKS = ('<a href="conditions/">Every health problem, as a list</a>\n'
                '      <a href="treatments/">Every treatment, as a list</a>')
