"""Reads a scan for the graphical interface, also while it is still being written."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from pathlib import Path

from .cli_tools import saved_meta
from .domains import Subdomain
from .graph import Graph, domain_graph, people_graph
from .i18n import reason, site_label, t
from .identity import evidence_text, group_accounts
from .models import Result
from .noise import REASONS as NOISE
from .noise import is_noise, why_noise
from .overview import by_username, overview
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
from .ui_command import short

GRAPH_LIMIT = 1500
LEADS_LIMIT = 60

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


def scan_data(folder: Path, finished: bool, tag: str) -> dict:
    """Graph, table rows and totals of one scan."""
    run = run_info(folder)
    counts = {words(s): n for s, n in Counter(r[0] for r in query(folder, "SELECT status FROM tasks")).items()}
    if query(folder, "SELECT 1 FROM results WHERE type='subdomain' LIMIT 1"):
        found = [Subdomain(**json.loads(r[0])) for r in
                 query(folder, "SELECT raw_meta FROM results WHERE type='subdomain'")]
        domain = run.get("domain") or min((s.name for s in found), key=len)
        history = query(folder, "SELECT at, target, change, old, new FROM changes ORDER BY rowid DESC LIMIT 200")
        rows = [{"id": f"domain:{s.name}", "status": t(s.state), "code": s.state, "score": s.status_code or 0,
                 "name": s.name, "url": s.url or f"https://{s.name}",
                 "about": " · ".join(filter(None, [s.title, ", ".join(s.technologies) or s.server, s.network])),
                 "details": _domain_details(s), "why": ", ".join(s.sources)} for s in found]
        drawn = found
        if len(found) > GRAPH_LIMIT:  # wildcard domains have tens of thousands of dead names
            drawn = [s for s in found if s.state != "not resolved"][:GRAPH_LIMIT]
        meta = saved_meta(folder)
        return {"kind": "domain", "graph": _export(domain_graph(domain, drawn, meta.get("records")), tag),
                "rows": rows, "records": meta.get("records") or {},
                "advice": [t(a) for a in meta.get("advice") or []],
                "registration": {t(k): v for k, v in (meta.get("registration") or {}).items()},
                "states": [{"name": t(k), "count": n} for k, n in Counter(s.state for s in found).most_common()],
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
    rows = [{"id": f"account:{r.site}: {r.username}".lower(), "site": site_label(r.site),
             "username": r.username, "category": t(r.category.lower()),
             "status": words(label_of(r)), "code": label_of(r),
             "score": r.score, "name": f"{site_label(r.site)}: {r.username}", "url": r.url,
             "about": r.facts.get("name") or r.metadata.get("name") or r.metadata.get("title") or "",
             "details": {t(k): v for k, v in r.facts.items()},
             "facts": [[t(k), r.facts[k]] for k in CARD_FACTS if r.facts.get(k)],
             "keywords": r.keywords, "archive": r.metadata.get("archive", ""),
             "leads": leads_of(r),
             "why": ", ".join(map(reason, r.reasons))} for r in sort_results(results)]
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
            "packages": meta.get("packages") or [], "leads": all_leads(results)[:LEADS_LIMIT],
            "noise": _noise(folder),
            "pictures": len(profile_pictures(results))}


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
