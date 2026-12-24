"""Ready search templates ("dorks"): what is searched for, joined with a platform, a city,
a domain or a kind of file. Only links are made; nothing is sent before somebody opens one."""

from __future__ import annotations

import re
from urllib.parse import quote

from .i18n import load_config, save_config, t
from .people import ENGINES

FIELDS = ("target", "city", "domain", "platform", "filetype")
PRESETS = {
    "Mentions anywhere": '"{target}" "{city}"',
    "On one platform": '"{target}" "{city}" site:{platform}',
    "Profiles on social networks": '"{target}" "{city}" (site:instagram.com OR site:facebook.com OR site:x.com '
                                   'OR site:tiktok.com OR site:linkedin.com/in)',
    "On one domain": '"{target}" site:{domain}',
    "Files of one kind": '"{target}" "{city}" site:{domain} filetype:{filetype}',
    "Resumes": '"{target}" "{city}" (resume OR CV OR "curriculum vitae" OR "السيرة الذاتية") filetype:{filetype}',
    "Pages with the name in the title": 'intitle:"{target}" "{city}"',
    "Addresses that contain it": 'inurl:"{target}" site:{platform}',
    "Without its own site": '"{target}" "{city}" -site:{domain}',
}
SAVED_LIMIT, LENGTH = 50, 500


def fill(template: str, values: dict[str, str]) -> str:
    """The finished query. A part whose field is empty is left out."""
    unknown = [n for n in re.findall(r"\{(\w*)\}", template) if n not in FIELDS]
    if unknown:
        raise ValueError(t("unknown field in the template: {name}", name="{" + unknown[0] + "}"))
    clean = {k: re.sub(r'["\s]+', " ", values.get(k) or "").strip() for k in FIELDS}
    for key in ("domain", "platform"):
        clean[key] = re.sub(r"^https?://|/+$|\s", "", clean[key])
    clean["filetype"] = re.sub(r"[^\w]", "", clean["filetype"])
    if not clean["target"] or "{target}" not in template:
        raise ValueError(t("The template needs {target} and something to search for", target="{target}"))
    for name, value in clean.items():
        if not value:
            template = re.sub(rf'[^\s"()]*"?\{{{name}\}}"?[^\s"()]*', "", template)
    # In one step, so that braces in a value are not taken for a field.
    query = re.sub(r"\{(\w+)\}", lambda m: clean[m[1]], template)
    return " ".join(re.sub(r"\(\s*\)", "", query).split())


def search(template: str, values: dict[str, str]) -> tuple[str, dict[str, str]]:
    """The query and its links, by search engine."""
    query = fill(template, values)
    return query, {name: start + quote(query, safe="") for name, start in ENGINES.items()}


def saved() -> dict[str, str]:
    own = load_config().get("dorks")
    return {k: v for k, v in own.items() if isinstance(v, str)} if isinstance(own, dict) else {}


def keep(name: str, template: str) -> None:
    """Saves a template of the user; an empty one is removed."""
    own = saved()
    if template:
        fill(template, dict.fromkeys(FIELDS, "x"))
        if len(own) >= SAVED_LIMIT and name not in own:
            raise ValueError(t("No more than {n} templates can be saved", n=SAVED_LIMIT))
        own[name] = template
    else:
        own.pop(name, None)
    save_config(dorks=own)


def templates() -> list[dict]:
    return [*({"name": t(n), "template": x, "own": False} for n, x in PRESETS.items()),
            *({"name": n, "template": x, "own": True} for n, x in saved().items())]
