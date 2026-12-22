"""Compares two scans. Only definite answers count: a site that was blocked, or
a DNS lookup that failed, is never reported as something that disappeared."""

from __future__ import annotations

from .extract import ACTIVITY
from .models import Result, Status
from .pictures import same_picture

_PROBED = ("live", "http error", "parked", "soft 404")


def _change(target: str, change: str, old: object = "", new: object = "") -> dict:
    def text(value: object) -> str:
        return ", ".join(map(str, value)) if isinstance(value, (list, set)) else str(value or "")
    return {"target": target, "change": change, "old": text(old), "new": text(new)}


def compare_domains(old: dict[str, dict], new: list[dict]) -> list[dict]:
    out = []
    for s in new:
        name, before = s["name"], old.get(s["name"])
        if before is None:
            # An old name without DNS only means that another source answered this time.
            if s["addresses"] or s["cname"]:
                out.append(_change(name, "new subdomain", new=s["addresses"] or s["cname"]))
            continue
        if "dns error" in (s["state"], before["state"]):
            continue
        if before["addresses"] and not s["addresses"]:
            out.append(_change(name, "no longer resolves", before["addresses"]))
        elif s["addresses"] and not before["addresses"]:
            out.append(_change(name, "resolves now", new=s["addresses"]))
        # Large sites rotate within one pool of addresses, so one in common is enough.
        elif s["addresses"] and not set(s["addresses"]) & set(before["addresses"]) \
                and (not s.get("network") or s.get("network") != before.get("network")):
            out.append(_change(name, "address changed", before["addresses"], s["addresses"]))
        if s["addresses"] and before["addresses"] and s["cname"] != before["cname"]:
            out.append(_change(name, "CNAME changed", before["cname"], s["cname"]))
        if s["state"] in _PROBED and before["state"] in _PROBED:
            for key, label in (("state", "state changed"), ("status_code", "HTTP status changed"),
                               ("title", "title changed"), ("favicon_hash", "icon changed"),
                               ("panel", "panel changed")):
                if s.get(key) != before.get(key):
                    out.append(_change(name, label, before.get(key), s.get(key)))
        if s["potential_takeover"] and not before["potential_takeover"]:
            out.append(_change(name, "potential takeover", new=s["potential_takeover"]))
    return out


def compare_accounts(old: list[Result], new: list[Result], *, all_new: bool = False) -> tuple[list[dict], int]:
    """The changes, and how many accounts could not be compared. With `all_new`, both lists
    come from the same search, so an account that only the second one has is new as well."""
    before = {(r.site, r.username.lower()): r for r in old}
    definite = (Status.FOUND, Status.NOT_FOUND)
    out, unknown = [], 0
    for r in new:
        past = before.get((r.site, r.username.lower()))
        if past is None and all_new and r.status is Status.FOUND:
            out.append(_change(f"{r.site}: {r.username}", "new account", new=r.url))
        if past is None or Status.FOUND not in (r.status, past.status):
            continue
        if r.status not in definite or past.status not in definite:
            unknown += 1
            continue
        label = f"{r.site}: {r.username}"
        if past.status is Status.NOT_FOUND:
            out.append(_change(label, "new account", new=r.url))
        elif r.status is Status.NOT_FOUND:
            out.append(_change(label, "account gone", past.url))
        else:
            for key in dict.fromkeys([*past.facts, *r.facts]):
                # A missing value is often just a page that loaded differently.
                if key in ("public id", "first archived", "last archived", *ACTIVITY):
                    continue
                if r.facts.get(key) and r.facts[key] != past.facts.get(key):
                    out.append(_change(label, f"{key} changed", past.facts.get(key), r.facts[key]))
            if r.picture_hash and past.picture_hash \
                    and not same_picture(int(past.picture_hash, 16), int(r.picture_hash, 16)):
                out.append(_change(label, "picture changed", new=r.url))
            links = {x["url"] for x in past.links}
            out += [_change(label, "new link", new=x["url"]) for x in r.links if x["url"] not in links]
    return out, unknown
