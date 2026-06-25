"""core/tracker.py — SQLite log of every job shown to you, with your decision."""
from __future__ import annotations
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.table import Table

console = Console()


class Tracker:
    CREATE_SQL = """
    CREATE TABLE IF NOT EXISTS reviewed_jobs (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        platform    TEXT    NOT NULL,
        job_title   TEXT,
        company     TEXT,
        job_url     TEXT    UNIQUE,
        score       INTEGER,
        cover_letter_path TEXT,
        decision    TEXT    DEFAULT 'shown',  -- shown | applied | skipped | blocked
        reviewed_at TEXT
    );
    """

    def __init__(self, db_path: str):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db = db_path
        with sqlite3.connect(self._db) as con:
            con.execute(self.CREATE_SQL)

    def already_seen(self, job_url: str) -> bool:
        with sqlite3.connect(self._db) as con:
            row = con.execute(
                "SELECT 1 FROM reviewed_jobs WHERE job_url = ?", (job_url,)
            ).fetchone()
        return row is not None

    def record(
        self,
        platform: str,
        job_title: str,
        company: str,
        job_url: str,
        score: Optional[int] = None,
        cover_letter_path: Optional[str] = None,
        decision: str = "shown",
    ) -> Optional[int]:
        try:
            with sqlite3.connect(self._db) as con:
                cur = con.execute(
                    """INSERT INTO reviewed_jobs
                       (platform, job_title, company, job_url, score,
                        cover_letter_path, decision, reviewed_at)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        platform, job_title, company, job_url, score,
                        cover_letter_path, decision,
                        datetime.now().isoformat(timespec="seconds"),
                    ),
                )
                return cur.lastrowid
        except sqlite3.IntegrityError:
            # job_url already exists (UNIQUE constraint) — update decision instead
            self.update_decision(job_url, decision)
            return None

    def update_decision(self, job_url: str, decision: str):
        with sqlite3.connect(self._db) as con:
            con.execute(
                "UPDATE reviewed_jobs SET decision=? WHERE job_url=?",
                (decision, job_url),
            )

    def recent(self, n: int = 25):
        with sqlite3.connect(self._db) as con:
            rows = con.execute(
                """SELECT platform, job_title, company, score, decision, reviewed_at
                   FROM reviewed_jobs ORDER BY id DESC LIMIT ?""",
                (n,),
            ).fetchall()
        t = Table(title=f"Last {n} reviewed jobs", show_lines=True)
        for col in ("Platform", "Title", "Company", "Score", "Decision", "Reviewed At"):
            t.add_column(col)
        for r in rows:
            t.add_row(*[str(x or "") for x in r])
        console.print(t)

    def summary(self) -> dict:
        with sqlite3.connect(self._db) as con:
            rows = con.execute(
                "SELECT decision, COUNT(*) FROM reviewed_jobs GROUP BY decision"
            ).fetchall()
        return {r[0]: r[1] for r in rows}

    def print_summary(self):
        t = Table(title="Session Summary", show_lines=True)
        t.add_column("Decision"); t.add_column("Count", justify="right")
        for k, v in self.summary().items():
            t.add_row(k, str(v))
        console.print(t)
