"""The options of every command."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from . import __version__
from .cli_domain import cmd_domain
from .cli_lookup import cmd_email, cmd_links, cmd_phone, cmd_profile
from .cli_more import add_commands, cmd_explain
from .cli_search import cmd_search
from .cli_sites import cmd_check, cmd_list, cmd_update
from .cli_tools import cmd_diff, cmd_export, cmd_lang, cmd_purge, cmd_sources, cmd_validate
from .doctor import cmd_doctor
from .i18n import LANGUAGES, t
from .names import normalise
from .report import EXTRA_FORMATS, FORMATS
from .setup import PARTS, cmd_setup
from .sites import (
    DEPTHS,
    ID_TYPES,
)
from .ui import cmd_ui


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(t("must be at least 1"))
    return value


def _year(text: str) -> str:
    text = normalise(text)
    if not re.fullmatch(r"(19|20)\d\d", text):
        raise argparse.ArgumentTypeError(t("Write the year with four digits"))
    return text


def _rate(text: str) -> float:
    value = float(text)
    if not 0 < value <= 20:
        raise argparse.ArgumentTypeError(t("must be between 0 and 20"))
    return value


def _hours(text: str) -> float:
    value = float(text)
    if not 1 <= value < 100_000:  # nor "nan" or "inf"
        raise argparse.ArgumentTypeError(t("must be at least 1"))
    return value


# argparse names the function when a text is no number
_positive.__name__ = _rate.__name__ = _hours.__name__ = "number"


def _names(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _username(text: str) -> str:
    text = text.strip().removeprefix("@")
    if not text or len(text) > 100 or any(c.isspace() or not c.isprintable() for c in text):
        raise argparse.ArgumentTypeError(t("not a username: {name} (for a full name use --name)", name=text[:100]))
    return text


def _formats(text: str) -> list[str]:
    chosen = _names(text.lower())
    known = (*FORMATS, *EXTRA_FORMATS)
    if chosen == ["all"]:
        return list(known)
    if not chosen or set(chosen) - set(known):
        raise argparse.ArgumentTypeError(t("choose from: {names}", names=", ".join(("all", *known))))
    return chosen


def _part(value: str) -> str:
    if value not in PARTS:
        raise argparse.ArgumentTypeError(", ".join(PARTS))
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="osintpeek", description="Find accounts by username, with layered verification.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--doctor", action="store_true", help="the same as the command doctor")
    parser.add_argument("--lang", choices=LANGUAGES, help="interface language for this run")
    commands = parser.add_subparsers(dest="command", required=True)

    db = argparse.ArgumentParser(add_help=False)
    g = db.add_argument_group("site selection")
    g.add_argument("--sites", metavar="FILE", action="append", default=[], type=Path,
                   help="extra JSON/YAML site database (repeatable)")
    g.add_argument("--no-builtin", action="store_true", help="use only the --sites files")
    g.add_argument("--only", metavar="A,B", type=_names, default=[], help="check only these sites")
    g.add_argument("--exclude", metavar="A,B", type=_names, default=[], help="skip these sites")
    g.add_argument("--category", metavar="A,B", type=_names, default=[], help="only these kinds of sites")
    g.add_argument("--country", metavar="A,B", type=_names, default=[],
                   help="only sites of these countries, as two-letter codes such as fr,de; "
                   "!ru leaves a country out")
    g.add_argument("--depth", choices=DEPTHS, help="quick: well-known sites; normal: thousands "
                   "(default); full: also every small forum; widest: also the smallest servers and wikis, the "
                   "slowest. Default for names: quick")
    g.add_argument("--nsfw", action="store_true", help="include adult sites")

    proxy = argparse.ArgumentParser(add_help=False)
    g = proxy.add_argument_group("proxy")
    g.add_argument("--proxy", metavar="URL", action="append", default=[],
                   help="http://, https:// or socks5:// proxy (repeatable)")
    g.add_argument("--proxy-file", metavar="FILE", type=Path, help="one proxy per line; rotated")

    log = argparse.ArgumentParser(add_help=False)
    g = log.add_argument_group("diagnosis")
    g.add_argument("--debug", action="store_true", help="log every request and retry")
    g.add_argument("--log-file", metavar="FILE", type=Path, help="write that log to a file, with times")

    net = argparse.ArgumentParser(add_help=False, parents=[proxy, log])
    g = net.add_argument_group("network")
    g.add_argument("-c", "--concurrency", type=_positive, default=50, help="default: 50")
    g.add_argument("--per-host", type=_positive, default=1, help="parallel requests per site (1)")
    g.add_argument("--rate", type=_rate, default=2.0, help="requests per second to one site (2)")
    g.add_argument("--timeout", type=_positive, default=15, help="seconds per request (15)")
    g.add_argument("--retries", type=int, choices=range(0, 11), metavar="0-10", default=2,
                   help="further attempts after a failed request (2)")
    g.add_argument("--tor", action="store_true",
                   help="also ask .onion sites, through the Tor service or the Tor Browser here")
    g.add_argument("--tor-proxy", metavar="URL", help="the same, with Tor at another address")
    g.add_argument("--i2p", action="store_true", help="also ask .i2p sites, through the I2P router here")
    g.add_argument("--i2p-proxy", metavar="URL", help="the same, with I2P at another address")
    g.add_argument("--http2", action="store_true", help="use HTTP/2 where available")

    src = argparse.ArgumentParser(add_help=False)
    src.add_argument("--no-source", metavar="A,B", type=_names, default=[],
                     help="do not ask these outside sources (see `osintpeek sources`)")

    s = commands.add_parser("search", parents=[db, net, src], help="search for usernames or a full name")
    s.add_argument("usernames", nargs="*", help="usernames to look for")
    s.add_argument("-f", "--file", type=Path, help="text file with a list of usernames; - reads standard input")
    s.add_argument("--id-type", choices=ID_TYPES,
                   help="search for account numbers of this kind instead of usernames")
    s.add_argument("--permute", action="store_true",
                   help="treat the usernames as words and search their combinations (jane doe: janedoe, doe_jane)")
    s.add_argument("--keywords", metavar="A,B", type=_names, default=[],
                   help="mark the profiles whose page contains these words")
    s.add_argument("-n", "--name", help="full name; likely usernames are generated from it")
    s.add_argument("--max-variants", type=_positive, default=5, help="usernames per name (5)")
    s.add_argument("--name-only", action="store_true",
                   help="search by name without also guessing usernames")
    s.add_argument("--variants", action="store_true",
                   help="also try the usernames with other separators (john_doe, john.doe, johndoe)")
    s.add_argument("--smart", action="store_true",
                   help="also try likely variations of the username or name: separators, digits and years, "
                   "other spellings, Arabic and Latin script (at most 12 for each)")
    s.add_argument("--year", metavar="YYYY", type=_year,
                   help="a year that may stand in the username, for --smart")
    s.add_argument("--compare-photos", action="store_true",
                   help="compare profile pictures to link accounts (in memory; not face recognition)")
    s.add_argument("--strict", action="store_true",
                   help="show and save only confirmed results")
    s.add_argument("--no-branch", action="store_true",
                   help="do not check the accounts that found profiles link to")
    s.add_argument("--deep", action="store_true",
                   help="also search other usernames that two or more found profiles link to")
    s.add_argument("--chain", type=int, choices=(1, 2, 3), default=0,
                   help="follow e-mail addresses and usernames that the profiles state, this many steps. "
                   "An e-mail address can then be the start")
    s.add_argument("--watch", metavar="HOURS", type=_hours,
                   help="repeat the search every so many hours and show what changed (needs -o DIR or --save)")
    s.add_argument("--dry-run", action="store_true", help="print usernames and site count, then exit")
    s.add_argument("--no-control", action="store_true",
                   help="skip the comparison with a random username (faster, less accurate)")
    s.add_argument("--browser", action="store_true",
                   help="recheck blocked sites with headless Chromium (needs Playwright)")
    s.add_argument("--by-hand", action="store_true",
                   help="open the well-known sites that ask for a check in a window, so that you can complete it")
    s.add_argument("--archive", action="store_true",
                   help="look up when the Internet Archive first saved the confirmed profiles")
    s.add_argument("--screenshots", action="store_true",
                   help="save a picture of every confirmed profile page (needs Playwright)")
    s.add_argument("--open", action="store_true", help="open the confirmed profiles in the web browser")
    s.add_argument("-o", "--output", type=Path, help="save to this folder without asking")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--save", action="store_true", help="save to results/<time> without asking")
    g.add_argument("--no-save", action="store_true", help="never save and do not ask")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--photos", action="store_true",
                   help="download the profile pictures of confirmed accounts without asking")
    g.add_argument("--no-photos", action="store_true", help="never download pictures and do not ask")
    s.add_argument("--format", type=_formats, default=list(FORMATS), help="default: json,csv,html,graph")
    s.add_argument("--resume", metavar="DIR", type=Path, help="continue the scan saved in DIR")
    s.add_argument("--recheck", action="store_true",
                   help="with --resume: look everything up again and show what changed")
    s.add_argument("--retry-now", action="store_true",
                   help="when resuming, retry blocked sites without waiting for their retry time")
    s.set_defaults(run=cmd_search)

    sites = commands.add_parser("sites", help="manage the site database")
    actions = sites.add_subparsers(dest="action", required=True)
    a = actions.add_parser("list", parents=[db], help="list the selected sites")
    a.set_defaults(run=cmd_list)
    a = actions.add_parser("update", parents=[proxy], help="download the community site databases")
    a.set_defaults(run=cmd_update)
    a = actions.add_parser("check", parents=[db, net], help="test site rules on known accounts")
    a.add_argument("--export", metavar="FILE", type=Path,
                   help="save the sites that passed as a new database")
    a.add_argument("--prune", action="store_true",
                   help="stop using sites whose rules are wrong or whose server is gone")
    a.add_argument("--rotate", metavar="N", type=_positive,
                   help="test only the N sites whose last test is the longest ago")
    a.set_defaults(run=cmd_check)
    a = actions.add_parser("explain", parents=[net], help="show why a site gives the answer it gives")
    a.add_argument("site", help="name of the site")
    a.add_argument("--username", type=_username, help="also look up this username there")
    a.set_defaults(run=cmd_explain)
    a = actions.add_parser("validate", help="check site files for mistakes")
    a.add_argument("files", nargs="*", type=Path, help="site files; default: the built-in list")
    a.set_defaults(run=cmd_validate)

    d = commands.add_parser("domain", parents=[src, proxy, log],
                            help="find a domain's subdomains from public records")
    d.add_argument("domain", help="such as example.com")
    d.add_argument("--scope", metavar="A,B", type=_names, default=[],
                   help="only contact these hosts and their subdomains, or with = in front only the host itself "
                        "(default: the domain)")
    d.add_argument("--probe", action="store_true",
                   help="also send read-only requests to the hosts found (needs permission)")
    d.add_argument("--authorized", action="store_true",
                   help="confirm that you own the target or have permission to test it")
    d.add_argument("--screenshots", action="store_true",
                   help="with --probe: save a picture of every page (needs Playwright)")
    d.add_argument("--watch", metavar="HOURS", type=_hours,
                   help="repeat the scan every so many hours and show what changed")
    d.add_argument("--username", metavar="A,B", type=_names, default=[],
                   help="look for these usernames in the subdomains")
    d.add_argument("--people", metavar="DIR", type=Path,
                   help="link the domain to the accounts of a saved search")
    d.add_argument("--dry-run", action="store_true", help="show what would be done, then exit")
    d.add_argument("-c", "--concurrency", type=_positive, default=10, help="default: 10")
    d.add_argument("--rate", type=_rate, default=2.0, help="requests per second to one site (2)")
    d.add_argument("-o", "--output", type=Path, help="save to this folder without asking")
    g = d.add_mutually_exclusive_group()
    g.add_argument("--save", action="store_true", help="save to results/<time> without asking")
    g.add_argument("--no-save", action="store_true", help="never save and do not ask")
    d.add_argument("--format", type=_formats, default=list(FORMATS), help="default: json,csv,html,graph")
    d.add_argument("--resume", metavar="DIR", type=Path, help="continue the scan saved in DIR")
    d.set_defaults(run=cmd_domain)

    d = commands.add_parser("diff", help="show what changed between two saved scans")
    d.add_argument("old", type=Path, help="folder of the earlier scan")
    d.add_argument("new", type=Path, help="folder of the later scan")
    d.set_defaults(run=cmd_diff)

    d = commands.add_parser("export", help="write the reports of a saved scan again, for sharing")
    d.add_argument("folder", type=Path, help="folder of a saved scan")
    d.add_argument("-o", "--output", type=Path, required=True, help="folder for the copy")
    d.add_argument("--redact", action="store_true",
                   help="remove e-mail addresses, phone numbers, places, work details and pictures")
    d.add_argument("--format", type=_formats, default=list(FORMATS), help="default: json,csv,html,graph")
    d.set_defaults(run=cmd_export)

    d = commands.add_parser("sources", help="list the outside sources and switch them on or off")
    d.add_argument("--disable", metavar="A,B", type=_names, default=[], help="stop using these sources")
    d.add_argument("--enable", metavar="A,B", type=_names, default=[], help="use these sources again")
    d.set_defaults(run=cmd_sources)

    d = commands.add_parser("purge", help="delete saved results")
    d.add_argument("folders", nargs="*", type=Path, help="folders of saved scans")
    d.add_argument("--older-than", metavar="DAYS", type=_positive, help="only results older than this")
    d.add_argument("--yes", action="store_true", help="delete without asking")
    d.set_defaults(run=cmd_purge)

    d = commands.add_parser("setup", help="install the optional helpers of OsintPeek")
    d.add_argument("parts", nargs="*", metavar="PART", type=_part, help="pictures, browser; default: both")
    d.set_defaults(run=cmd_setup)

    m = commands.add_parser("ui", help="open the graph interface in its own window")
    m.add_argument("--port", type=int, choices=range(0, 65536), metavar="0-65535", default=0,
                   help="default: any free port")
    m.add_argument("--browser", action="store_true", help="use the web browser instead of a window")
    m.add_argument("--no-open", action="store_true", help="only print the link")
    m.add_argument("--check", action="store_true", help="only test whether the window and its helpers work here")
    m.add_argument("--install-shortcut", action="store_true", help="add OsintPeek to the applications menu")
    m.set_defaults(run=cmd_ui)

    m = commands.add_parser("email", parents=[proxy], help="check whether an e-mail address can receive mail")
    m.add_argument("addresses", nargs="+", help="e-mail addresses")
    m.add_argument("--owner", action="store_true", help="also search public sources for the whole address")
    m.set_defaults(run=cmd_email)
    m = commands.add_parser("phone", help="read country, type and first carrier from a telephone number (offline)")
    m.add_argument("number", help="telephone number with its country code")
    m.add_argument("--country", default="", metavar="CODE", help="for numbers without a country code, such as SA")
    m.set_defaults(run=cmd_phone)
    m = commands.add_parser("links", help="ready web searches for a username, name, e-mail or number")
    m.add_argument("text", nargs="+", help="a username, name, e-mail address or number")
    m.add_argument("--template", metavar="TEXT", help="your own search, such as '\"{target}\" site:{domain}'")
    m.add_argument("--templates", action="store_true", help="also show the ready search templates")
    for name, text in (("city", "a city, for the templates"), ("domain", "a domain, for the templates"),
                       ("platform", "a platform such as instagram.com, for the templates"),
                       ("filetype", "a kind of file such as pdf, for the templates")):
        m.add_argument(f"--{name}", default="", help=text)
    m.set_defaults(run=cmd_links)
    m = commands.add_parser("profile", parents=[net], help="read one profile page: who it says it is and "
                            "which accounts it links to")
    m.add_argument("url", help="address of the profile page")
    m.set_defaults(run=cmd_profile)
    add_commands(commands, proxy)
    m = commands.add_parser("doctor", parents=[proxy],
                            help="check whether everything that OsintPeek needs works here")
    m.add_argument("--offline", action="store_true", help="without the test of the connection")
    m.add_argument("--json", action="store_true", help="print the result as JSON")
    m.set_defaults(run=cmd_doctor)
    m = commands.add_parser("lang", help="choose the interface language")
    m.add_argument("code", nargs="?", choices=LANGUAGES,
                   help="language code; without it, the current one is shown")
    m.set_defaults(run=cmd_lang)
    _translate(parser)
    return parser


def _translate(parser: argparse.ArgumentParser) -> None:
    parser.description = parser.description and t(parser.description)
    for group in parser._action_groups:
        group.title = group.title and t(group.title)
    for action in parser._actions:
        if action.help and action.help is not argparse.SUPPRESS:
            action.help = t(action.help)
        if isinstance(action, argparse._SubParsersAction):
            for entry in action._choices_actions:
                entry.help = t(entry.help)
            for child in action.choices.values():
                _translate(child)
