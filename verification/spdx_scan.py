"""Offline SPDX and dependency inventory for the sandbox.

The runtime is the Python standard library on a pinned slim
image, beside pinned Postgres and Redis service images. This
scan fails if a copyleft identifier appears in shipped code or
configuration, or if a third-party dependency manifest appears.
The Redis image is pinned to the 7.2 line, whose terms are the
permissive BSD three-clause licence recorded below.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COPYLEFT = ["GPL", "AGPL", "LGPL", "SSPL", "MPL", "EPL", "CDDL"]
SCAN_DIRS = ["workspace", "solution", "tests", "environment"]
SCAN_FILES = ["Dockerfile", "docker-compose.yml", "task.yaml"]
MANIFESTS = ["requirements.txt", "Pipfile", "pyproject.toml",
             "package.json", "Gemfile", "Cargo.toml", "go.mod"]


def scan():
    findings = []
    scanned = 0
    paths = []
    for name in SCAN_DIRS:
        paths.extend(p for p in (ROOT / name).rglob("*") if p.is_file())
    paths.extend(ROOT / name for name in SCAN_FILES)
    pattern = re.compile(r"\b(" + "|".join(COPYLEFT) + r")\b")
    for path in sorted(paths):
        if "__pycache__" in path.parts:
            continue
        scanned += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in pattern.finditer(text):
            findings.append({"file": str(path.relative_to(ROOT)),
                             "identifier": match.group(1)})
    manifests = [name for name in MANIFESTS if (ROOT / name).exists()]
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    base = re.search(r"^FROM\s+(\S+)", dockerfile, re.MULTILINE).group(1)
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    database = re.search(r"image:\s*(postgres:\S+)", compose).group(1)
    cache = re.search(r"image:\s*(redis:\S+)", compose).group(1)
    return {
        "components": [
            {"name": "search-reindex-sandbox-app", "spdx": "MIT",
             "origin": "original synthetic code and data"},
            {"name": base, "spdx": "PSF-2.0",
             "origin": "pinned Python runtime image"},
            {"name": "python-standard-library", "spdx": "PSF-2.0",
             "origin": "only runtime dependency"},
            {"name": database, "spdx": "PostgreSQL",
             "origin": "pinned bundle store service image"},
            {"name": cache, "spdx": "BSD-3-Clause",
             "origin": "pinned query cache service image, 7.2 line"},
        ],
        "third_party_packages": [],
        "dependency_manifests_found": manifests,
        "files_scanned": scanned,
        "copyleft_findings": findings,
        "ok": not findings and not manifests,
    }


if __name__ == "__main__":
    print(json.dumps(scan(), indent=2))
