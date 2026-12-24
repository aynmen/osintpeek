"""Writes results as JSON, CSV, a graph, and one self-contained HTML page."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import re
from html import escape
from pathlib import Path

from . import i18n
from .files import make_private, write_file
from .formats import cypher, graphml, md, md_link, ndjson, pdf, xlsx
from .graph import domain_graph, people_graph
from .i18n import reason, site_label, t
from .identity import evidence_text
from .models import Result, Status
from .overview import by_username, overview

SCHEMA = 1  # of report.json; it grows when a field changes its meaning or disappears
FORMATS = ("json", "csv", "html", "graph")
# Written only when asked for.
EXTRA_FORMATS = ("xlsx", "md", "txt", "ndjson", "neo4j", "graphml", "pdf")
FILES = {"json": "report.json", "csv": "report.csv", "html": "report.html", "xlsx": "report.xlsx",
         "md": "report.md", "txt": "report.txt", "ndjson": "report.ndjson", "neo4j": "graph.cypher",
         "graphml": "graph.graphml", "pdf": "report.pdf"}
_ORDER = {s: i for i, s in enumerate((
    Status.FOUND, Status.UNCERTAIN, Status.NEEDS_BROWSER, Status.BLOCKED, Status.ERROR,
    Status.NOT_FOUND, Status.INVALID))}


def label_of(result: Result) -> str:
    return result.confidence.value if result.confidence else result.status.value


def words(code: str) -> str:
    return t(code.replace("_", " "))


def sort_results(results: list[Result]) -> list[Result]:
    return sorted(results, key=lambda r: (_ORDER[r.status], not r.name_match, -r.score,
                                          r.username.lower(), r.site.lower()))


def _write(directory: Path, name: str, content: str | bytes) -> Path:
    return write_file(directory / name, content)


def _write_all(directory: Path, formats: list[str], data: dict, header: list[str],
               rows: list[list], page, graph, items: list[dict], lines, document) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    make_private(directory)
    paths = []
    if "json" in formats:
        paths.append(_write(directory, "report.json", json.dumps(data, ensure_ascii=False, indent=2)))
    if "csv" in formats:
        table = io.StringIO(newline="")  # RFC 4180: lines end with \r\n on every system
        csv.writer(table).writerows([header, *([_cell(v) for v in row] for row in rows)])
        paths.append(_write(directory, "report.csv", table.getvalue()))
    if "html" in formats:
        paths.append(_write(directory, "report.html", page()))
    if "graph" in formats:
        paths += graph().write(directory)
    # Built only when wanted. PDF comes last: it needs a browser, which may be missing.
    others = {"xlsx": lambda: xlsx(header, rows), "md": document, "txt": lambda: "\n".join([*lines(), ""]),
              "ndjson": lambda: ndjson(items), "neo4j": lambda: cypher(graph()),
              "graphml": lambda: graphml(graph()), "pdf": lambda: asyncio.run(pdf(page()))}
    paths += [_write(directory, FILES[name], build()) for name, build in others.items() if name in formats]
    return paths


def _cell(value: object) -> str:
    """Neutralise spreadsheet formulas: page titles come from untrusted sites."""
    text = "" if value is None else str(value).replace("\0", "")  # which Python 3.10 cannot write
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def write_reports(results: list[Result], meta: dict, directory: Path,
                  formats: list[str]) -> list[Path]:
    results = sort_results(results)
    header = ["username", "site", "category", "status", "confidence", "score", "url", "http_status",
              "derived_query", "name_match", "title", "name", "description", "avatar", "facts",
              "links", "found_via", "keywords", "reasons"]
    rows = [[r.username, r.site, r.category, r.status.value,
             r.confidence.value if r.confidence else "", r.score, r.url, r.http_status, r.derived,
             r.name_match, *(r.metadata.get(k) for k in ("title", "name", "description", "avatar")),
             "; ".join(f"{k}: {v}" for k, v in r.facts.items()),
             " ".join(x["url"] for x in r.links), r.found_via, ", ".join(r.keywords),
             " ".join(r.reasons)] for r in results]
    items = [r.to_dict() for r in results]
    return _write_all(directory, formats, {"schema": SCHEMA, "meta": meta, "results": items},
                      header, rows, lambda: _people_page(results, meta, header, rows),
                      lambda: people_graph(results, meta.get("identities") or [], meta.get("trail") or []), items,
                      lambda: [r.url for r in results if r.status is Status.FOUND],
                      lambda: _people_document(results, meta))


def write_domain_reports(subdomains: list, meta: dict, directory: Path,
                         formats: list[str]) -> list[Path]:
    header = ["name", "state", "sources", "addresses", "cname", "status_code", "title", "server",
              "technologies", "panel", "favicon_hash", "network",
              "length", "body_hash", "wildcard", "potential_takeover", "related", "url"]
    rows = [[" ".join(v) if isinstance(v, list) else v for v in (getattr(s, k) for k in header)]
            for s in subdomains]
    items = [s.to_dict() for s in subdomains]
    return _write_all(directory, formats, {"schema": SCHEMA, "meta": meta, "subdomains": items},
                      header, rows, lambda: _domain_page(subdomains, meta, header, rows),
                      lambda: domain_graph(meta["domain"], subdomains, meta.get("records")), items,
                      lambda: [s.name for s in subdomains if s.state != "not resolved"],
                      lambda: _domain_document(subdomains, meta))


# Markdown

def _md_table(columns: list[str], rows: list[list[str]]) -> list[str]:
    return ["| " + " | ".join(t(c) for c in columns) + " |", "|" + "---|" * len(columns),
            *("| " + " | ".join(row) + " |" for row in rows), ""]


def _people_document(results: list[Result], meta: dict) -> str:
    title = ", ".join(filter(None, [meta.get("full_name"), *meta.get("usernames", [])]))
    out = [f"# OsintPeek: {md(title)}", "", md(meta.get("finished", "")), "",
           t("A matching username does not prove that accounts belong to the same person."), ""]
    for group in meta.get("identities") or []:
        out += [f"## {t('Same owner')} ({t(group['level'])}, {group['score']}/100)", ""]
        out += [f"- {md_link(site_label(a['site']) + ': ' + a['username'], a['url'])} "
                f"({t(a['level'])}, {a['score']})"
                for a in group["accounts"]]
        out += [f"- **{t(name)}**: {md(v['value'])} ({md(site_label(', '.join(v['sites'])))})"
                for name, values in group["facts"].items() for v in values]
        out.append("")
    dates = overview(results)["timeline"]
    if dates:
        out += [f"## {t('Timeline')}", ""]
        out += [*(f"- {d['date']}: {t(d['event'])}, {md(site_label(d['site']))}" for d in dates), ""]
    found = [r for r in results if r.confidence]
    out += [f"## {t('Accounts')} ({len(found)})", ""]
    out += _md_table(["Result", "Score", "Site", "Username", "Details"], [
        [words(label_of(r)), str(r.score), md_link(site_label(r.site), r.url), md(r.username),
         md("; ".join(f"{t(k)}: {v}" for k, v in r.facts.items()))] for r in found])
    return "\n".join(out)


def _domain_document(subdomains: list, meta: dict) -> str:
    out = [f"# OsintPeek: {md(meta['domain'])}", "", md(meta.get("finished", "")), ""]
    if meta.get("registration"):
        out += [f"## {t('Registration')}", "",
                *(f"- **{t(k)}**: {md(v)}" for k, v in meta["registration"].items()), ""]
    if meta.get("records"):
        out += [f"## {t('DNS records')}", "",
                *(f"- **{k}**: {md(v)}" for k, values in meta["records"].items() for v in values),
                *(f"- {t(a)}" for a in meta.get("advice", [])), ""]
    shown = [s for s in subdomains if s.state != "not resolved"]
    out += [f"## {t('Subdomains')} ({len(shown)})", ""]
    out += _md_table(["Subdomain", "Result", "DNS", "Details"], [
        [md(s.name), t(s.state), md(" ".join([*s.cname, *s.addresses])),
         md(" · ".join(filter(None, [str(s.status_code or ""), s.title, ", ".join(s.technologies)])))]
        for s in shown])
    return "\n".join(out)


# HTML

def _link(url: str, text: str) -> str:
    if not url.startswith(("http://", "https://")):
        return escape(text)
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(text)}</a>'


def _card(title: str, body: str) -> str:
    return f'<section class="card"><h2>{escape(title)}</h2>{body}</section>'


def _changes_card(changes: list[dict]) -> str:
    return _card(t("Changes"), _items([
        f"{escape(c['at'])} — <b>{escape(c['target'])}</b>: {escape(t(c['change']))} "
        + escape(" → ".join(filter(None, [c["old"], c["new"]]))) for c in reversed(changes)]))


def _items(lines: list[str]) -> str:
    return "<ul>" + "".join(f'<li dir="auto">{line}</li>' for line in lines) + "</ul>"


def _people_page(results, meta, header, rows) -> str:
    cards = []
    numbers = overview(results)
    if numbers["categories"]:
        top = numbers["categories"][0]["count"]
        bars = "".join(
            f'<div class="stat"><span>{escape(t(c["name"]))}</span><meter min="0" max="{top}" '
            f'value="{c["count"]}"></meter> {c["count"]}</div>' for c in numbers["categories"][:12])
        dates = _items([f"<b>{escape(d['date'])}</b> {escape(t(d['event']))}: "
                        + _link(d["url"], f"{d['site']}: {d['username']}") for d in numbers["timeline"][:60]])
        cards.append(_card(t("Overview"), bars + (
            f"<details open><summary>{escape(t('Timeline'))}</summary>{dates}</details>"
            if numbers["timeline"] else "")))
    if len(meta.get("usernames") or []) > 1:
        shown = by_username(meta["usernames"], results)
        cards.append(_card(t("Username by username"), "<details open><summary>" + escape(
            t("Usernames with confirmed accounts: {n} of {m}", n=sum(r["confirmed"] > 0 for r in shown),
              m=len(shown))) + "</summary>" + _items([
                  f'<b dir="ltr">{escape(r["username"])}</b> — ' + escape(" · ".join(
                      f"{t(label)}: {r[key]}" for key, label in (
                          ("confirmed", "confirmed"), ("probable", "probable"), ("review", "review"),
                          ("refused", "no answer")) if r[key]) or t("nothing found")) for r in shown])
                  + "</details>"))
    if meta.get("emails"):
        cards.append(_card(t("E-mail addresses"), _items([
            f'<span dir="ltr">{escape(m["address"])}</span>: {escape(t(m["status"]))}'
            + (f' ({escape(t(m["detail"]))})' if m["detail"] else "") for m in meta["emails"]])))
    if meta.get("changes"):
        cards.append(_changes_card(meta["changes"]))
    if meta.get("trail"):
        cards.append(_card(t("How one thing led to another"), _items([
            f"<b>{escape(s['from'])}</b> → <b>{escape(s['to'])}</b>: {escape(t(s['why']))}"
            + (f" ({escape(s['source'])})" if s["source"] else "") for s in meta["trail"]])))
    if meta.get("owners"):
        cards.append(_card(t("Published under the addresses"), _items([
            f'<span dir="ltr">{escape(o["address"])}</span> ({escape(o["source"])}): '
            + escape(", ".join([*o["names"], *(f"{t(k)}: {v}" for k, v in o["facts"].items())])) + " "
            + " · ".join(_link(a["url"], f"{a['site']}: {a['username']}") for a in o["accounts"])
            + " " + " · ".join(_link(m["url"], m["title"]) for m in o.get("mentions") or [])
            for o in meta["owners"]])))
    for group in meta.get("identities") or []:
        accounts = _items([
            _link(a["url"], f'{site_label(a["site"])}: {a["username"]}')
            + f' <span class="tag {a["level"]}">{escape(t(a["level"]))} {a["score"]}</span>'
            for a in group["accounts"]])
        facts = _items([f"<b>{escape(t(name))}</b>: {escape(v['value'])} "
                        f'<span class="meta">({escape(site_label(", ".join(v["sites"])))})</span>'
                        for name, values in group["facts"].items() for v in values])
        why = _items([escape(evidence_text(e)) for e in group["evidence"][:40]])
        cards.append(_card(
            f'{t("Same owner")} — {t(group["level"])} ({group["score"]}/100)',
            f"{accounts}{facts}<details><summary>{escape(t('Evidence'))}</summary>{why}</details>"))
    if meta.get("indicators"):
        lines = [f"<b>{escape(t(i['type']))}</b>: {escape(i['value'])} "
                 + " ".join(_link(u, "↗") for u in i["sources"][:5]) for i in meta["indicators"]]
        cards.append(_card(t("Indicators"), f"<details><summary>{len(lines)}</summary>"
                                            f"{_items(lines)}</details>"))
    if meta.get("packages"):
        cards.append(_card(t("Public packages under this username"), "".join(
            f"<p><b>{escape(p['source'])}</b> ({escape(p['username'])}, {len(p['items'])}): "
            + (" · ".join(_link(i["url"], i["name"]) for i in p["items"][:40]) or escape(t(p["error"])))
            + "</p>" for p in meta["packages"])))
    if meta.get("recent_posts"):
        cards.append(_card(t("Recent public posts"), "".join(
            f"<p>{_link(f['url'], site_label(f['site']) + ': ' + f['username'])}</p>" + _items([
                f"<b>{escape(p['date'])}</b> {_link(p['url'], p['text'])}" for p in f["posts"]])
            for f in meta["recent_posts"])))
    if any(f["items"] for f in meta.get("companies") or []):
        cards.append(_card(t("Companies under this name"), "<p>" + escape(
            t("Somebody else may have the same name, so check each entry.")) + "</p>" + _items([
                _link(i["url"], i["company"]) + escape(" — " + ", ".join(filter(None, [
                    i["person"], i["role"], i["place"], t("former") if i["current"] is False else ""])))
                + f' <span class="meta">({escape(f["source"])})</span>'
                for f in meta["companies"] for i in f["items"]])))
    if meta.get("manual_links"):
        cards.append(_card(t("Open these by hand (they need a browser or a login)"),
                           " · ".join(_link(u, n) for n, u in meta["manual_links"].items())))
    body = []
    for r in results:
        m = r.metadata
        detail = [escape(" — ".join(dict.fromkeys(filter(
            None, (m.get("name") or m.get("title"), m.get("description"))))))]
        # A link, never an <img>: opening the report must not contact the sites.
        if m.get("avatar"):
            detail.append(_link(m["avatar"], f"[{t('picture')}]"))
        if r.derived:
            detail.append(f'<span class="tag">{escape(t("derived form"))}</span>')
        if r.name_match:
            detail.append(f'<span class="tag confirmed">{escape(t("name match"))}</span>')
        detail += [f"<br><b>{escape(t(k))}</b>: {escape(v)}" for k, v in r.facts.items()]
        if r.keywords:
            detail.append(f'<span class="tag confirmed">{escape(", ".join(r.keywords))}</span>')
        if m.get("archive"):
            detail.append(_link(m["archive"], f"[{t('archived copy')}]"))
        if r.found_via:
            detail.append(f"<br><i>{escape(t('via'))} {escape(site_label(r.found_via))}</i>")
        detail += ["→ " + _link(x["url"], f"{x['site']}: {x['username']}") for x in r.links]
        body.append((label_of(r), r.score, [
            escape(r.username), _link(r.url, site_label(r.site)), escape(t(r.category)),
            " ".join(detail), escape(", ".join(map(reason, r.reasons)))]))
    return _page(
        " · ".join([meta.get("finished", ""),
                    ", ".join(filter(None, [meta.get("full_name"), *meta.get("usernames", [])]))]),
        [t("A matching username does not prove that accounts belong to the same person."),
         t("Blocked means the site could not be checked automatically, not that the account is missing.")],
        cards, ["Username", "Site", "Category", "Details", "Evidence"], body, header, rows,
        shown={"confirmed", "probable", "review", "needs_browser", "blocked"})


def _domain_page(subdomains, meta, header, rows) -> str:
    cards = []
    hints = [s for s in subdomains if s.potential_takeover]
    if hints:
        cards.append(_card(t("Potential takeover: review these DNS records"), _items([
            f'<span dir="ltr">{escape(s.name)} → {escape(s.cname[-1])}</span> '
            f"({escape(s.potential_takeover)})" for s in hints])))
    if meta.get("registration"):
        cards.append(_card(t("Registration"), _items([
            f"<b>{escape(t(k))}</b>: {escape(v)}" for k, v in meta["registration"].items()])))
    if meta.get("records"):
        cards.append(_card(t("DNS records"), _items([
            f'<b>{escape(k)}</b>: <span dir="ltr">{escape(v)}</span>'
            for k, values in meta["records"].items() for v in values]
            + [f"⚠ {escape(t(a))}" for a in meta.get("advice", [])])))
    if meta.get("leaks"):
        cards.append(_card(t("Known leaks of this site"), _items([
            f"<b>{escape(x['date'])}</b> " + _link(x["url"], x["name"])
            + f" — {x['accounts']:,}: {escape(', '.join(x['data']))}" for x in meta["leaks"]])))
    if meta.get("changes"):
        cards.append(_changes_card(meta["changes"]))
    panels = [s for s in subdomains if s.panel]
    if panels:
        cards.append(_card(t("Login pages and panels open to everybody"), _items([
            _link(s.url, s.name) + f": {escape(t(s.panel))}" for s in panels])))
    if meta.get("related_accounts"):
        cards.append(_card(t("Accounts that mention this domain"), _items([
            _link(a["url"], a["label"]) for a in meta["related_accounts"]])))
    if meta.get("readme_mentions"):
        cards.append(_card(t("Public README files that mention this domain"), _items([
            _link(m["url"], m["repository"]) for m in meta["readme_mentions"]])))
    body = [(s.state, s.status_code or 0, [
        _link(s.url or f"https://{s.name}", s.name),
        escape(" ".join([*("→ " + c for c in s.cname), *s.addresses])),
        escape(" · ".join(filter(None, [
            s.title, ", ".join(s.technologies) or s.server, s.network,
            f"icon {s.favicon_hash}" if s.favicon_hash is not None else "",
            f"{s.length} B" if s.length else ""]))),
        escape(", ".join(s.sources)),
        escape(", ".join(filter(None, [
            t("wildcard DNS") if s.wildcard else "",
            f"{t('potential takeover')}: {s.potential_takeover}" if s.potential_takeover else "",
            f"{t('Username')}: {', '.join(s.related)}" if s.related else ""])))])
        for s in subdomains]
    return _page(f'{meta.get("finished", "")} · {meta["domain"]}',
                 [t("A takeover hint is a reason to check a record, not proof. Nothing was claimed.")],
                 cards, ["Subdomain", "DNS", "Details", "Sources", "Notes"], body, header, rows,
                 shown={s.state for s in subdomains}, number="HTTP")


def _page(subtitle, notes, cards, columns, body, header, rows, shown, number="Score") -> str:
    labels = list(dict.fromkeys(label for label, _, _ in body))
    boxes = "".join(
        f'<label><input type="checkbox" value="{escape(k)}"{" checked" if k in shown else ""}> '
        f"{escape(words(k))} ({sum(label == k for label, _, _ in body)})</label>" for k in labels)
    lines = "\n".join(
        f'<tr data-s="{escape(label)}" data-n="{score}" data-i="{i}">'
        f'<td><span class="tag {label.replace(" ", "_")}">{escape(words(label))}</span></td>'
        f'<td data-v="{score}">{score}</td>'
        + "".join(f'<td dir="auto">{c}</td>' for c in cells) + "</tr>"
        for i, (label, score, cells) in enumerate(body))
    heads = "".join(f"<th><button>{escape(t(c))}</button></th>" for c in ("Result", number, *columns))
    # "<" is escaped so that no page title can close the script element.
    data = json.dumps({"header": header, "rows": [["" if v is None else v for v in r] for r in rows]},
                      ensure_ascii=False).replace("<", "\\u003c")
    parts = {
        "LANG": i18n.language(), "DIR": "rtl" if i18n.language() == "ar" else "ltr",
        "META": escape(subtitle), "NOTES": "<br>".join(map(escape, notes)), "CARDS": "".join(cards),
        "FILTER": escape(t("Filter")), "MIN": escape(t("Minimum score")),
        "HIDE": "" if number == "Score" else " hidden", "BOXES": boxes,
        "EXPORT": escape(t("Export visible rows")), "HEADS": heads, "ROWS": lines, "DATA": data}
    # One pass, so that text from a site can never be taken for a placeholder.
    return re.sub(r"@@([A-Z]+)@@", lambda m: parts[m[1]], _PAGE)


_PAGE = """<!DOCTYPE html>
<html lang="@@LANG@@" dir="@@DIR@@"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>OsintPeek</title>
<style>
:root{color-scheme:light dark;--line:#8884}
body{font:15px/1.5 system-ui,sans-serif;margin:2rem auto;max-width:1200px;padding:0 1rem}
h1{font-size:1.4rem;margin:0}.meta,td:last-child{opacity:.75;font-size:.85rem}
.bar{display:flex;flex-wrap:wrap;gap:.5rem 1rem;margin:1rem 0;align-items:center}
input[type=search],input[type=number]{padding:.4rem .6rem;font:inherit}
input[type=search]{min-width:14rem}input[type=number]{width:4.5rem}
.bar button{font:inherit;padding:.35rem .8rem;cursor:pointer}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{text-align:start;padding:.45rem .6rem;border-bottom:1px solid var(--line);vertical-align:top}
th button{all:unset;cursor:pointer;font-weight:600}th button:focus-visible{outline:2px solid}
td{overflow-wrap:anywhere}td:first-child,td:nth-child(2){white-space:nowrap}
td:nth-child(3),td:nth-child(4){min-width:8rem}
.card{border:1px solid var(--line);border-radius:.5rem;padding:.6rem 1rem;margin:.8rem 0}
.card h2{font-size:1rem;margin:0 0 .3rem}.card ul{margin:.3rem 0;padding:0 .3rem;list-style-position:inside}
summary{cursor:pointer}
.tag{padding:.1rem .5rem;border-radius:1rem;font-size:.8rem;background:#8883;white-space:nowrap}
.confirmed,.live{background:#1a7f37;color:#fff}.probable,.likely{background:#0969da;color:#fff}
.review,.parked,.soft_404{background:#9a6700;color:#fff}
.blocked,.needs_browser{background:#8250df;color:#fff}
.stat{display:inline-flex;gap:.4rem;align-items:center;margin-inline-end:1.2rem}.stat meter{width:6rem}
@media print{.bar{display:none}body{max-width:none;margin:0;font-size:11px}.meta{font-size:inherit}
 tr,.card li{break-inside:avoid}}
</style></head><body>
<h1>OsintPeek</h1><p class="meta">@@META@@</p>
<p class="meta">@@NOTES@@</p>
@@CARDS@@
<div class="bar"><input type="search" placeholder="@@FILTER@@…" aria-label="@@FILTER@@">
<label@@HIDE@@>@@MIN@@ <input type="number" min="0" value="0"></label>@@BOXES@@
<span>@@EXPORT@@: <button id="csv">CSV</button> <button id="json">JSON</button></span></div>
<div class="wrap"><table><thead><tr>@@HEADS@@</tr></thead>
<tbody>
@@ROWS@@
</tbody></table></div>
<script type="application/json" id="data">@@DATA@@</script>
<script>
const $=s=>document.querySelector(s),body=$('tbody'),rows=[...body.rows],
 search=$('[type=search]'),min=$('[type=number]'),boxes=[...document.querySelectorAll('[type=checkbox]')],
 data=JSON.parse($('#data').textContent);
function show(){const q=search.value.toLowerCase(),on=new Set(boxes.filter(b=>b.checked).map(b=>b.value));
 for(const r of rows)r.hidden=!on.has(r.dataset.s)||+r.dataset.n<+min.value||
  !r.textContent.toLowerCase().includes(q)}
search.oninput=min.oninput=show;boxes.forEach(b=>b.onchange=show);show();
document.querySelectorAll('th button').forEach((b,i)=>{let dir=1;b.onclick=()=>{
 const v=r=>r.cells[i].dataset.v??r.cells[i].textContent;
 rows.sort((x,y)=>dir*v(x).localeCompare(v(y),undefined,{numeric:true}));dir=-dir;body.append(...rows)}});
function save(name,text,type){const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([text],{type}));a.download=name;a.click();
 setTimeout(()=>URL.revokeObjectURL(a.href),1000)}
const visible=()=>rows.filter(r=>!r.hidden).map(r=>data.rows[r.dataset.i]);
const cell=v=>{v=String(v);if(/^[=+\\-@\\t\\r]/.test(v))v="'"+v;return '"'+v.replaceAll('"','""')+'"'};
$('#csv').onclick=()=>save('osintpeek.csv',[data.header,...visible()].map(r=>r.map(cell).join(',')).join('\\r\\n'),'text/csv');
$('#json').onclick=()=>save('osintpeek.json',JSON.stringify(visible().map(r=>
 Object.fromEntries(data.header.map((h,i)=>[h,r[i]]))),null,2),'application/json');
</script></body></html>
"""
