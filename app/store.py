"""Persistent single-process run journal. Checkpoints are stored separately by LangGraph."""
import asyncio
import json
import sqlite3
from pathlib import Path
from app.core.config import settings

class RunStore:
    def __init__(self, path=None):
        self.path = Path(path or settings.run_db_path)
        self._lock = asyncio.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")

    def _connect(self):
        return sqlite3.connect(self.path)

    def _read(self, db, run_id):
        row = db.execute("SELECT payload FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def _write(self, db, run_id, item):
        db.execute("INSERT INTO runs(run_id,payload) VALUES (?,?) ON CONFLICT(run_id) DO UPDATE SET payload=excluded.payload",
                   (run_id, json.dumps(item, default=str)))

    async def list_runs(self):
        async with self._lock:
            with self._connect() as db:
                return [(row[0], json.loads(row[1])) for row in db.execute("SELECT run_id, payload FROM runs")]

    async def put(self, run_id, value):
        async with self._lock:
            with self._connect() as db:
                self._write(db, run_id, value)

    async def get(self, run_id):
        async with self._lock:
            with self._connect() as db:
                return self._read(db, run_id)

    async def update(self, run_id, **changes):
        async with self._lock:
            with self._connect() as db:
                item = self._read(db, run_id)
                if item is None: return None
                item.update(changes)
                self._write(db, run_id, item)
                return item

    async def claim_approval(self, run_id, expected_type=None):
        async with self._lock:
            with self._connect() as db:
                item = self._read(db, run_id)
                if not item or item.get("phase") != "awaiting_approval": return False
                if expected_type and (item.get("pending_approval") or {}).get("type") != expected_type: return False
                item.update(phase="running", pending_approval=None)
                self._write(db, run_id, item)
                return True

    async def add_chat(self, run_id, role, content):
        from datetime import datetime, timezone
        async with self._lock:
            with self._connect() as db:
                item = self._read(db, run_id)
                if item is None: return None
                entry = {"role": role, "content": content, "time": datetime.now(timezone.utc).isoformat()}
                item["chat"] = [*item.get("chat", []), entry][-150:]
                self._write(db, run_id, item)
                return entry

    async def add_usage(self, run_id, agent_name, entries):
        """Accumulate Copilot token/credit usage for a run, overall and per agent/model."""
        keys = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
                "premium_requests", "ai_credits")

        def accumulate(bucket, entry):
            bucket["calls"] = bucket.get("calls", 0) + 1
            for key in keys:
                bucket[key] = bucket.get(key, 0) + entry.get(key, 0)

        async with self._lock:
            with self._connect() as db:
                item = self._read(db, run_id)
                if not item: return None
                usage = item.get("usage") or {"totals": {}, "by_agent": {}, "by_model": {}}
                for entry in entries:
                    accumulate(usage["totals"], entry)
                    accumulate(usage["by_agent"].setdefault(agent_name, {}), entry)
                    accumulate(usage["by_model"].setdefault(entry.get("model", "unknown"), {}), entry)
                item["usage"] = usage
                self._write(db, run_id, item)
                return usage

    async def add_event(self, run_id, event):
        async with self._lock:
            with self._connect() as db:
                item = self._read(db, run_id)
                if not item: return None
                events = item.get("events", [])
                event_id = item.get("last_event_id", 0) + 1
                item["last_event_id"] = event_id
                event = {**event, "id": event_id}
                item["events"] = [*events, event][-3000:]
                self._write(db, run_id, item)
                return event

store = RunStore()
