from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_tracked_local_state import find_tracked_local_state


class TrackedLocalStateTests(unittest.TestCase):
    def make_repo(self, root: Path) -> None:
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "Local State Test"], cwd=root, check=True)

    def test_clean_repo_has_no_generated_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_repo(root)
            (root / "src").mkdir()
            (root / "src" / "main.py").write_text("print('ok')\\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            self.assertEqual(find_tracked_local_state(root), [])

    def test_detects_root_generated_paths_recursively_and_with_unicode_names(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_repo(root)
            paths = [
                ".repowise/config.yaml",
                "node_modules/example/index.js",
                "logs/运行日志.log",
            ]
            for name in paths:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("generated\\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            self.assertEqual(find_tracked_local_state(root), sorted(paths))

    def test_untracked_ignored_local_state_is_not_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_repo(root)
            (root / ".gitignore").write_text(".repowise/\\nnode_modules/\\nlogs/\\n", encoding="utf-8")
            for name in (".repowise/config.yaml", "node_modules/a.js", "logs/app.log"):
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("generated\\n", encoding="utf-8")
            subprocess.run(["git", "add", ".gitignore"], cwd=root, check=True)
            self.assertEqual(find_tracked_local_state(root), [])


if __name__ == "__main__":
    unittest.main()
