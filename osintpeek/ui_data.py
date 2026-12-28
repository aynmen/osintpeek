"""Reads a scan for the graphical interface, also while it is still being written."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from pathlib import Path

from .cli_tools import saved_meta
from .domains import Subdomain, best_first, shown_state
from .graph import Graph, domain_graph, people_graph
from .i18n import reason, site_label, t
from .identity import evidence_text, group_accounts
from .models import CHECK, NOT_SEEN, SEEN, Result
from .noise import REASONS as NOISE
from .noise import is_noise, why_noise
from .overview import UNREACHABLE, by_username, overview, unreachable
from .photos import (
    profile_pictures,
)
from .pivots import all_leads, leads_of
from .places import map_places
from .report import (
    label_of,
    sort_results,
    words,
)
from .sites import well_known
from .ui_command import short

GRAPH_LIMIT = 1500
LEADS_LIMIT = 60
UNANSWERED_LIMIT = 40

CARD_FACTS = ("bio", "occupation", "company", "location", "followers", "last active", "joined")


def account_key(result: Result) -> str:
    return hashlib.sha256(f"{result.site}\n{result.username}".encode()).hexdigest()[:20]


def query(folder: Path, sql: str) -> list[tuple]:
    path = folder / "scan.db"
    if not path.exists():
        return []
    try:
        db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return []  # not created completely yet; the next look will succeed


def run_info(folder: Path) -> dict:
    try:
        run = json.loads((folder / "run.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return run if isinstance(run, dict) else {}


def title_of(run: dict) -> str:
    return run.get("domain") or run.get("full_name") or short([*(run.get("emails") or []),
                                                                *(run.get("usernames") or [])])


def row_id(r: Result) -> str:
    """The same as in the graph."""
    return f"account:{r.site}: {r.username}".lower()


_KEYS = {"id", "source", "target", "url", "key"}  # compared by the window, not read by people


def _labelled(value: object) -> object:
    """Names of sites that OsintPeek itself made, such as "Steam (number)", in the user's language."""
    if isinstance(value, dict):
        return {k: v if k in _KEYS else _labelled(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_labelled(v) for v in value]
    return site_label(value) if isinstance(value, str) else value


def scan_data(folder: Path, finished: bool, tag: str) -> dict:
    """Graph, table rows and totals of one scan."""
    return _labelled(_scan_data(folder, finished, tag))


def _scan_data(folder: Path, finished: bool, tag: str) -> dict:
    run = run_info(folder)
    statuses = Counter(r[0] for r in query(folder, "SELECT status FROM tasks"))
    counts = {words(s): n for s, n in statuses.items()}
    if query(folder, "SELECT 1 FROM results WHERE type='subdomain' LIMIT 1"):
        found = best_first([Subdomain(**json.loads(r[0])) for r in
                            query(folder, "SELECT raw_meta FROM results WHERE type='subdomain'")])
        domain = run.get("domain") or min((s.name for s in found), key=len)
        history = query(folder, "SELECT at, target, change, old, new FROM changes ORDER BY rowid DESC LIMIT 200")
        rows = [{"id": f"domain:{s.name}", "status": t(shown_state(s)), "code": shown_state(s),
                 "score": s.status_code or 0,
                 "name": s.name, "url": s.url or f"https://{s.name}",
                 "about": " · ".join(filter(None, [s.title, ", ".join(s.technologies) or s.server, s.network])),
                 "details": _domain_details(s), "why": ", ".join(s.sources)} for s in found]
        drawn = found
        if len(found) > GRAPH_LIMIT:  # wildcard domains have tens of thousands of dead names
            drawn = [s for s in found if s.state != "not resolved"][:GRAPH_LIMIT]
        meta = saved_meta(folder)
        return {"kind": "domain", "graph": _export(domain_graph(domain, drawn, meta.get("records")), tag),
                "rows": rows, "records": meta.get("records") or {},
                "leaks": meta.get("leaks") or [],
                "advice": [t(a) for a in meta.get("advice") or []],
                "registration": {t(k): v for k, v in (meta.get("registration") or {}).items()},
                "states": [{"name": t(k), "count": n} for k, n in Counter(map(shown_state, found)).most_common()],
                "wildcard": sum(shown_state(s) == "wildcard DNS" for s in found),
                "technologies": [{"name": k, "count": n} for k, n in Counter(
                    x for s in found for x in s.technologies).most_common(12)],
                "left_out": len(found) - len(drawn),
                "counts": counts, "changes": [
                    {"at": at, "target": target, "change": t(change), "old": old, "new": new}
                    for at, target, change, old, new in history]}
    results = [Result.from_dict(json.loads(r[0])) for r in query(
        folder, "SELECT raw_meta FROM results WHERE type='account' AND confidence IS NOT NULL")]
    groups = group_accounts(results) if finished else []
    meta = saved_meta(folder)
    trail = meta.get("trail") or []
    history = query(folder, "SELECT at, target, change, old, new FROM changes ORDER BY rowid DESC LIMIT 200")
    rows = [{"id": row_id(r), "site": site_label(r.site),
             "username": r.username, "category": t(r.category.lower()),
             "status": words(label_of(r)), "code": label_of(r),
             "score": r.score, "name": f"{site_label(r.site)}: {r.username}", "url": r.url,
             "about": r.facts.get("name") or r.metadata.get("name") or r.metadata.get("title") or "",
             "details": {t(k): v for k, v in r.facts.items()},
             "facts": [[t(k), r.facts[k]] for k in CARD_FACTS if r.facts.get(k)],
             "keywords": r.keywords, "archive": r.metadata.get("archive", ""),
             "leads": leads_of(r), "note": reason(CHECK) if CHECK in r.reasons else "",
             "why": ", ".join(map(reason, r.reasons))}
            for r in sorted(sort_results(results), key=lambda r: CHECK not in r.reasons)]
    numbers = overview(results)
    numbers["categories"] = [{**c, "name": t(c["name"])} for c in numbers["categories"]]
    numbers["timeline"] = [{**d, "event": t(d["event"])} for d in numbers["timeline"]]
    facts = [{"name": t(k), "values": [{"value": v["value"], "sites": v["sites"][:8]} for v in values[:6]]}
             for g in groups[:1] for k, values in g["facts"].items() if k != "public id"]
    evidence = [{"level": t(g["level"]), "score": g["score"], "accounts": len(g["accounts"]),
                 "evidence": [evidence_text(e) for e in g["evidence"][:12]]} for g in groups]
    names = run.get("usernames") or []
    refused = Counter(dict(query(folder, "SELECT target, count(*) FROM tasks WHERE type='account' AND status IN "
                                          "('blocked', 'needs_browser', 'error') GROUP BY target")))
    drawn = sorted(results, key=lambda r: -r.score)[:GRAPH_LIMIT]
    shown = {(r.site, r.username.lower()) for r in drawn}
    kept = [{**g, "accounts": [a for a in g["accounts"] if (a["site"], a["username"].lower()) in shown]}
            for g in groups] if len(drawn) < len(results) else groups
    return {"kind": "people", "graph": _export(people_graph(drawn, kept, trail), tag), "rows": rows,
            "left_out": len(results) - len(drawn),
            "usernames": by_username(names, results, refused) if len(names) > 1 else [],
            "counts": counts, "groups": evidence, "overview": numbers, "facts": facts, "changes": [
                {"at": at, "target": target, "change": t(change), "old": old, "new": new}
                for at, target, change, old, new in history],
            "trail": [{**s, "why": t(s["why"])} for s in trail], "map": map_places(results),
            "owners": [{**o, "facts": {t(k): v for k, v in o["facts"].items()}} for o in meta.get("owners") or []],
            "posts": [{**f, "site": site_label(f["site"])} for f in meta.get("recent_posts") or []],
            "companies": meta.get("companies") or [],
            "packages": meta.get("packages") or [], "leads": all_leads(results)[:LEADS_LIMIT],
            "noise": _noise(folder),
            "unanswered": _unanswered(folder, run) if finished else [],
            "problem": t(UNREACHABLE) if unreachable(statuses) else "",
            "pictures": len(profile_pictures(results))}


def _unanswered(folder: Path, run: dict) -> list[dict]:
    """Well-known sites that did not say whether the account exists. Without this list they look like sites
    where the person has none."""
    order, guessed, out = well_known(), {n.lower() for n in run.get("derived") or []}, []
    for (raw,) in query(folder, "SELECT r.raw_meta FROM results r JOIN tasks t USING (target, type, source) WHERE "
                                "r.type='account' AND (t.status IN ('blocked', 'needs_browser', 'error') "
                                "OR r.raw_meta LIKE '%seen_by_hand%')"):
        r = Result.from_dict(json.loads(raw))
        if r.site in order and r.username.lower() not in guessed and not is_noise(r):
            last = r.reasons[-1] if r.reasons else ""  # what the browser saw says more than that it was needed
            out.append((order[r.site], {"name": f"{site_label(r.site)}: {r.username}", "url": r.url,
                                        "why": reason(last), "key": account_key(r),
                                        "said": {SEEN: "yes", NOT_SEEN: "no"}.get(last, "")}))
    return [x for _, x in sorted(out, key=lambda x: (x[0], x[1]["name"]))][:UNANSWERED_LIMIT]


def _noise(folder: Path) -> list[dict]:
    """What was filtered out, so that a person can check the filter."""
    out = []
    for (raw,) in query(folder, "SELECT raw_meta FROM results WHERE type='account' AND confidence IS NULL AND "
                                + "(" + " OR ".join(f"raw_meta LIKE '%\"{r}\"%'" for r in NOISE) + ")"):
        r = Result.from_dict(json.loads(raw))
        if is_noise(r):
            out.append({"name": f"{site_label(r.site)}: {r.username}", "url": r.url, "why": reason(why_noise(r))})
    return sorted(out, key=lambda x: x["name"].lower())[:200]


def _domain_details(s: Subdomain) -> dict[str, str]:
    values = {"DNS": ", ".join([*s.cname, *s.addresses]), t("network"): s.network, t("Title"): s.title,
              t("Technologies"): ", ".join(s.technologies) or s.server, t("Login or control panel"): t(s.panel),
              t("Icon hash"): str(s.favicon_hash) if s.favicon_hash is not None else "",
              t("potential takeover"): s.potential_takeover, t("Username"): ", ".join(s.related)}
    return {k: v for k, v in values.items() if v}


def _export(graph: Graph, tag: str) -> dict:
    data = json.loads(graph.to_json())
    # "Jane #1" of one scan is not "Jane #1" of another.
    rename = {n["id"]: f"{n['id']}@{tag}" for n in data["nodes"] if n["type"] == "person"}
    for node in data["nodes"]:
        node["id"] = rename.get(node["id"], node["id"])
    for edge in data["edges"]:
        edge["source"], edge["target"] = (rename.get(edge[k], edge[k]) for k in ("source", "target"))
    return data
