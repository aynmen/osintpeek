"""Turns a form of the graphical interface into a command."""

from __future__ import annotations

import re
from pathlib import Path

from . import setup
from .domains import clean_domain
from .i18n import t
from .names import normalise, read_names
from .sites import DEPTHS, ID_TYPES, read_id

CHECK_SITES = 300  # in one daily test
LIST_LIMIT = 2000  # usernames in one search


class BadRequest(ValueError):
    """Shown to the user as it is."""


def field(params: dict, key: str, required: str = "", limit: int = 2000) -> str:
    value = str(params.get(key) or "").strip()
    if required and not value:
        raise BadRequest(required)
    if value.startswith("-") or len(value) > limit or any(not c.isprintable() for c in value):
        raise BadRequest(t("this value cannot be used: {name}", name=value[:80]))
    return value


def short(names: list[str]) -> str:
    return ", ".join(names[:4]) + (f" +{len(names) - 4}" if len(names) > 4 else "")


def domain_field(params: dict) -> str:
    text = field(params, "domain", t("Enter a domain"))
    domain = clean_domain(text)
    if not domain:
        raise BadRequest(t("not a domain: {name}", name=text))
    return domain


def build_command(feature: str, params: dict, folder: Path, people: Path | None = None) -> tuple[str, list[str]]:
    """The title of a job and its arguments. Only known options can get through."""
    def flags(*names: str) -> list[str]:
        return [f"--{n.replace('_', '-')}" for n in names if params.get(n) is True]

    def hours() -> str:
        try:
            value = float(24 if params.get("hours") in (None, "") else params["hours"])
        except (TypeError, ValueError):
            value = 0
        if not 1 <= value <= 720:
            raise BadRequest(t("Choose between 1 and 720 hours"))
        return f"--watch={value:g}"

    if feature in ("username", "number", "list", "name", "ideas", "chain", "person"):
        depth = params.get("depth") if params.get("depth") in DEPTHS else "quick"
        argv = ["search", f"--output={folder}", "--no-photos", f"--depth={depth}",
                *flags("browser", "by_hand", "compare_photos", "strict", "no_branch", "archive", "screenshots",
                        "tor", "i2p")]
        for key in ("only", "exclude", "country", "category", "keywords"):
            if field(params, key):
                argv.append(f"--{key}={field(params, key)}")
        if params.get("smart") is True and feature in ("username", "name"):
            argv.append("--smart")
            year = field(params, "year")
            if year and not re.fullmatch(r"(19|20)\d\d", normalise(year)):
                raise BadRequest(t("Write the year with four digits"))
            argv += [f"--year={normalise(year)}"] if year else []
        if feature == "number":
            kind = params.get("id_type")
            if kind not in ID_TYPES:
                raise BadRequest(t("Choose the site that the number belongs to"))
            numbers = field(params, "usernames", t("Enter an account number")).split()
            if not all(read_id(kind, n) for n in numbers):
                raise BadRequest(t("This is no account number of the chosen site"))
            return short(numbers), [*argv, f"--id-type={kind}", *numbers]
        if feature == "name":
            title = field(params, "name", t("Enter a full name"))
            return title, [*argv, f"--name={title}", *flags("name_only")]
        if feature == "list":
            names, _ = read_names(str(params.get("usernames") or ""))
            if not names:
                raise BadRequest(t("Enter a username"))
            if len(names) > LIST_LIMIT:
                raise BadRequest(t("One search takes up to {n} usernames. Split the list.", n=LIST_LIMIT))
            return short(names), [*argv, *flags("variants", "deep"), *names]
        names = re.split(r"[\s,،]+", field(params, "usernames", t("Enter a username"), 50_000))
        names = [n for n in names if n]
        if feature == "chain":
            steps = str(params.get("steps") or 2)
            if steps not in ("1", "2", "3"):
                raise BadRequest(t("Choose one to three steps"))
            argv.append(f"--chain={steps}")
        if feature == "person":
            argv.append(hours())
        if wrong := next((n for n in names if n.startswith("-")), ""):
            raise BadRequest(t("this value cannot be used: {name}", name=wrong))
        if feature == "ideas":
            if not 2 <= len(names) <= 4:
                raise BadRequest(t("Enter two to four words"))
            return " + ".join(names), [*argv, "--permute", *names]
        return short(names), [*argv, *flags("variants", "deep"), *names]
    if feature in ("subdomains", "probe", "watch"):
        domain = domain_field(params)
        argv = ["domain", domain, f"--output={folder}"]
        if field(params, "username"):
            argv.append(f"--username={field(params, 'username')}")
        if people:
            argv.append(f"--people={people}")
        if feature == "probe":
            if params.get("authorized") is not True:
                raise BadRequest(t("Confirm first that you may test this domain"))
            argv += ["--probe", "--authorized", *flags("screenshots")]
            if field(params, "scope"):
                hosts = re.split(r"[\s,،;]+", field(params, "scope"))
                argv.append("--scope=" + ",".join("=" + h.removeprefix("=") for h in hosts if h))
        if feature == "watch":
            argv.append(hours())
        return domain, argv
    if feature == "sites_update":
        return maintenance_title(feature), ["sites", "update"]
    if feature == "sites_check":
        return maintenance_title(feature), ["sites", "check", "--depth=quick", "--concurrency=50", "--prune"]
    if feature == "sites_care":
        return maintenance_title(feature), ["sites", "check", "--depth=normal", "--concurrency=30",
                                               "--prune", f"--rotate={CHECK_SITES}"]
    if feature == "setup":
        parts = [p for p in setup.PARTS if p in (params.get("parts") or [])]
        if not parts:
            raise BadRequest("?")
        return maintenance_title(feature), ["setup", *parts]
    raise BadRequest(f"unknown feature: {feature}")


def maintenance_title(feature: str) -> str:
    """Asked for again and again, because the language of the interface may change."""
    return {"sites_update": t("Update the site list"), "sites_check": t("Test the built-in sites"),
            "sites_care": t("Look after the site list"), "setup": t("Install what is missing")}.get(feature, "")
