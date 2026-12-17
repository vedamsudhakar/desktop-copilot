"""Step 5.4: SQLite store for preferences and recipes (working action sequences)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

SCHEMA = """
CREATE TABLE IF NOT EXISTS prefs (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recipes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    intent TEXT NOT NULL,
    app TEXT NOT NULL,
    steps TEXT NOT NULL,          -- JSON list of {tool, args, target}
    created REAL NOT NULL,
    uses INTEGER NOT NULL DEFAULT 0
);
"""


class Memory:
    def __init__(self, path: Path | str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=5)
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)

    def set_pref(self, key: str, value: str) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO prefs(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (key, value))

    def get_pref(self, key: str, default: str | None = None) -> str | None:
        with self.lock:
            row = self.db.execute("SELECT value FROM prefs WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def save_recipe(self, intent: str, app: str, steps: list[dict[str, Any]]) -> int:
        """Save, replacing an older recipe with a near-identical intent for the same app."""
        with self.lock, self.db:
            for rid, old in self.db.execute("SELECT id, intent FROM recipes WHERE app=?", (app,)).fetchall():
                if fuzz.token_sort_ratio(old.casefold(), intent.casefold()) >= 92:
                    self.db.execute("DELETE FROM recipes WHERE id=?", (rid,))
            cur = self.db.execute("INSERT INTO recipes(intent, app, steps, created) VALUES(?, ?, ?, ?)",
                                  (intent, app, json.dumps(steps), time.time()))
            return int(cur.lastrowid)

    def similar_recipes(self, intent: str, limit: int = 3, min_score: int = 70) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute("SELECT id, intent, app, steps, uses FROM recipes").fetchall()
        scored = [(fuzz.token_set_ratio(intent.casefold(), r[1].casefold()), r) for r in rows]
        scored = sorted((s for s in scored if s[0] >= min_score), key=lambda s: (-s[0], -s[1][4]))[:limit]
        return [{"id": r[0], "intent": r[1], "app": r[2], "steps": json.loads(r[3]), "score": s} for s, r in scored]

    def mark_used(self, recipe_id: int) -> None:
        with self.lock, self.db:
            self.db.execute("UPDATE recipes SET uses = uses + 1 WHERE id=?", (recipe_id,))

    def close(self) -> None:
        with self.lock:
            self.db.close()
