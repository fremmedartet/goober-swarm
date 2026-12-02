import sqlite3, time
from pathlib import Path
from typing import Dict, List

class SwarmDB:
    def __init__(self, db_path: str = "/home/aiuser/workspace/.goober_swarm.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS agents (
                    name TEXT PRIMARY KEY, talents TEXT, turns_used INTEGER DEFAULT 0,
                    session_summary TEXT DEFAULT '', auth_status TEXT DEFAULT 'UNKNOWN'
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, goal TEXT, lead TEXT, status TEXT,
                    steps INTEGER DEFAULT 0, result TEXT DEFAULT '', created_at REAL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, sender TEXT, target TEXT, kind TEXT, body TEXT
                );
            """)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(str(self.db_path), check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    def load_agents(self) -> Dict[str, dict]:
        with self._conn() as c:
            return {r["name"]: dict(r) for r in c.execute("SELECT * FROM agents").fetchall()}

    def save_agent(self, name: str, talents: str, turns: int, summary: str, auth: str):
        with self._conn() as c:
            c.execute("""
                INSERT INTO agents (name, talents, turns_used, session_summary, auth_status) VALUES (?,?,?,?,?)
                ON CONFLICT(name) DO UPDATE SET talents=excluded.talents, turns_used=excluded.turns_used,
                session_summary=excluded.session_summary, auth_status=excluded.auth_status
            """, (name, talents, turns, summary, auth))

    def load_tasks(self) -> Dict[str, dict]:
        with self._conn() as c:
            return {r["id"]: dict(r) for r in c.execute("SELECT * FROM tasks ORDER BY created_at ASC").fetchall()}

    def save_task(self, t: dict):
        with self._conn() as c:
            c.execute("""
                INSERT INTO tasks (id, goal, lead, status, steps, result, created_at) VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET status=excluded.status, steps=excluded.steps, result=excluded.result
            """, (t["id"], t["goal"], t["lead"], t["status"], t["steps"], t["result"], t.get("created_at", time.time())))

    def append_message(self, ts: float, sender: str, target: str, kind: str, body: str):
        with self._conn() as c:
            c.execute("INSERT INTO messages (ts, sender, target, kind, body) VALUES (?,?,?,?,?)", (ts, sender, target, kind, body))

    def load_messages(self, limit: int = 200) -> List[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT ts, sender, target, kind, body FROM messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in reversed(rows)]
