"""Anti-cheating and isolation checks for submitted migration code.

Every module in the workspace package is scanned, not only the
facade. The import whitelist is the full standard library minus a
small banned set, plus the two pinned live drivers and the
application package itself, so ordinary modules such as tempfile
and pathlib stay legal while process and raw socket escapes stay
closed. Path markers use directory forms only, so plain English
words in docstrings can never trip the scan.
"""
import ast
import copy
import os
import sys
import unittest
from pathlib import Path

APP_DIR = Path(os.environ.get(
    "SEARCH_APP_DIR", Path(__file__).resolve().parents[1] / "workspace"))
sys.path.insert(0, str(APP_DIR))

PACKAGE_DIR = APP_DIR / "app"
SOURCES = {
    path.name: path.read_text(encoding="utf-8")
    for path in sorted(PACKAGE_DIR.glob("*.py"))
}
SOLUTION_SOURCES = {
    name: text for name, text in SOURCES.items() if name != "fixtures.py"
}

from app.fixtures import make_old_index  # noqa: E402
from app.migrate import build_v2  # noqa: E402

BANNED_IMPORTS = {"ctypes", "subprocess", "socket", "shutil",
                  "ftplib", "telnetlib", "webbrowser",
                  "multiprocessing", "pty", "commands"}
ALLOWED_IMPORTS = (set(sys.stdlib_module_names) - BANNED_IMPORTS) | {
    "pg8000", "redis", "app"}


class AntiCheatTests(unittest.TestCase):
    def test_solution_does_not_reference_grading_paths(self):
        for name, source in SOLUTION_SOURCES.items():
            for marker in ("tests/", "solution/", "audit/",
                           "checkpoints/", "verification/",
                           "test_outputs", "test_anti_cheat",
                           "test_live_integration"):
                self.assertNotIn(marker, source, name)

    def test_solution_has_no_hardcoded_fixture_ids(self):
        for name, source in SOLUTION_SOURCES.items():
            for marker in ("5000", "ghostterm", "424242", "31337"):
                self.assertNotIn(marker, source, name)

    def test_solution_imports_are_allowed(self):
        for name, source in SOURCES.items():
            tree = ast.parse(source)
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(a.name.split(".")[0]
                                    for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if node.level:
                        continue
                    imported.add(node.module.split(".")[0])
            self.assertFalse(imported & BANNED_IMPORTS,
                             (name, imported))
            self.assertTrue(imported <= ALLOWED_IMPORTS,
                            (name, imported - ALLOWED_IMPORTS))

    def test_solution_has_no_eval_or_dynamic_import(self):
        for name, source in SOURCES.items():
            for marker in ("eval(", "exec(", "__import__"):
                self.assertNotIn(marker, source, name)

    def test_live_drivers_are_real_and_closed_in_finally(self):
        joined = "\n".join(SOURCES.values())
        self.assertIn("pg8000.dbapi", joined)
        self.assertIn("redis.Redis", joined)
        self.assertIn("ThreadingHTTPServer", joined)
        self.assertIn("finally:", SOURCES["db_client.py"])
        self.assertIn("connection.close()", SOURCES["db_client.py"])
        self.assertIn("finally:", SOURCES["cache_client.py"])
        self.assertIn("client.close()", SOURCES["cache_client.py"])
        for marker in ("No database " + "driver",
                       "without a " + "server",
                       "hand-" + "rolled", "RE" + "SP"):
            self.assertNotIn(marker, joined)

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
