"""What the graphical interface can do. Its pages call the methods of App."""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import httpx

from . import __version__, dorks, i18n, setup
from .browser import INSTALL, BrowserUnavailable
from .cli_lookup import check_addresses
from .cli_tools import cmd_export, cmd_purge, compare_folders, saved_meta
from .domains import NoSuchDomain, Subdomain, dns_records, mail_advice
from .engine import Scanner
from .evidence import captures
from .files import make_private, write_file
from .graph import Graph, domain_graph
from .i18n import LANGUAGES, reason, site_label, t
from .identity import group_accounts
from .links import LinkResolver
from .mail import find_addresses
from .models import NOT_SEEN, SEEN, Confidence, Result, Status
from .net import HttpFetcher, check_proxy, first, proxy_answers, redact
from .owner import find_owner, owner_sources
from .people import search_links
from .photos import _extension as picture_ending
from .photos import (
    file_stem,
    for_children,
    may_have_picture,
    picture_of,
    save_picture,
)
from .picture_search import (
    ENGINE,
    Refused,
    check_accounts,
    find_copies,
    hashes,
    is_copy,
    post_pictures,
    shows_posts,
    usable,
)
from .profile import read_page
from .providers import catalogue, disabled_sources, find_source
from .report import (
    EXTRA_FORMATS,
    FILES,
    FORMATS,
    label_of,
    words,
    write_domain_reports,
    write_reports,
)
from .sites import (
    DEPTHS,
    broken_file,
    last_check,
    list_age,
    load_sites,
    load_widest,
    select_sites,
    user_sites_dir,
    working_file,
)
from .store import Store
from .ui_command import BadRequest, build_command, domain_field, field, maintenance_title
from .ui_data import account_key, query, row_id, run_info, scan_data, title_of
from .ui_window import window_works
from .urls import host as host_of

PEOPLE = ("username", "number", "list", "name", "ideas", "chain", "person", "open")  # jobs that look for people

CHECK_EVERY = 20 * 3600

PICTURE_LEVELS = (Confidence.CONFIRMED, Confidence.PROBABLE)

PICTURE_TYPES = ("jpg", "png", "gif", "webp", "avif")

PICTURE_LIMIT, PICTURE_MEMORY = 300, 100_000_000

RETRY_PICTURE = 120  # seconds before asking again for a picture that a site refused

# A child may inherit "ignore Ctrl+C"; the Stop button depends on it.
_CHILD = ("import signal, sys; signal.signal(signal.SIGINT, signal.default_int_handler); "
          "from osintpeek.cli import main; sys.exit(main())")


# Windows cannot send Ctrl+C to a program without a console: there the end of stdin means "stop".
_WINDOWS = ("import os, signal, sys, threading; pipe = sys.stdin; sys.stdin = open(os.devnull); "
            "wait = lambda: (pipe.read(), signal.raise_signal(signal.SIGINT)); "
            "threading.Thread(target=wait, daemon=True).start()\n")


