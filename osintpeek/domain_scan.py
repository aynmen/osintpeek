"""The subdomains of a domain from beginning to end, without a terminal."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import httpx

from .domains import (
    SOURCES,
    NoSuchDomain,
    Prober,
    Subdomain,
    collect,
    dns_records,
    readme_mentions,
    relate,
    resolve_all,
)
from .i18n import t
from .net import first, random_headers
from .open_records import LEAKS
from .providers import NETWORK, REGISTRATION, ask, find_networks
from .scan import Progress

FINAL = {"live", "http error", "parked", "soft 404", "internal", "out of scope"}
# What only a direct request can tell; kept from an earlier scan when not probing.
PROBE_FIELDS = ("state", "url", "status_code", "title", "server", "length", "body_hash",
                 "technologies", "panel", "favicon_hash", "potential_takeover")


@dataclass
class DomainOptions:
    probe: bool = False
    concurrency: int = 10
    rate: float = 2.0  # requests per second to one host
    proxies: list[str] = field(default_factory=list)
    skip: set[str] = field(default_factory=set)  # outside sources


async def scan_domain(domain: str, scope: list[str], options: DomainOptions, state: dict, known: dict[str, dict],
                      usernames: list[str], progress: Progress, recheck: bool = False) -> None:
    """Fills `state` as the answers arrive, so that an interrupted scan keeps what it has.

    `known` are the subdomains of an earlier scan. With `recheck` they are probed again."""
    skip = options.skip

    advance = [lambda: None]

    def report(source: str, outcome: int | str) -> None:
        state["counts"][source] = outcome
        if source in SOURCES:
            advance[0]()
        if isinstance(outcome, int):
            progress.note(f"  {source}: {outcome}")
        else:
            progress.warn(f"  {source}: {t('source did not answer')} ({t(outcome)})")

    proxy = first(options.proxies)
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "osintpeek"}, proxy=proxy) as client:
        async def registration() -> None:
            if REGISTRATION.name not in skip:
                answer = await ask(client, domain, REGISTRATION.query, 20)
                if isinstance(answer, dict):
                    state["registration"] = answer
                else:
                    report(REGISTRATION.name, answer)

        async def leaks() -> None:
            if LEAKS.name not in skip:
                answer = await ask(client, domain, LEAKS.query, 20)
                if isinstance(answer, list):
                    state["leaks"] = answer
                else:
                    report(LEAKS.name, answer)

        async def records() -> dict:
            try:
                return await dns_records(client, domain)
            except NoSuchDomain as exc:
                progress.warn(str(exc))
                return {}

        # Somebody who names single hosts wants to know about those, not about all the others.
        named = [s[1:] for s in scope if s.startswith("=")] if options.probe else []
        if named and len(named) == len(scope):
            skip = {*skip, *SOURCES}
            known = {n: old for n, old in known.items() if n in named}
        with progress.stage(t("Asking public sources"), len([n for n in SOURCES if n not in skip])) as advance[0]:
            (found, _), _, state["records"], _ = await asyncio.gather(
                collect(client, domain, report, skip), registration(), records(), leaks())
            names = {s.name for s in found}  # names that only an earlier run knew are kept
            found += [Subdomain(name=n, sources=old["sources"]) for n, old in known.items() if n not in names]
            if skip >= set(SOURCES):
                found = [s for s in found if s.name in named] if named else found
                found += [Subdomain(name=n) for n in named if n not in {s.name for s in found}]
            state["subdomains"] = found
        with progress.stage(t("Looking up addresses"), len(found)) as resolved:
            await resolve_all(client, domain, found, resolved)
        with progress.busy(t("Looking up networks")):
            if NETWORK.name not in skip:
                networks = await find_networks(client, [a for s in found for a in s.addresses[:1]])
                for s in found:
                    s.network = networks.get(s.addresses[0], "") if s.addresses else ""
        failed = [n for n in SOURCES if isinstance(state["counts"].get(n), str)]
        if failed:
            asked = [n for n in SOURCES if n not in skip]
            progress.warn(t("Sources that answered: {n} of {total}. Try again later for more.",
                            n=len(asked) - len(failed), total=len(asked)))
        relate(domain, found, usernames)
        if usernames:
            state["mentions"] = await readme_mentions(client, domain)
    waiting = []
    for s in found:
        old = known.get(s.name)
        if old and old["state"] in FINAL and old["addresses"] and s.addresses \
                and not (options.probe and recheck):
            for key in PROBE_FIELDS:
                setattr(s, key, old[key])
        elif options.probe:
            waiting.append(s)
    if not waiting:
        return
    # Forgotten hosts often have an expired certificate, and nothing secret is sent.
    async with httpx.AsyncClient(timeout=10, headers=random_headers(), verify=False, proxy=proxy) as client:
        prober = Prober(client, scope, concurrency=options.concurrency, interval=1 / options.rate)
        with progress.stage(t("Checking"), len(waiting)) as advance:
            async def one(s: Subdomain) -> None:
                await prober.probe(s)
                advance()

            await asyncio.gather(*map(one, waiting))
