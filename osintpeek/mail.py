"""Checks whether an e-mail address could work, without contacting its owner.

Three things are checked: the spelling, whether the domain accepts mail, and
whether it is a throwaway service. Only the domain is looked up; the address
itself is never sent anywhere. Whether one particular mailbox exists cannot be
tested reliably from outside: large providers block or fake the answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

_ADDRESS = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9._%+\-]{0,62}[A-Za-z0-9_+\-])?@(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}"
    r"[A-Za-z0-9])?\.)+[A-Za-z]{2,24}")
_DISPOSABLE = {
    "10minutemail.com", "dispostable.com", "fakeinbox.com", "getnada.com", "guerrillamail.com",
    "mailinator.com", "maildrop.cc", "mohmal.com", "sharklasers.com", "temp-mail.org",
    "tempmail.com", "throwawaymail.com", "trashmail.com", "yopmail.com"}
_FILE_ENDINGS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".js", ".css")

OK, BAD, UNKNOWN = "domain accepts mail", "cannot receive mail", "could not be checked"


@dataclass
class MailCheck:
    address: str
    status: str
    detail: str = ""


def find_addresses(text: str) -> list[str]:
    found = (m.group() for m in _ADDRESS.finditer(text) if ".." not in m.group())
    return list(dict.fromkeys(a for a in found if not a.lower().endswith(_FILE_ENDINGS)))


async def check_address(client: httpx.AsyncClient, address: str) -> MailCheck:
    address = address.strip()
    if not _ADDRESS.fullmatch(address) or ".." in address:
        return MailCheck(address, BAD, "invalid spelling")
    domain = address.rpartition("@")[2].lower()
    if domain in _DISPOSABLE:
        return MailCheck(address, OK, "disposable address")

    async def lookup(kind: str, number: int) -> tuple[int, list[str]]:
        reply = await client.get("https://dns.google/resolve", params={"name": domain, "type": kind})
        reply.raise_for_status()
        data = reply.json()
        return data["Status"], [a["data"] for a in data.get("Answer", []) if a["type"] == number]

    try:
        code, servers = await lookup("MX", 15)
        if code == 3:
            return MailCheck(address, BAD, "domain does not exist")
        if code != 0:
            return MailCheck(address, UNKNOWN)
        if servers:
            if all(s.split()[-1] == "." for s in servers):  # RFC 7505 "null MX"
                return MailCheck(address, BAD, "domain refuses mail")
            return MailCheck(address, OK)
        # Without MX records mail goes to the domain's own address, if any.
        _, hosts = await lookup("A", 1)
        return MailCheck(address, UNKNOWN if hosts else BAD, "domain has no mail server")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return MailCheck(address, UNKNOWN)