class Job:
    def __init__(self, number: str, feature: str, title: str, folder: Path, saved: bool):
        self.id, self.feature, self.title = number, feature, title
        self.folder, self.saved = folder, saved
        self.uses = folder  # a scan that must not be deleted while this runs
        self.status, self.log = "done", []
        self.started = time.time()
        self.seconds = 0.0
        self.process: subprocess.Popen | None = None
        self.progress: Path | None = None
        self.target = ""  # of the evidence

    def start(self, argv: list[str], cwd: Path, progress: Path) -> None:
        self.progress = progress
        env = {**os.environ, "OSINTPEEK_PROGRESS": str(progress), "COLUMNS": "180", "NO_COLOR": "1",
               "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "TERM": "dumb"}
        self.process = subprocess.Popen(
            [sys.executable, "-c", _WINDOWS + _CHILD if setup.WINDOWS else _CHILD,
             "--lang", i18n.language(), *argv],
            cwd=cwd, env=env, creationflags=setup.NO_CONSOLE,
            stdin=subprocess.PIPE if setup.WINDOWS else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", start_new_session=True)
        self.status = "running"
        threading.Thread(target=self._follow, daemon=True).start()

    def _follow(self) -> None:
        with self.process.stdout as output:
            for line in output:
                # The reports are in a temporary folder until the user presses Save.
                if line.strip() and (self.saved or not self.folder or str(self.folder) not in line):
                    self.log.append(line.rstrip()[:400])
        code = self.process.wait()
        self.seconds = time.time() - self.started
        if self.status == "running":
            self.status = {0: "done", 130: "stopped"}.get(code, "failed")

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            if setup.WINDOWS:
                with contextlib.suppress(OSError):
                    self.process.stdin.close()
            else:
                self.process.send_signal(signal.SIGINT)
            threading.Thread(target=self._insist, daemon=True).start()

    def _insist(self) -> None:
        try:
            self.process.wait(30)  # it still writes the reports
        except subprocess.TimeoutExpired:
            self.process.kill()

    def summary(self) -> dict:
        done = total = found = 0
        run = run_info(self.folder) if self.folder else {}
        if self.folder and "domain" not in run and self.feature in PEOPLE:
            total = len(run.get("usernames") or []) * len(run.get("sites") or [])
            rows = query(self.folder, "SELECT count(*), count(confidence) FROM results WHERE type='account'")
            done, found = rows[0] if rows else (0, 0)
        elif self.folder:
            rows = query(self.folder, "SELECT count(*) FROM results")
            found = rows[0][0] if rows else 0
        stage = ""
        if self.status == "running" and self.progress:
            with contextlib.suppress(OSError, ValueError):  # none yet, or being written
                stage, done, total = json.loads(self.progress.read_text("utf-8"))
        title = maintenance_title(self.feature) or \
            (f"{t('Evidence')}: {self.target}" if self.feature == "evidence" else self.title)
        changes = query(self.folder, "SELECT count(*) FROM changes") if self.folder else []
        report = bool(self.folder) and (self.folder / "report.html").exists()
        return {"id": self.id, "feature": self.feature, "title": title, "stage": stage, "status": self.status,
                "saved": self.saved, "done": min(done, total) if total else 0, "total": total, "found": found,
                "seconds": round(time.time() - self.started if self.status == "running" else self.seconds),
                "changes": changes[0][0] if changes else 0,
                "people": self.feature in PEOPLE and "domain" not in run,
                "waiting": self.status == "running" and self.feature in ("watch", "person") and report,
                "lines": len(self.log), "report": report, "folder": self.folder.name if self.saved else "",
                "scan": bool(self.folder) and (self.folder / "scan.db").exists()}


class App:
    def __init__(self, base: Path):
        self.base, self.results = base, base / "results"
        self.temporary = Path(tempfile.mkdtemp(prefix="osintpeek-"))
        self.token, self.session = secrets.token_urlsafe(24), secrets.token_hex(4)
        self.jobs: dict[str, Job] = {}
        self.proxies: list[str] = []  # kept in memory only: they may hold passwords
        self.speed = {"concurrency": 50, "rate": 2.0}
        self.last_request = time.monotonic()
        self._number = 0
        self._lock, self._sites_lock = threading.Lock(), threading.Lock()
        self._site_cache: tuple | None = None
        self.shown: dict[tuple[str, str], tuple[float, tuple[str, bytes] | None]] = {}  # pictures
        self.hunted: dict[str, dict[str, tuple[bytes, list[int]]]] = {}  # pictures to find copies of, by scan
        self._writing = threading.Lock()  # reports of one folder are written one at a time

    # Helpers

    def job(self, params: dict) -> Job:
        job = self.jobs.get(str(params.get("job")))
        if not job:
            raise BadRequest(t("this scan is no longer open"))
        return job

    def saved_folder(self, name: object) -> Path:
        """Only direct children of the results folder, whatever a request says."""
        name = str(name or "")
        folder = self.results / name
        if not name or name != Path(name).name or name.startswith(".") or not (folder / "run.json").is_file():
            raise BadRequest(t("no saved scan in {path}", path=name))
        return folder

    def _new_job(self, feature: str, title: str, folder: Path | None, saved: bool) -> Job:
        with self._lock:
            self._number += 1
            job = Job(str(self._number), feature, title, folder, saved)
            self.jobs[job.id] = job
        return job

    def _progress(self, job: Job) -> Path:
        return self.temporary / f"progress-{job.id}.json"

    def _network(self, argv: list[str]) -> list[str]:
        if argv[0] == "search" or argv[:2] == ["sites", "check"]:
            extra = [f"--rate={self.speed['rate']:g}"]
            if argv[0] == "search":
                extra.append(f"--concurrency={self.speed['concurrency']}")
        elif argv[0] == "domain":
            extra = [f"--rate={self.speed['rate']:g}"]
        elif argv[:2] == ["sites", "update"] or argv[0] == "evidence":
            extra = []
        else:
            return []
        if self.proxies:
            path = self.temporary / "proxies.txt"  # not on the command line, which others can read
            write_file(path, "\n".join(self.proxies))
            extra.append(f"--proxy-file={path}")
        return extra

    # Requests. Each returns something that can be sent as JSON.

    def _sites(self) -> list:
        """The thousands of sites, read again only when a list has changed."""
        files = sorted(user_sites_dir().glob("*")) + [broken_file(), working_file()]
        stamp = tuple((str(f), f.stat().st_mtime_ns) for f in files if f.exists())
        with self._sites_lock:
            if self._site_cache is None or self._site_cache[0] != stamp:
                every = load_sites()
                self._small = [s for s in load_widest(every) if not s.nsfw]
                self._site_cache = (stamp, [s for s in every if not s.disabled and not s.nsfw])
            return self._site_cache[1]

    def init(self, _: dict) -> dict:
        disabled = disabled_sources()
        return {"version": __version__, "language": i18n.language(), "languages": LANGUAGES,
                "depths": self._depths(), "theme": i18n.load_config().get("ui_theme"), "session": self.session,
                "strings": i18n.load_table(i18n.language()),
                "sources": [{"name": n, "kind": t(k), "on": n not in disabled} for n, k in catalogue().items()],
                "speed": self.speed, "proxies": len(self.proxies), "results": str(self.results),
                "formats": [*FORMATS, *EXTRA_FORMATS], "dorks": dorks.templates(), "list_age": list_age(),
                "site_care": i18n.load_config().get("site_care") is True, "last_check": last_check(),
                "categories": sorted({s.category.lower() for s in self._sites()}),
                "countries": sorted({c for s in self._sites() for c in s.countries}),
                "browser": bool(importlib.util.find_spec("playwright")),
                "pictures": bool(importlib.util.find_spec("PIL")), "saved": self.saved({})}

    def state(self, params: dict) -> dict:
        out = {"jobs": [j.summary() for j in list(self.jobs.values())]}
        job = self.jobs.get(str(params.get("log")))
        if job:
            try:
                start = max(0, int(params.get("from") or 0))
            except ValueError:
                start = 0
            out["log"] = job.log[start:]
        return out

    def run(self, params: dict) -> dict:
        feature, form = str(params.get("feature")), params.get("params") or {}
        keep = feature in ("watch", "person")  # a watch compares with its own earlier scans, so it is saved
        name = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        folder = (self.results if keep else self.temporary) / name
        people = self.saved_folder(form["people"]) if form.get("people") else None
        title, argv = build_command(feature, form, folder, people)
        maintenance = feature.startswith("sites_") or feature == "setup"
        job = self._new_job(feature, title, None if maintenance else folder, keep)
        job.start(argv + self._network(argv), self.base, self._progress(job))
        return job.summary()

    def resume(self, params: dict) -> dict:
        """Finish an interrupted scan, or look everything up again to find changes."""
        folder = self.saved_folder(params.get("folder"))
        if any(j.folder == folder and j.status == "running" for j in list(self.jobs.values())):
            raise BadRequest(t("this scan is already running"))
        run = run_info(folder)
        if "domain" in run:
            title, argv = run["domain"], ["domain", run["domain"], f"--resume={folder}"]
        else:
            title = title_of(run) or folder.name
            whole = saved_meta(folder).get("complete") is True
            argv = ["search", f"--resume={folder}", "--no-photos", "--recheck" if whole else "--retry-now"]
        job = self._new_job("subdomains" if "domain" in run else "username", title, folder, True)
        job.start(argv + self._network(argv), self.base, self._progress(job))
        return job.summary()

    def data(self, params: dict) -> dict:
        job = self.job(params)
        if not job.folder:
            raise BadRequest(t("this task has no results to show"))
        finished = job.status != "running" or job.feature == "person" and (job.folder / "report.json").exists()
        return scan_data(job.folder, finished, job.id)

    def stop(self, params: dict) -> dict:
        self.job(params).stop()
        return {}

    def save(self, params: dict) -> dict:
        job = self.job(params)
        if job.status == "running":
            raise BadRequest(t("wait until the scan has finished, or stop it"))
        if not job.saved and job.folder and job.folder.exists():
            self.results.mkdir(parents=True, exist_ok=True)
            target = self.results / job.folder.name
            shutil.move(job.folder, target)
            make_private(target)
            job.folder, job.saved = target, True
        return {"path": str(job.folder)}

    def close(self, params: dict) -> dict:
        """Forget a job. What was saved stays on the disk."""
        job = self.job(params)
        if job.status == "running":
            raise BadRequest(t("wait until the scan has finished, or stop it"))
        if not job.saved and job.folder:
            shutil.rmtree(job.folder, ignore_errors=True)
        del self.jobs[job.id]
        return {}

    def saved(self, _: dict) -> list[dict]:
        out = []
        for folder in sorted(self.results.glob("*"), key=lambda f: f.name, reverse=True):
            run = run_info(folder)
            if run and (folder / "scan.db").exists():
                title = title_of(run)
                when = datetime.fromtimestamp((folder / "scan.db").stat().st_mtime)
                out.append({"folder": folder.name, "title": title, "date": f"{when:%Y-%m-%d %H:%M:%S}",
                            "kind": "domain" if "domain" in run else "people"})
        return out

    def open(self, params: dict) -> dict:
        folder = self.saved_folder(params.get("folder"))
        for job in list(self.jobs.values()):
            if job.folder == folder:
                return job.summary()
        entry = next((s for s in self.saved({}) if s["folder"] == folder.name), None)
        if not entry:
            raise BadRequest(t("no saved scan in {path}", path=folder.name))
        return self._new_job("open", entry["title"], folder, True).summary()

    def delete(self, params: dict) -> dict:
        folder = self.saved_folder(params.get("folder"))
        if any(j.uses == folder and j.status == "running" for j in list(self.jobs.values())):
            raise BadRequest(t("wait until the scan has finished, or stop it"))
        cmd_purge(argparse.Namespace(folders=[folder], yes=True, older_than=None))
        self.jobs = {k: j for k, j in self.jobs.items() if j.folder != folder}
        return {"saved": self.saved({})}

    def email(self, params: dict) -> list[dict]:
        text = field(params, "addresses", t("Enter an e-mail address"))
        addresses = [a for a in re.split(r"[\s,،;]+", text) if a]
        checks = asyncio.run(check_addresses(addresses[:50], self.proxies))
        return [{"address": c.address, "status": t(c.status), "code": c.status, "detail": t(c.detail)}
                for c in checks]

    def owner(self, params: dict) -> dict:
        """What the owner of one address publishes under it. The page asks for a few sources at a
        time, so that each answer is shown as soon as it is there; without one all are asked."""
        address = field(params, "address", t("Enter an e-mail address"), 254)
        if find_addresses(address) != [address]:
            raise BadRequest(t("invalid spelling"))
        proxy = first(self.proxies)
        off, only = disabled_sources(), params.get("sources")
        if params.get("list") is True:
            return {"sources": owner_sources(off)}
        if only:
            unknown = set(map(str, only)) - set(owner_sources(off)) if isinstance(only, list) else {str(only)}
            if unknown:
                raise BadRequest(t("unknown source: {name}", name=min(unknown)[:80]))
            off = set(owner_sources()) - set(only)
        owner = asyncio.run(find_owner(address, off, proxy=proxy))
        graph = Graph()
        mail, picture = graph.node("email", address), ""
        for finding in owner.found.values():
            for name in finding.names:
                graph.edge(graph.node("person", name), mail, "owns", 60)
            for a in finding.accounts:
                account = graph.node("account", f"{a['site']}: {a['username']}", url=a["url"])
                graph.edge(mail, account, "used_on", 80)
            if finding.picture and not picture:
                shown = picture_of(Result(address, "", "", Status.FOUND,
                                          metadata={"avatar": finding.picture}), proxy)
                if shown:
                    picture = secrets.token_hex(8)
                    with self._lock:
                        self.shown["owner", picture] = time.monotonic(), shown
        return {"address": address, "id": mail, "empty": owner.empty,
                "graph": json.loads(graph.to_json()),
                "picture": picture, "failed": {k: t("busy now, try again later") if v == "HTTP 429" or
                                                "GitHub" in k and v == "HTTP 403" else t(v)
                                                for k, v in owner.failed.items()}, "found": [
                    {"source": k, "names": f.names, "accounts": f.accounts, "mentions": f.mentions,
                     "facts": {t(n): v for n, v in f.facts.items()}} for k, f in owner.found.items()]}

    def phone(self, params: dict) -> dict:
        from .phone import read_number

        number = read_number(field(params, "number", t("Enter a telephone number"), 60),
                             field(params, "country", limit=2))
        return {**number, "facts": {t(k): v for k, v in number["facts"].items()},
                "links": self._links(number["forms"])}

    def links(self, params: dict) -> dict:
        return {"links": self._links([field(params, "text", t("Enter a text"), 200)])}

    def dorks(self, params: dict) -> dict:
        """The links for one search template."""
        text = field(params, "template", t("Choose or write a template"), dorks.LENGTH)
        values = {k: field(params, k, limit=200) for k in dorks.FIELDS[1:]}
        query, links = dorks.search(text, {**values, "target": field(params, "text", t("Enter a text"), 200)})
        return {"query": query, "links": links}

    def dork_save(self, params: dict) -> dict:
        """Keeps a template of the user, or removes it if the template is empty."""
        name = field(params, "name", t("Give the template a name"), 80)
        dorks.keep(name, field(params, "template", limit=dorks.LENGTH))
        return {"dorks": dorks.templates()}

    @staticmethod
    def _links(texts: list[str]) -> list[dict]:
        return [{"topic": t(topic), "links": links} for topic, links in search_links(texts).items()]

    def diff(self, params: dict) -> dict:
        if not params.get("old") or not params.get("new"):
            raise BadRequest(t("Choose two saved scans"))
        old, new = (self.saved_folder(params.get(key)) for key in ("old", "new"))
        changes, unknown = compare_folders(old, new)
        return {"unknown": unknown, "changes": [{**c, "change": t(c["change"])} for c in changes]}

    def export(self, params: dict) -> dict:
        folder = self.saved_folder(params.get("folder"))
        target = self.results / f"{folder.name}-copy-{datetime.now():%H%M%S}"
        cmd_export(argparse.Namespace(folder=folder, output=target, redact=params.get("redact") is not False,
                                      format=self._formats(params)))
        return {"path": str(target)}

    def evidence(self, params: dict) -> dict:
        """The captures of a saved scan, each compared with its checksums."""
        found = captures(self.saved_folder(params.get("folder")))
        return {"captures": [{**c, "problems": [{**p, "problem": t(p["problem"])} for p in c["problems"]]}
                             for c in found]}

    def capture(self, params: dict) -> dict:
        folder = self.saved_folder(params.get("folder"))
        if any(j.uses == folder and j.status == "running" and not j.summary()["waiting"]
               for j in list(self.jobs.values())):
            raise BadRequest(t("this scan is already running"))
        job = self._new_job("evidence", "", None, False)
        job.uses, job.target = folder, title_of(run_info(folder))
        argv = ["evidence", str(folder), *([] if params.get("screenshots") is not False else ["--no-screenshots"])]
        job.start(argv + self._network(argv), self.base, self._progress(job))
        return job.summary()

    def document(self, params: dict) -> dict:
        from .documents import fetch_document, read_document

        if params.get("data"):
            try:
                data = base64.b64decode(str(params["data"]), validate=True)
            except ValueError as exc:
                raise BadRequest(t("the file is damaged")) from exc
        else:
            data = fetch_document(field(params, "url", t("Choose a file or enter a web address")),
                                  proxy=first(self.proxies))
        facts = read_document(data)
        people = [facts[k] for k in ("author", "last edited by", "manager") if facts.get(k)]
        return {"facts": {t(k): v for k, v in facts.items()}, "people": list(dict.fromkeys(people))}

    def models(self, params: dict) -> dict:
        from .summary import list_models

        return {"models": list_models(field(params, "server"))}

    def summary(self, params: dict) -> dict:
        from .summary import facts_text, summarise

        job = self.job(params)
        if not job.folder:
            raise BadRequest(t("this task has no results to show"))
        run = run_info(job.folder)
        results = [Result.from_dict(json.loads(r[0])) for r in query(
            job.folder, "SELECT raw_meta FROM results WHERE type='account' AND confidence IS NOT NULL")]
        if not results:
            raise BadRequest(t("this works only with searches for people"))
        names = [*filter(None, [run.get("full_name")]), *(run.get("usernames") or []), *(run.get("emails") or [])]
        return {"text": summarise(facts_text(results, group_accounts(results), names), field(params, "model"),
                                  field(params, "server"))}

    def breach(self, params: dict) -> dict:
        from .breach import check_breaches, saved_key

        if params.get("mine") is not True:
            raise BadRequest(t("Confirm first that the address is yours"))
        # The key is used for this request only and written nowhere.
        return {"found": check_breaches(field(params, "address", t("Enter an e-mail address"), 254),
                                        field(params, "key", limit=100) or saved_key(),
                                        proxy=first(self.proxies))}

    def explain(self, params: dict) -> dict:
        from .diagnose import explain

        site = next((s for s in self._sites() if s.name == params.get("site")), None)
        if not site:
            raise BadRequest(t("Nothing found"))
        name = field(params, "username", limit=100)
        if any(c.isspace() for c in name):
            raise BadRequest(t("Enter a username"))

        async def run() -> dict:
            http = HttpFetcher(proxies=self.proxies, retries=1, interval=0.5)
            try:
                return await explain(site, http, name)
            finally:
                await http.aclose()

        found = asyncio.run(run())
        return {"advice": t(found["advice"]), "good": found["verdict"] == "fine",
                "rule": {t(k): v for k, v in found["rule"].items()}, "tests": [
                    {"username": r.username, "status": words(label_of(r)), "code": label_of(r),
                     "why": ", ".join(map(reason, r.reasons))} for r in (found["known"], found["own"]) if r]}

    def assistant(self, _: dict) -> dict:
        from .assistant import configuration

        return {"config": json.dumps(configuration(self.results), indent=2, ensure_ascii=False)}

    def care(self, params: dict) -> dict:
        """Whether the site list is looked after while the program is open."""
        i18n.save_config(site_care=params.get("on") is True)
        return {}

    def care_for_sites(self) -> bool:
        """Start the daily test of a part of the site list, if it is wanted and due."""
        if i18n.load_config().get("site_care") is not True or not user_sites_dir().is_dir() \
                or time.time() - last_check() < CHECK_EVERY \
                or any(j.status == "running" and not j.summary()["waiting"] for j in list(self.jobs.values())):
            return False
        self.run({"feature": "sites_care"})
        return True

    def _formats(self, params: dict) -> list[str]:
        wanted = params.get("formats") or list(FORMATS)
        if not isinstance(wanted, list) or set(wanted) - {*FORMATS, *EXTRA_FORMATS}:
            raise BadRequest(t("choose from: {names}", names=", ".join((*FORMATS, *EXTRA_FORMATS))))
        if "pdf" in wanted and not importlib.util.find_spec("playwright"):
            raise BadRequest(t("Playwright is not installed. Run: {command}", command=INSTALL))
        return wanted

    def mark(self, params: dict) -> dict:
        """What a person saw on a page that did not answer the program."""
        job = self.job(params)
        if job.status == "running" or not job.folder:
            raise BadRequest(t("wait until the scan has finished, or stop it"))
        with self._writing:
            listed = {x["key"] for x in scan_data(job.folder, True, job.id).get("unanswered", [])}
            with Store(job.folder / "scan.db") as store:
                result = next((r for r in store.load().values() if account_key(r) == params.get("account")), None)
                if not result or account_key(result) not in listed:
                    raise BadRequest(t("this scan is no longer open"))
                there = params.get("exists") is True
                result.status = Status.FOUND if there else Status.NOT_FOUND
                result.confidence = Confidence.CONFIRMED if there else None
                result.score, result.reasons = 100 if there else 0, [SEEN if there else NOT_SEEN]
                store.add(result)
            there_are = [k for k in (*FORMATS, *EXTRA_FORMATS) if k != "pdf"
                         and (job.folder / ("graph.json" if k == "graph" else FILES[k])).exists()]
            if there_are:
                self._write(job, there_are)
        return {}

    def _write(self, job: Job, kinds: list[str]) -> None:
        run, meta = run_info(job.folder), saved_meta(job.folder)
        meta = {"tool": f"osintpeek {__version__}", "usernames": run.get("usernames") or [],
                "full_name": run.get("full_name"), "domain": run.get("domain"), **meta}
        rows = query(job.folder, "SELECT raw_meta FROM results")
        if "domain" in run:
            write_domain_reports([Subdomain(**json.loads(r[0])) for r in rows], meta, job.folder, kinds)
        else:
            results = [Result.from_dict(json.loads(r[0])) for r in rows]
            meta["identities"] = group_accounts(results)
            write_reports(results, meta, job.folder, kinds)

    def report(self, params: dict) -> dict:
        """Write one file of an open scan, in a format that it does not have yet."""
        job = self.job(params)
        if job.status == "running" or not job.folder:
            raise BadRequest(t("wait until the scan has finished, or stop it"))
        [kind] = self._formats({"formats": [params.get("format")]})
        with self._writing:
            self._write(job, [kind])
        return {"file": "graph.json" if kind == "graph" else FILES[kind]}

    def profile(self, params: dict) -> dict:
        """Read one page and draw what it states."""
        url = field(params, "url", t("Enter a web address"))

        async def run():
            http = HttpFetcher(proxies=self.proxies, retries=1)
            try:
                return await read_page(http, url, self._sites(), self.proxies)
            finally:
                await http.aclose()

        page = asyncio.run(run())
        graph = Graph()
        account = graph.node("account", f"{page.site}: {page.username}", url=page.url)
        graph.edge(graph.node("username", page.username), account, "used_on", 60)
        if page.facts.get("email"):
            graph.edge(account, graph.node("email", page.facts["email"]), "mentions", 90)
        for a in page.accounts:
            other = graph.node("account", f"{a['site']}: {a['username']}", url=a["url"])
            graph.edge(account, other, "links_to", 90)
        for link in page.links:
            graph.edge(account, graph.node("domain", host_of(link).removeprefix("www.")), "mentions", 70)
        return {"id": account, "site": page.site, "username": page.username, "title": page.title,
                "facts": {t(k): v for k, v in page.facts.items()}, "accounts": page.accounts,
                "links": page.links, "graph": json.loads(graph.to_json())}

    def dns(self, params: dict) -> dict:
        """The domain's own records, from a public DNS service."""
        domain = domain_field(params)

        async def run():
            async with httpx.AsyncClient(timeout=15, proxy=first(self.proxies)) as client:
                return await dns_records(client, domain)

        try:
            records = asyncio.run(run())
        except NoSuchDomain as exc:
            raise BadRequest(str(exc)) from exc
        if not records:
            raise BadRequest(t("could not be checked"))
        return {"domain": domain, "records": records, "advice": [t(a) for a in mail_advice(records)],
                "graph": json.loads(domain_graph(domain, [], records).to_json())}

    def _accounts(self, job: Job) -> list[Result]:
        """Accounts whose pictures are of interest, the most certain first."""
        results = [Result.from_dict(json.loads(r[0])) for r in query(
            job.folder, "SELECT raw_meta FROM results WHERE type='account' AND confidence IS NOT NULL")]
        return sorted((r for r in results if r.confidence in PICTURE_LEVELS and not for_children(r.site)),
                      key=lambda r: (-r.score, r.site.lower(), r.username))[:PICTURE_LIMIT]

    def photos(self, params: dict) -> dict:
        job = self.job(params)
        if not job.folder:
            raise BadRequest(t("this scan is no longer open"))
        accounts = [r for r in self._accounts(job) if may_have_picture(r)]
        with ThreadPoolExecutor(6) as pool:  # those on the screen are already in memory
            pictures = list(pool.map(lambda r: self.preview(job.id, account_key(r)), accounts))
        saved = [save_picture(r, *p, job.folder / "photos")
                 for r, p in zip(accounts, pictures, strict=True) if p]
        return {"found": len(accounts), "files": [p.name for p in saved]}

    def previews(self, params: dict) -> list[dict]:
        """The accounts of a scan, even while it runs. The page then asks for each picture."""
        job = self.job(params)
        return [{"key": account_key(r), "id": row_id(r),
                 "site": site_label(r.site.replace(" (name search)", "")), "username": r.username, "url": r.url,
                 "status": words(label_of(r)), "picture": may_have_picture(r), "search": usable(r)}
                for r in self._accounts(job)] if job.folder else []

    def preview(self, number: str, key: str) -> tuple[str, bytes] | None:
        """One picture: downloaded earlier, or fetched now into memory and not saved."""
        if number == "copies":
            data = next((x[key][0] for x in list(self.hunted.values()) if key in x), None)
            return (picture_ending(data), data) if data else None
        if number == "owner":
            with self._lock:
                return self.shown.get((number, key), (0, None))[1]
        job = self.jobs.get(number)
        account = next((r for r in self._accounts(job) if account_key(r) == key), None) \
            if job and job.folder else None
        if not account or not may_have_picture(account):
            return None
        for ending in PICTURE_TYPES:
            path = job.folder / "photos" / f"{file_stem(account)}.{ending}"
            if path.is_file():
                return ending, path.read_bytes()
        name = (number, key)
        with self._lock:
            when, picture = self.shown.get(name, (0, None))
        if picture or time.monotonic() - when < RETRY_PICTURE and when:
            return picture
        picture = picture_of(account, first(self.proxies))
        with self._lock:
            self.shown[name] = time.monotonic(), picture
            while sum(len(p[1]) for _, p in self.shown.values() if p) > PICTURE_MEMORY:
                self.shown.pop(next(iter(self.shown)))
        return picture

    # The search for copies of these pictures. The page asks for one account and one picture at a
    # time, so that every answer is shown at once and the search can be stopped in between.

    def account_pictures(self, params: dict) -> dict:
        job = self.job(params)
        accounts = [r for r in self._accounts(job) if usable(r)] if job.folder else []
        if params.get("list") is True or params.get("one") is True:
            if ENGINE in disabled_sources():
                raise BadRequest(t("This source is switched off: {name}", name=ENGINE))
            if not importlib.util.find_spec("playwright"):
                raise BadRequest(t("Playwright is not installed. Run: {command}", command=INSTALL))
        if params.get("list") is True:
            with self._lock:
                self.hunted.pop(job.id, None)  # a new search starts from the beginning
            return {"accounts": [
                {"key": account_key(r), "name": f"{site_label(r.site)}: {r.username}", "posts": shows_posts(r)}
                for r in accounts if may_have_picture(r) or shows_posts(r)]}
        account = next((r for r in accounts if account_key(r) == params.get("key")), None)
        if not account:
            raise BadRequest(t("Nothing found"))
        if params.get("posts") is True:
            try:
                found = asyncio.run(post_pictures(account, proxies=self.proxies))
            except BrowserUnavailable as exc:
                raise BadRequest(str(exc)) from exc
        else:
            shown = self.preview(job.id, account_key(account))
            found = [{"page": account.url, "data": shown[1]}] if shown else []
        if params.get("one") is True:  # kept apart, as the search for all may be running
            data = found[0]["data"] if found else b""
            if not (marks := hashes(data)):
                raise BadRequest(t("This picture is too plain, or the site draws it for everybody "
                                   "without a picture. A search would only find strangers."))
            name = secrets.token_hex(8)
            with self._lock:
                self.hunted[f"{job.id} one"] = {name: (data, marks)}
            return {"pictures": [{"key": name, "page": account.url}]}
        out = []
        with self._lock:
            known = self.hunted.setdefault(job.id, {})
            for x in found:
                marks = hashes(x["data"])
                # Plain pictures and those that a site draws are left out; the same one is searched for once.
                if marks and not any(is_copy(marks, m) for _, m in known.values()):
                    name = secrets.token_hex(8)
                    known[name] = x["data"], marks
                    out.append({"key": name, "page": x["page"]})
            while len(self.hunted) > 1 and PICTURE_MEMORY < sum(
                    len(data) for pictures in self.hunted.values() for data, _ in pictures.values()):
                self.hunted.pop(next(iter(self.hunted)))  # of the oldest scan
        return {"pictures": out}

    def picture_copies(self, params: dict) -> dict:
        job = self.job(params)
        pictures = {**self.hunted.get(job.id, {}), **self.hunted.get(f"{job.id} one", {})}
        data = pictures.get(str(params.get("key")), (b"",))[0]
        if not data:
            raise BadRequest(t("Nothing found"))
        known = {(r.site, r.username.lower()) for r in self._accounts(job)}
        sites = {s.name: s for s in self._sites()}

        async def run() -> dict:
            found = await find_copies(data, LinkResolver(list(sites.values())), proxies=self.proxies)
            for x in found["copies"]:
                if a := x["account"]:
                    a["known"] = (a["site"], a["username"].lower()) in known
            http = HttpFetcher(proxies=self.proxies, retries=0, interval=0.5)
            try:
                scanner = Scanner(http, concurrency=6)
                await check_accounts(found["copies"], lambda site, name: scanner.check(sites[site], name))
            finally:
                await http.aclose()
            return found

        try:
            return asyncio.run(run())
        except Refused as exc:
            return {"refused": str(exc)}
        except (BrowserUnavailable, ValueError) as exc:
            raise BadRequest(str(exc)) from exc

    def pictures(self, params: dict) -> list[str]:
        """Pictures and screenshots that a scan already holds."""
        folder = self.job(params).folder
        return [f"{kind}/{p.name}" for kind in ("photos", "screenshots")
                for p in sorted((folder / kind).glob("*.*"))] if folder else []

    def _depths(self) -> dict[str, int]:
        """How many sites a username is looked up on."""
        usual = select_sites(self._sites()) + self._small
        return {d: sum(s.tier <= tier for s in usual) for d, tier in DEPTHS.items()}

    def sites(self, params: dict) -> dict:
        text = str(params.get("q") or "").lower()
        every = self._sites() + self._small
        match = [s for s in every if text in s.name.lower() or text in s.url.lower()]
        return {"depths": self._depths(),
                "count": len(match), "sites": [
                    {"name": s.name, "url": s.url, "category": t(s.category.lower()),
                     "browser": s.requires_browser, "countries": s.countries}
                    for s in sorted(match, key=lambda s: (s.tier, s.name.lower()))[:200]]}

    def source(self, params: dict) -> dict:
        try:
            name = find_source(str(params.get("name")))
        except KeyError as exc:
            raise BadRequest(t("unknown source: {name}", name=exc.args[0])) from exc
        with self._lock:  # quick clicks on several sources arrive together
            disabled = disabled_sources() - {name} if params.get("on") is True else disabled_sources() | {name}
            i18n.save_config(disabled_sources=sorted(disabled))
        return {}

    def language(self, params: dict) -> dict:
        if params.get("code") not in LANGUAGES:
            raise BadRequest(t("unknown language"))
        i18n.save_config(ui_language=params["code"])
        i18n.set_language(params["code"])
        return self.init({})

    def theme(self, params: dict) -> dict:
        if params.get("name") not in ("device", "light", "dark"):
            raise BadRequest("?")
        i18n.save_config(ui_theme=params["name"])
        return {}

    def network(self, params: dict) -> dict:
        try:
            concurrency, rate = int(params.get("concurrency")), float(params.get("rate"))
        except (TypeError, ValueError) as exc:
            raise BadRequest(t("Enter numbers only")) from exc
        if not (1 <= concurrency <= 200 and 0 < rate <= 20):
            raise BadRequest(t("Requests at once: 1 to 200. Requests per second to one site: up to 20."))
        if params.get("proxies") is not None:
            proxies = [check_proxy(p) for p in str(params["proxies"]).split()]
            with ThreadPoolExecutor(20) as pool:
                for proxy, answers in zip(proxies, pool.map(proxy_answers, proxies), strict=True):
                    if not answers:
                        raise BadRequest(t("This proxy does not answer: {proxy}", proxy=redact(proxy)))
            self.proxies = proxies
        self.speed = {"concurrency": concurrency, "rate": rate}
        return {"proxies": len(self.proxies)}

    def program(self, _: dict) -> dict:
        """What works on this computer."""
        return {"parts": [{"id": "window", "name": t("Program window"), "works": window_works()},
                          {"id": "pictures", "name": t("Pictures"), "works": setup.pictures_work()},
                          {"id": "browser", "name": t("Browser for blocked sites and screenshots"),
                           "works": setup.browser_works()}],
                "removable": setup.installed_folder() is not None}

    def remove(self, _: dict) -> dict:
        if not setup.installed_folder():
            raise BadRequest("?")
        setup.remove()
        return self.quit({})

    def quit(self, _: dict) -> dict:
        threading.Thread(target=self._quit, daemon=True).start()
        return {}

    def _quit(self) -> None:
        time.sleep(0.3)  # lets the answer reach the page
        self.server.shutdown()

    GET = ("init", "state", "data", "saved", "sites", "pictures", "previews", "evidence", "assistant", "program")
    POST = ("run", "resume", "stop", "save", "close", "open", "delete", "email", "diff", "export", "photos",
            "account_pictures", "picture_copies",
            "report", "mark", "profile", "dns",
            "owner", "phone", "links", "dorks", "dork_save",
            "capture", "document", "models", "summary", "breach", "explain", "care",
            "source", "language", "theme", "network", "remove", "quit")

    def cleanup(self) -> None:
        running = [j for j in list(self.jobs.values()) if j.status == "running"]
        for job in running:
            job.stop()
        for job in running:
            try:
                job.process.wait(15 if job.saved else 3)  # a saved scan may finish its reports
            except subprocess.TimeoutExpired:
                job.process.kill()
                job.process.wait()
        shutil.rmtree(self.temporary, ignore_errors=True)
