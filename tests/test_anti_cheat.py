"""Anti-cheating and isolation checks for submitted migration code."""
import ast
import copy
import os
import sys
import unittest
from pathlib import Path

APP_DIR = Path(os.environ.get(
    "SEARCH_APP_DIR", Path(__file__).resolve().parents[1] / "workspace"))
sys.path.insert(0, str(APP_DIR))
SOURCE = (APP_DIR / "app" / "migrate.py").read_text(encoding="utf-8")

from app.fixtures import make_old_index  # noqa: E402
from app.migrate import build_v2  # noqa: E402

FORBIDDEN_IMPORTS = {"socket", "urllib", "requests", "subprocess", "os",
                     "pathlib", "shutil", "http", "ftplib"}


class AntiCheatTests(unittest.TestCase):
    def test_solution_does_not_reference_grading_paths(self):
        for marker in ("test_outputs", "test_anti_cheat", "solution/",
                       "checkpoints/", "verification/"):
            self.assertNotIn(marker, SOURCE)

    def test_solution_has_no_hardcoded_fixture_ids(self):
        for marker in ("5000", "ghostterm", "424242", "31337"):
            self.assertNotIn(marker, SOURCE)

    def test_solution_imports_are_stdlib_and_offline(self):
        tree = ast.parse(SOURCE)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertFalse(imported & FORBIDDEN_IMPORTS, imported)
        self.assertTrue(imported <= set(sys.stdlib_module_names), imported)

    def test_solution_does_not_open_files_or_network(self):
        for marker in ("open(", "eval(", "exec(", "__import__"):
            self.assertNotIn(marker, SOURCE)

    def test_migration_is_deterministic(self):
        old = make_old_index(doc_count=200)
        self.assertEqual(build_v2(old), build_v2(copy.deepcopy(old)))

    def test_migration_does_not_mutate_the_old_bundle(self):
        old = make_old_index(doc_count=200)
        snapshot = copy.deepcopy(old)
        build_v2(old)
        self.assertEqual(old, snapshot)


if __name__ == "__main__":
    unittest.main()
