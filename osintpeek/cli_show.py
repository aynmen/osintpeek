"""What a search prints when it is finished."""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager

from rich.markup import escape
from rich.table import Table

from . import common
from .common import STYLE, console
from .i18n import reason, site_label, t
from .identity import collect_facts, evidence_text
from .models import Confidence, Result, Status
from .report import label_of, words
from .scan import Progress


class TerminalProgress(Progress):
    @contextmanager
    def stage(self, label: str, total: int):
        with common.progress_bar() as bar:
            task = bar.add_task(label, total=total)
            done = 0
            common.tell_window(label, 0, total)

            def advance() -> None:
                nonlocal done
                done += 1
                bar.advance(task)
                common.tell_window(label, done, total)

            yield advance

    def busy(self, label: str):
        return common.status(label)

    def found(self, result: Result) -> None:
        print_hit(result)

    def note(self, text: str) -> None:
        console.print(escape(text), highlight=False)

    def warn(self, text: str) -> None:
        console.print(f"[yellow]{escape(text)}[/]", highlight=False)


def print_hit(result: Result) -> None:
    label = result.confidence.value
    match = f" [green]({t('name match')})[/]" if result.name_match else ""
    if result.derived:
        match += f" [yellow]({t('derived form')})[/]"
    if result.keywords:
        match += f" [bold green]({escape(', '.join(result.keywords))})[/]"
    if result.found_via:
        match += f" [dim]{t('via')} {escape(site_label(result.found_via))}[/]"
    console.print(f"[{STYLE[label]}]{t(label):<9}[/] {result.score:>3}  "
                  f"{escape(site_label(result.site))}: "
                  f"{escape(result.url)}{match}", soft_wrap=True, highlight=False)


def print_trail(steps: list[dict]) -> None:
    if steps:
        console.print(f"\n[bold]{t('How one thing led to another')}[/]")
    for s in steps:
        source = f" ({escape(s['source'])})" if s["source"] else ""
        console.print(f"  {escape(s['from'])} → {escape(s['to'])} [dim]{t(s['why'])}{source}[/]",
                      highlight=False, soft_wrap=True)


_LEVEL = {"confirmed": "bold green", "likely": "cyan", "review": "yellow"}


def print_facts(facts: dict[str, list[dict]]) -> None:
    for name, values in facts.items():
        for item in values[:4]:
            console.print(f"    [bold]{t(name)}[/]: {escape(item['value'][:200])} "
                          f"[dim]({escape(site_label(', '.join(item['sites'][:4])))})[/]",
                          highlight=False, soft_wrap=True)


def identities(results: list[Result], groups: list[dict]) -> None:
    for number, group in enumerate(groups[:10], 1):
        console.print(f"\n[bold]{t('Same owner')} {number}[/]", highlight=False)
        for level, style in _LEVEL.items():
            accounts = [f"{site_label(a['site'])}: {a['username']} ({a['score']})"
                        for a in group["accounts"] if a["level"] == level]
            if accounts:
                console.print(f"    [{style}]{t(level)}[/]: {escape(', '.join(accounts))}",
                              highlight=False, soft_wrap=True)
        for item in group["evidence"][:4]:
            console.print(f"    [dim]• {escape(evidence_text(item))}[/]", highlight=False, soft_wrap=True)
        print_facts(group["facts"])
    grouped = {(a["site"], a["username"]) for g in groups for a in g["accounts"]}
    alone = [r for r in results if r.facts and r.status is Status.FOUND
             and "name_search" not in r.reasons and (r.site, r.username) not in grouped]
    if alone:
        console.print(f"\n[bold]{t('Not linked to any other account')}[/] — "
                      + t("may be different people"))
        for r in alone[:25]:
            console.print(f"  {escape(site_label(r.site))}: {escape(r.username)}", highlight=False)
            print_facts({k: [{**v[0], "sites": [r.site]}] for k, v in collect_facts([r]).items()})
        if len(alone) > 25:
            console.print("  … " + t("more in the report: {n}", n=len(alone) - 25))


def print_indicators(found: list[dict]) -> None:
    extra = [i for i in found if i["type"] in ("website", "alias")]
    if extra:
        console.print("\n[bold]" + t("Indicators") + "[/]")
        for item in extra[:15]:
            console.print(f"  {t(item['type'])}: {escape(item['value'])}  "
                          f"[dim]{escape(item['sources'][0])}[/]", highlight=False, soft_wrap=True)


def print_hidden(hidden: list[Result], well_known: set[str]) -> None:
    """--strict must not look as if these sites had said "no such user"."""
    probable = [r.site for r in hidden if r.status is Status.FOUND]
    blocked = [r.site for r in hidden if r.status in (Status.BLOCKED, Status.NEEDS_BROWSER)
               and r.site in well_known]
    if probable:
        console.print(f"[yellow]{t('Hidden by --strict, probably exist')}:[/] {escape(', '.join(probable))}",
                      highlight=False)
    if blocked:
        more = " … " + t("more: {n}", n=len(blocked) - 30) if len(blocked) > 30 else ""
        console.print(f"[yellow]{t('Could not be checked (try --browser)')}:[/] "
                      f"{escape(', '.join(blocked[:30]))}{more}", highlight=False)


def summary(results: list[Result], manual: dict[str, str]) -> None:
    if manual:
        console.print("\n[bold]" + t("Open these by hand (they need a browser or a login)") + "[/]")
        for name, url in manual.items():
            console.print(f"  {name}: {url}", highlight=False, soft_wrap=True)
    review = [r for r in results if r.confidence is Confidence.REVIEW]
    browser = [r for r in results if r.status is Status.NEEDS_BROWSER]
    blocked = [r for r in results if r.status is Status.BLOCKED]
    for title, group in ((t("Needs review"), review),
                         (t("Needs a browser (try --browser)"), browser),
                         (t("The site refused the check"), blocked)):
        if group:
            table = Table(title=f"{title} ({len(group)})", title_justify="left", box=None)
            for column in ("Site", "URL", "Why"):
                table.add_column(t(column), overflow="fold")
            for r in group[:10]:
                table.add_row(escape(site_label(r.site)), escape(r.url),
                              escape(", ".join(map(reason, r.reasons))))
            console.print(table)
            if len(group) > 10:
                console.print("  … " + t("more in the report: {n}", n=len(group) - 10))
    counts = Counter(map(label_of, results))
    console.print("\n" + "  ".join(
        f"[{STYLE[key]}]{words(key)}: {counts[key]}[/]" for key in STYLE if counts[key]))


def print_usernames(rows: list[dict]) -> None:
    table = Table(title=t("Username by username"), title_justify="left", box=None)
    table.add_column(t("Username"), overflow="fold")
    for key in ("confirmed", "probable", "review"):
        table.add_column(t(key), justify="right")
    table.add_column(t("no answer"), justify="right")
    for r in rows[:50]:
        table.add_row(escape(r["username"]), *(str(r[k] or "–") for k in (
            "confirmed", "probable", "review", "refused")))
    console.print()
    console.print(table)
    if len(rows) > 50:
        console.print("  … " + t("more in the report: {n}", n=len(rows) - 50))
