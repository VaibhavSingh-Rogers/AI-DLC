"""Fail-closed scope validation before any human approval/push."""
from pathlib import PurePosixPath
import fnmatch


def check_scope(changed_paths: list[str], max_files: int = 10, allow: list[str] | None = None):
    paths = list(dict.fromkeys(changed_paths))
    if not paths:
        raise ValueError("Copilot produced no changed files. Review the Jira story; do not publish an empty run")
    if len(paths) > max_files:
        raise ValueError(f"Copilot changed {len(paths)} files (approved limit {max_files}). Review scope before any push: {paths[:25]}")
    allowed = [p.replace('\\', '/').strip() for p in (allow or []) if p.strip()]
    for pattern in allowed:
        if pattern.startswith('/') or '..' in PurePosixPath(pattern).parts or pattern.startswith('.git'):
            raise ValueError('Invalid allowed path pattern')
    if allowed:
        extra = [p for p in paths if not any(fnmatch.fnmatchcase(p, pattern) or
                 p.startswith(pattern.rstrip('/') + '/') for pattern in allowed)]
        if extra:
            raise ValueError(f"Copilot modified files outside the allowed scope: {extra}. Nothing has been pushed")
    return {"changed_files": paths, "file_count": len(paths), "limit": max_files, "allowed_paths": allowed}
