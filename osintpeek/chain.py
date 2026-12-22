"""The chained search: from an e-mail address to usernames, from their profiles to
further addresses and names, and so on for a few steps.

Every step can lead to somebody else, so only strong hints are followed: an account
that publishes the address, or a name that two profiles, or two accounts in both
directions, point to. Each step is recorded with its reason, for a person to check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .identity import group_accounts
from .links import LinkResolver
from .models import Confidence, Result
from .owner import Owner
from .sites import Site

MAX_NAMES, MAX_MAILS = 5, 5  # new ones per step
# Some networks use a domain as the handle. No other site has a user of that name.
_DOMAIN = re.compile(r"[\w\-.]+\.(com|org|net|io|dev|me|co|social|app|xyz|info|blog|page|[a-z]{2})", re.I)
_SOURCE = Site(name="e-mail address", url="https://e-mail.invalid/{username}")


@dataclass
class Chain:
    usernames: list[str]                 # typed or already followed
    emails: list[str]                    # typed or already asked about
    steps: list[dict] = field(default_factory=list)
    owners: list[dict] = field(default_factory=list)
    guessed: set[str] = field(default_factory=set)  # names that only the spelling of an address suggests

    def _knows(self, name: str) -> bool:
        return name.lower() in {u.lower() for u in self.usernames}

    def _step(self, start: str, to: str, why: str, source: str = "") -> None:
        self.steps.append({"from": start, "to": to, "why": why, "source": source})

    def learn_owner(self, owner: Owner, resolver: LinkResolver) -> tuple[list[str], list[tuple[Site, str, str]]]:
        """New usernames, and accounts to check as (site, username, found through)."""
        names, accounts = [], []
        for source, finding in owner.found.items():
            self.owners.append({"address": owner.address, "source": source, "names": finding.names,
                                "accounts": finding.accounts, "facts": finding.facts})
            for a in finding.accounts:
                for hit in resolver.resolve([a["url"]], _SOURCE):
                    accounts.append((resolver.sites[hit["site"]], hit["username"], f"{source}: {owner.address}"))
                    name = hit["username"]
                    if not self._knows(name) and not _DOMAIN.fullmatch(name) and len(names) < MAX_NAMES:
                        self.usernames.append(name)
                        names.append(name)
                        self._step(owner.address, name, "published with the address", source)
        if not accounts and owner.guesses and not self._knows(owner.guesses[0]):
            name = owner.guesses[0]
            self.usernames.append(name)
            self.guessed.add(name.lower())
            names.append(name)
            self._step(owner.address, name, "guess from the spelling of the address")
        return names, accounts

    def _trusted(self, results: list[Result]) -> list[Result]:
        """Confirmed accounts of the names followed so far. When evidence links some of them,
        the others may be namesakes and lead nowhere."""
        own = [r for r in results if r.confidence is Confidence.CONFIRMED and self._knows(r.username)
               and r.username.lower() not in self.guessed and "name_search" not in r.reasons]
        groups = group_accounts(own)
        if not groups:
            return own
        linked = {(a["site"], a["username"]) for a in groups[0]["accounts"]}
        return [r for r in own if (r.site, r.username) in linked]

    def next_emails(self, results: list[Result]) -> list[str]:
        out: list[str] = []
        for r in self._trusted(results):
            address = r.facts.get("email", "").lower()
            if address and address not in {e.lower() for e in self.emails} and len(out) < MAX_MAILS:
                self.emails.append(address)
                out.append(address)
                self._step(r.username, address, "published on the profile", r.site)
        return out

    def next_names(self, results: list[Result]) -> list[str]:
        """Names that two trusted profiles link to, or whose account links back."""
        trusted = self._trusted(results)
        pointing: dict[str, set[str]] = {}
        spelling: dict[str, str] = {}
        for r in trusted:
            for link in r.links:
                if not self._knows(link["username"]) and not _DOMAIN.fullmatch(link["username"]):
                    pointing.setdefault(link["username"].lower(), set()).add(r.site)
                    spelling.setdefault(link["username"].lower(), link["username"])
        known = {(r.site, r.username.lower()) for r in trusted}
        back = {r.username.lower() for r in results if r.confidence is Confidence.CONFIRMED
                and any((x["site"], x["username"].lower()) in known for x in r.links)}
        out = []
        for key, sites in sorted(pointing.items(), key=lambda item: -len(item[1])):
            if (len(sites) > 1 or key in back) and len(out) < MAX_NAMES:
                self.usernames.append(spelling[key])
                out.append(spelling[key])
                self._step(trusted[0].username, spelling[key], "two profiles link to it" if len(sites) > 1
                           else "the profiles link to each other", ", ".join(sorted(sites)[:4]))
        return out
