"""Quick lookups of one thing: an e-mail address, a telephone number, a profile page."""

from __future__ import annotations

import asyncio

import httpx
from rich.markup import escape

from . import common, dorks
from .common import UsageError, console
from .i18n import failure, t
from .mail import BAD, OK, check_address
from .net import FetchError, first
from .owner import Owner, find_owner
from .people import search_links
from .profile import read_page
from .providers import disabled_sources


async def check_addresses(addresses: list[str], proxies: list[str] = ()) -> list:
    if not addresses:
        return []
    async with httpx.AsyncClient(timeout=15, proxy=first(proxies)) as client:
        return list(await asyncio.gather(*(check_address(client, a) for a in addresses)))


def print_mail(checks: list) -> None:
    console.print("\n[bold]" + t("E-mail addresses") + "[/]")
    for check in checks:
        style = {OK: "green", BAD: "red"}.get(check.status, "yellow")
        detail = f" ({t(check.detail)})" if check.detail else ""
        console.print(f"  {escape(check.address)}: [{style}]{t(check.status)}[/]{detail}",
                      highlight=False)
    console.print("  [dim]" + t("This checks the domain. Whether the mailbox itself exists cannot be "
                                "known without writing to it.") + "[/]")


def cmd_email(args) -> int:
    checks = asyncio.run(check_addresses(args.addresses, common.proxies_from(args)))
    print_mail(checks)
    if args.owner:
        for check in checks:
            if check.detail != "invalid spelling":
                print_owner(asyncio.run(find_owner(check.address, disabled_sources(),
                                                    proxy=first(common.proxies_from(args)))))
    return 1 if any(c.status == BAD for c in checks) else 0


def print_owner(owner: Owner) -> None:
    def line(text: str) -> None:
        console.print("  " + escape(text), highlight=False, soft_wrap=True)

    console.print(f"\n[bold]{escape(owner.address)}[/]")
    for source, finding in owner.found.items():
        console.print(f"[cyan]{escape(source)}[/]")
        for name in finding.names:
            line(f"{t('name')}: {name}")
        for key, value in finding.facts.items():
            line(f"{t(key)}: {value}")
        for a in finding.accounts:
            line(f"{a['site']}: {a['url']}")
        for m in finding.mentions:
            line(f"{m['title']}: {m['url']}")
    if not owner.found:
        line(t("Nothing public was found under this address."))
    for source, why in owner.failed.items():
        line(f"{source}: {t(why)}")
    if owner.empty:
        line(f"{t('Searched without a match')}: {', '.join(owner.empty)}")


def cmd_phone(args) -> int:
    from .phone import read_number

    try:
        number = read_number(args.number, args.country)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    console.print("  ".join(number["forms"]), highlight=False, markup=False)
    if not number["valid"]:
        console.print("[yellow]" + t("No such number can exist.") + "[/]")
    for key, value in number["facts"].items():
        console.print(f"  {t(key)}: {value}", highlight=False, markup=False)
    print_links(search_links(number["forms"]))
    return 0 if number["valid"] else 1


def cmd_links(args) -> int:
    values = {"target": " ".join(args.text), **{k: getattr(args, k) for k in dorks.FIELDS[1:]}}
    if args.template:
        try:
            query, links = dorks.search(args.template, values)
        except ValueError as exc:
            raise UsageError(str(exc)) from exc
        print_links({query: links})
        return 0
    print_links(search_links([values["target"]]))
    if args.templates or any(values[k] for k in dorks.FIELDS[1:]):
        for entry in dorks.templates():
            needed = [k for k in ("domain", "platform") if f"site:{{{k}}}" in entry["template"]]
            if all(values[k] for k in needed):
                query, links = dorks.search(entry["template"], values)
                print_links({f"{entry['name']}: {query}": links})
    return 0


def print_links(topics: dict[str, dict[str, str]]) -> None:
    for topic, links in topics.items():
        console.print(f"\n[bold]{t(topic)}[/]")
        for name, url in links.items():
            console.print(f"  {name}: {url}", highlight=False, markup=False, soft_wrap=True)


def cmd_profile(args) -> int:
    async def run():
        proxies = common.proxies_from(args)
        http = common.http_from(args, proxies)
        try:
            return await read_page(http, args.url, proxies=proxies)
        finally:
            await http.aclose()

    try:
        page = asyncio.run(run())
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    except FetchError as exc:
        console.print(f"[red]{t('The page could not be read')}:[/] {escape(failure(str(exc)))}", highlight=False)
        return 1
    console.print(f"[bold]{escape(page.site)}[/]: {escape(page.username)}", highlight=False)
    if page.title:
        console.print(f"  {escape(page.title)}", highlight=False)
    for key, value in page.facts.items():
        console.print(f"  [bold]{t(key)}[/]: {escape(value)}", highlight=False, soft_wrap=True)
    for title, lines in ((t("Accounts it links to"), [f"{a['site']}: {a['username']}  {a['url']}"
                                                      for a in page.accounts]), (t("Other links"), page.links)):
        if lines:
            console.print(f"\n[bold]{title}[/]")
            for line in lines:
                console.print("  " + escape(line), highlight=False, soft_wrap=True)
    return 0
