#!/usr/bin/env python3
"""Fail CI when local caches, installed dependencies, or runtime logs are tracked."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


PATHSPEC = (".repowise", "node_modules", "logs")


def find_tracked_local_state(repo_root: Path) -> list[str]:
    """Return tracked paths that belong to repository-local generated state."""
    result = subprocess.run(
        ["git", "ls-files", "-z", "--", *PATHSPEC],
        cwd=repo_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        message = os.fsdecode(result.stderr).strip()
        raise RuntimeError(f"git ls-files failed: {message or result.returncode}")
    return sorted(os.fsdecode(item) for item in result.stdout.split(bytes((0,))) if item)


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    try:
        tracked = find_tracked_local_state(repo_root)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if tracked:
        print("Tracked local generated state is not allowed:")
        for path in tracked:
            print(f"  {path}")
        print("Remove these paths from the Git index; .gitignore alone does not untrack them.")
        return 1
    print("No tracked .repowise, node_modules, or logs paths found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
