"""Hash the exact working-tree state to bind a review to its approved content."""
import hashlib
import os
from pathlib import Path
from app.execution import run_command

async def workspace_digest(workspace, mock=False):
    if mock:
        return "mock-unchanged-digest"
    root = Path(workspace).resolve()
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("GITHUB_", "GH_TOKEN", "JIRA_", "SONAR_", "API_TOKEN", "GIT_CONFIG_"))}
    tracked = await run_command(["git", "diff", "--no-ext-diff", "--binary", "HEAD"], str(root), env=env,
                                timeout=90, output_limit=10_000_000)
    untracked = await run_command(["git", "ls-files", "--others", "--exclude-standard", "-z"], str(root),
                                  env=env, timeout=30, output_limit=2_000_000)
    if not tracked["passed"] or not untracked["passed"]:
        raise RuntimeError("Cannot calculate code review fingerprint")
    if len(tracked["output"].encode()) >= 9_999_900:
        raise RuntimeError("Review diff is too large to fingerprint safely")
    h = hashlib.sha256(tracked["output"].encode())
    for name in sorted(untracked["output"].split("\x00")):
        if not name: continue
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise RuntimeError("Unsafe untracked file in the review workspace")
        h.update(name.encode())
        with path.open("rb") as f:
            for block in iter(lambda: f.read(65536), b""):
                h.update(block)
    return h.hexdigest()


async def changed_paths_since(workspace, base_sha):
    """All tracked and untracked paths, including committed agent changes."""
    import os
    from app.execution import run_command
    env = {k: v for k,v in os.environ.items() if not k.upper().startswith(("GITHUB_", "GH_TOKEN", "JIRA_", "SONAR_", "API_TOKEN", "GIT_CONFIG_"))}
    paths = []
    for args in (["git", "diff", "--name-only", base_sha, "--"],
                 ["git", "ls-files", "--others", "--exclude-standard"]):
        result = await run_command(args, workspace, 60, env=env, output_limit=200000)
        if not result["passed"]:
            raise ValueError("Cannot audit edited files; refusing to allow publication")
        paths.extend(line.strip().replace("\\", "/") for line in result["output"].splitlines() if line.strip())
    return sorted(set(paths))
