"""Explicitly import failed pushed runs from old runs.sqlite3 WITHOUT LangGraph checkpoints.

Usage: python scripts/import_failed_runs.py <OLD_RUNS_DB> <NEW_RUNS_DB>
Only failed, already pushed, locally tested runs are copied. Existing IDs never replaced.
Stop both backends before importing. No network, no secrets required.
"""
import json
import sqlite3
import sys
from pathlib import Path


def main():
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python scripts/import_failed_runs.py OLD_RUNS_DB NEW_RUNS_DB")
    src, dst = [Path(p).resolve() for p in sys.argv[1:]]
    if src == dst or not src.is_file():
        raise SystemExit("Provide distinct existing old database and destination paths")
    dst.parent.mkdir(parents=True, exist_ok=True)
    imported = 0
    with sqlite3.connect(src) as old, sqlite3.connect(dst) as new:
        new.execute("CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        for run_id, payload in old.execute("SELECT run_id, payload FROM runs"):
            row = json.loads(payload)
            st = row.get("state") or {}
            if (row.get("phase") != "failed" or not st.get("commit_sha") or
                not st.get("base_sha") or st.get("test_result", {}).get("status") != "PASSED"):
                continue
            row["pending_approval"] = None
            row["phase"] = "failed"
            new.execute("INSERT OR IGNORE INTO runs(run_id,payload) VALUES(?,?)", (run_id, json.dumps(row)))
            imported += new.execute("SELECT changes()").fetchone()[0]
    print(f"Imported {imported} failed pushed run(s). Use Recheck CI in the UI. No Git operation performed.")


if __name__ == "__main__":
    main()
