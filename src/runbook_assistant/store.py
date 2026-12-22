"""The persistent index: one SQLite file holding sections, an FTS5 index and vectors.

Why SQLite: it ships with Python, needs no server, and FTS5 gives BM25 ranking. The
vectors are float32 blobs read into one NumPy matrix at start-up; at a few thousand
sections a brute-force dot product is faster than any approximate index would be.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .corpus import Section
from .text import content_words

SCHEMA = """
CREATE TABLE IF NOT EXISTS sections (
    rid INTEGER PRIMARY KEY,
    id TEXT UNIQUE NOT NULL,
    doc_id TEXT NOT NULL,
    source TEXT NOT NULL,
    path TEXT NOT NULL,
    title TEXT NOT NULL,
    heading TEXT NOT NULL,
    text TEXT NOT NULL,
    url TEXT NOT NULL,
    licence TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5(
    heading, text, tokenize = 'porter unicode61'
);
CREATE TABLE IF NOT EXISTS embeddings (
    rid INTEGER PRIMARY KEY REFERENCES sections(rid) ON DELETE CASCADE,
    model TEXT NOT NULL,
    vec BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

_COLUMNS = "id, doc_id, source, path, title, heading, text, url, licence"


@dataclass(frozen=True)
class IngestStats:
    added: int
    updated: int
    deleted: int
    unchanged: int
    embedded: int


def fts_query(text: str, max_terms: int = 48) -> str:
    """An FTS5 MATCH expression: the distinct content words, quoted, joined with OR.

    Quoting every term means user input can never be parsed as FTS5 syntax.
    """
    terms = list(dict.fromkeys(content_words(text)))[:max_terms]
    return " OR ".join(f'"{t}"' for t in terms)


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        # One connection shared by the worker threads of the service, guarded by a lock.
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(SCHEMA)
        self._lock = threading.Lock()

    def close(self) -> None:
        self._db.close()

    # ---- writing -------------------------------------------------------------

    def sync(self, sections: list[Section]) -> tuple[IngestStats, list[int]]:
        """Make the table equal to `sections`. Returns stats and the rids that need a vector."""
        new = {s.id: s for s in sections}
        if len(new) != len(sections):
            raise ValueError("duplicate section ids in the corpus")
        with self._lock, self._db:
            old = {row[0]: (row[1], row[2]) for row in self._db.execute("SELECT id, rid, hash FROM sections")}
            added = updated = unchanged = 0
            stale: list[int] = []
            for gone in old.keys() - new.keys():
                rid = old[gone][0]
                self._db.execute("DELETE FROM sections_fts WHERE rowid = ?", (rid,))
                self._db.execute("DELETE FROM sections WHERE rid = ?", (rid,))
            for sid, sec in new.items():
                row = (
                    sec.id,
                    sec.doc_id,
                    sec.source,
                    sec.path,
                    sec.title,
                    sec.heading,
                    sec.text,
                    sec.url,
                    sec.licence,
                    sec.content_hash,
                )
                if sid not in old:
                    cur = self._db.execute(
                        f"INSERT INTO sections ({_COLUMNS}, hash) VALUES (?,?,?,?,?,?,?,?,?,?)", row
                    )
                    rid = cur.lastrowid
                    added += 1
                elif old[sid][1] != sec.content_hash:
                    rid = old[sid][0]
                    self._db.execute(
                        "UPDATE sections SET id=?, doc_id=?, source=?, path=?, title=?, heading=?, text=?, "
                        "url=?, licence=?, hash=? WHERE rid=?",
                        (*row, rid),
                    )
                    self._db.execute("DELETE FROM sections_fts WHERE rowid = ?", (rid,))
                    self._db.execute("DELETE FROM embeddings WHERE rid = ?", (rid,))
                    updated += 1
                else:
                    unchanged += 1
                    continue
                self._db.execute(
                    "INSERT INTO sections_fts (rowid, heading, text) VALUES (?,?,?)",
                    (rid, sec.heading, sec.text),
                )
                stale.append(rid)
            deleted = len(old.keys() - new.keys())
            self._bump_version()
        return IngestStats(added, updated, deleted, unchanged, 0), stale

    def missing_vectors(self, model: str) -> list[int]:
        with self._lock:
            rows = self._db.execute(
                "SELECT s.rid FROM sections s LEFT JOIN embeddings e ON e.rid = s.rid AND e.model = ? "
                "WHERE e.rid IS NULL ORDER BY s.rid",
                (model,),
            ).fetchall()
        return [r[0] for r in rows]

    def put_vectors(self, model: str, rids: list[int], vectors: np.ndarray) -> None:
        with self._lock, self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO embeddings (rid, model, vec) VALUES (?,?,?)",
                [
                    (rid, model, np.asarray(v, dtype=np.float32).tobytes())
                    for rid, v in zip(rids, vectors, strict=True)
                ],
            )
            self._bump_version()

    def _bump_version(self) -> None:
        self._db.execute(
            "INSERT INTO meta (key, value) VALUES ('version', '1') "
            "ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1"
        )

    # ---- reading -------------------------------------------------------------

    def version(self) -> str:
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()
        return row[0] if row else "0"

    def count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM sections").fetchone()[0]

    def texts(self, rids: list[int]) -> list[str]:
        return [s.index_text for s in self.get_many(rids)]

    def get_many(self, rids: list[int]) -> list[Section]:
        if not rids:
            return []
        marks = ",".join("?" * len(rids))
        with self._lock:
            rows = self._db.execute(
                f"SELECT rid, {_COLUMNS} FROM sections WHERE rid IN ({marks})", rids
            ).fetchall()
        by_rid = {row[0]: Section(*row[1:]) for row in rows}
        return [by_rid[r] for r in rids]

    def all_sections(self) -> list[Section]:
        with self._lock:
            rows = self._db.execute(f"SELECT {_COLUMNS} FROM sections ORDER BY rid").fetchall()
        return [Section(*row) for row in rows]

    def vectors(self, model: str) -> tuple[np.ndarray, np.ndarray]:
        """(rids, matrix) for one embedding model; the matrix rows are unit length."""
        with self._lock:
            rows = self._db.execute(
                "SELECT rid, vec FROM embeddings WHERE model = ? ORDER BY rid", (model,)
            ).fetchall()
        if not rows:
            return np.zeros(0, dtype=np.int64), np.zeros((0, 0), dtype=np.float32)
        rids = np.array([r[0] for r in rows], dtype=np.int64)
        matrix = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
        return rids, matrix

    def lexical(self, query: str, limit: int, heading_weight: float = 2.0) -> list[tuple[int, float]]:
        """BM25 over (heading, text). Returns (rid, score) with larger scores better."""
        match = fts_query(query)
        if not match:
            return []
        with self._lock:
            rows = self._db.execute(
                "SELECT rowid, -bm25(sections_fts, ?, 1.0) AS score FROM sections_fts "
                "WHERE sections_fts MATCH ? ORDER BY score DESC, rowid LIMIT ?",
                (heading_weight, match, limit),
            ).fetchall()
        return [(int(r[0]), float(r[1])) for r in rows]
