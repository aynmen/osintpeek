"""Saved state of a scan, in SQLite, so that it can stop and continue.

Nothing is written unless the user agreed to save: with no path the store only
lives in memory. Full responses are never stored, only the extracted findings.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path

from .files import make_private
from .models import Result, Status

# Blocked and failed checks are deliberately not "done": resuming retries them.
DONE = {Status.FOUND, Status.UNCERTAIN, Status.NOT_FOUND, Status.INVALID}
RETRY_BASE, RETRY_CAP = 300, 86_400  # seconds

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    target TEXT, type TEXT, source TEXT, status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, next_retry_at REAL,
    PRIMARY KEY (target, type, source));
CREATE TABLE IF NOT EXISTS results (
    target TEXT, type TEXT, source TEXT, confidence TEXT, score INTEGER,
    evidence_hash TEXT, raw_meta TEXT NOT NULL,
    PRIMARY KEY (target, type, source));
CREATE TABLE IF NOT EXISTS changes (
    at TEXT NOT NULL, target TEXT, change TEXT, old TEXT, new TEXT);
"""


def evidence_hash(meta: dict) -> str:
    """Changes only when the evidence does, so two scans can be compared."""
    core = {k: meta.get(k) for k in ("url", "status", "reasons", "facts", "links")}
    text = json.dumps(core, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


class Store:
    def __init__(self, path: Path | None):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            make_private(path.parent)
        self._db = sqlite3.connect(path or ":memory:")
        try:
            if path:
                make_private(path)
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)
        except BaseException:  # not a database, or a damaged one
            self._db.close()
            raise

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def put(self, target: str, kind: str, source: str, status: str, done: bool, meta: dict,
            confidence: str | None = None, score: int = 0) -> None:
        with self._db:  # one transaction, so a crash cannot separate the two rows
            row = self._db.execute("SELECT attempts FROM tasks WHERE target=? AND type=? AND source=?",
                                   (target, kind, source)).fetchone()
            attempts = (row[0] if row else 0) + 1
            retry = None if done else time.time() + min(RETRY_CAP, RETRY_BASE * 2 ** (attempts - 1))
            self._db.execute("INSERT OR REPLACE INTO tasks VALUES (?,?,?,?,?,?)",
                             (target, kind, source, status, attempts, retry))
            self._db.execute("INSERT OR REPLACE INTO results VALUES (?,?,?,?,?,?,?)",
                             (target, kind, source, confidence, score, evidence_hash(meta),
                              json.dumps(meta, ensure_ascii=False).encode("utf-8", "replace").decode()))

    def add(self, result: Result) -> None:
        self.put(result.username, "account", result.site, result.status.value, result.status in DONE,
                 result.to_dict(), result.confidence.value if result.confidence else None, result.score)

    def metas(self, kind: str) -> list[dict]:
        return [json.loads(r[0]) for r in
                self._db.execute("SELECT raw_meta FROM results WHERE type=?", (kind,))]

    def load(self) -> dict[tuple[str, str], Result]:
        found = map(Result.from_dict, self.metas("account"))
        return {(r.username, r.site): r for r in found}

    def waiting(self, kind: str) -> set[tuple[str, str]]:
        """Tasks whose retry time has not come yet."""
        return set(self._db.execute(
            "SELECT target, source FROM tasks WHERE type=? AND next_retry_at > ?", (kind, time.time())))

    def add_changes(self, at: str, changes: list[dict]) -> None:
        with self._db:
            self._db.executemany("INSERT INTO changes VALUES (?,?,?,?,?)",
                                 [(at, c["target"], c["change"], c["old"], c["new"]) for c in changes])

    def history(self) -> list[dict]:
        return [dict(zip(("at", "target", "change", "old", "new"), row, strict=True))
                for row in self._db.execute("SELECT * FROM changes ORDER BY rowid")]

    def import_jsonl(self, path: Path) -> None:
        """Scans saved by versions before 0.5."""
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                self.add(Result.from_dict(json.loads(line)))
            except (ValueError, TypeError, KeyError):
                continue  # a line cut short by a crash

    def close(self) -> None:
        self._db.close()
