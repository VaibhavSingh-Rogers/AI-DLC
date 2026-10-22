"""Classify GitHub CI evidence for a specific commit; never infer success from missing checks.

GitHub Actions runs, Checks API runs and commit-status contexts are all checked.
CI checks must settle, and at least one positively successful signal must exist.
"""
from __future__ import annotations

GOOD_CONCLUSIONS = {"success", "neutral", "skipped"}
BAD_CONCLUSIONS = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}


def summarize_ci(checks: list[dict], statuses: list[dict], workflows: list[dict], required_names: list[str] | None = None, source_errors: dict | None = None) -> dict:
    signals = []
    for item in checks:
        signals.append({"kind": "check", "name": item.get("name", "unnamed check"),
                        "status": item.get("status"), "conclusion": item.get("conclusion"),
                        "url": item.get("url", ""), "detail": item.get("detail", "")})
    for item in statuses:
        state = item.get("state", "pending")
        signals.append({"kind": "status", "name": item.get("context", "unnamed status"),
                        "status": "completed" if state != "pending" else "pending",
                        "conclusion": "success" if state == "success" else "failure" if state in {"failure", "error"} else None,
                        "url": item.get("url", ""), "detail": item.get("description", "")})
    for item in workflows:
        signals.append({"kind": "workflow", "name": item.get("name", "unnamed workflow"),
                        "status": item.get("status"), "conclusion": item.get("conclusion"),
                        "url": item.get("url", ""), "detail": item.get("detail", "")})
    bad = [s for s in signals if s["conclusion"] in BAD_CONCLUSIONS or
           (s["status"] == "completed" and s["conclusion"] not in GOOD_CONCLUSIONS)]
    pending = [s for s in signals if s["status"] != "completed"]
    successful = [s for s in signals if s["conclusion"] == "success"]
    observed = {s["name"].casefold() for s in signals}
    absent = [name for name in (required_names or []) if name.casefold() not in observed]
    # Even an empty list of checks must NEVER count as a clean run.
    passed = bool(successful) and not bad and not pending and not absent
    # A failed check is not a finished pipeline if other checks are still running.
    # Continue polling until all observed checks settle, then report the failure.
    phase = "PENDING" if pending or absent else "FAILED" if bad else "PASSED" if passed else "PENDING"
    return {"status": phase,
            "source_errors": source_errors or {}, "available_sources": [name for name in ("checks", "statuses", "actions") if name not in (source_errors or {})],
            "passed": passed, "checks": signals, "failed_checks": bad,
            "pending_checks": pending, "missing_required_checks": absent,
            "successful_check_count": len(successful), "observed_check_count": len(signals)}
