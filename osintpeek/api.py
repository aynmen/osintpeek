"""Use from other Python programs.

    from osintpeek.api import search
    for account in search(["octocat"], only=["GitHub", "GitLab"]):
        print(account.site, account.confidence, account.url)

Nothing is written to disk.
"""

from __future__ import annotations

import asyncio

from .engine import Scanner
from .links import LinkResolver
from .models import Result, Status
from .net import HttpFetcher
from .sites import DEPTHS, QUICK, load_sites, select_sites, with_widest


async def asearch(usernames: list[str], *, depth: str = "quick", only: list[str] = (),
                  exclude: list[str] = (), categories: list[str] = (), countries: list[str] = (),
                  id_type: str = "", keywords: list[str] = (), proxies: list[str] = (), concurrency: int = 50,
                  every_result: bool = False, on_result=lambda result: None) -> list[Result]:
    """Accounts that exist, best first; with `every_result` also the other answers.

    With an `id_type` such as "steam" the usernames are account numbers of that kind."""
    sites = load_sites()
    every = with_widest(sites) if depth == "widest" else sites
    chosen = select_sites(every, only, exclude, categories, depth=DEPTHS[depth], countries=countries,
                          id_type=id_type)
    results: list[Result] = []

    def keep(result: Result) -> None:
        results.append(result)
        on_result(result)

    http = HttpFetcher(proxies=list(proxies), concurrency=concurrency, per_host=1, interval=0.5)
    try:
        resolver = LinkResolver([s for s in sites if s.tier == QUICK and not s.nsfw])
        await Scanner(http, concurrency=concurrency, resolver=resolver, keywords=keywords).scan(
            [(s, u) for u in dict.fromkeys(usernames) for s in chosen], keep)
    finally:
        await http.aclose()
    wanted = results if every_result else [r for r in results if r.status is Status.FOUND]
    return sorted(wanted, key=lambda r: -r.score)


def search(usernames: list[str], **options) -> list[Result]:
    """The same for programs without asyncio."""
    return asyncio.run(asearch(usernames, **options))
