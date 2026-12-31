"""SPDX and dependency inventory scan for the sandbox.

The runtime installs two pinned permissive drivers, pg8000 under
BSD-3-Clause and redis under MIT, beside pinned Postgres and
Redis service images. This scan fails if a copyleft identifier
appears in shipped code or configuration outside the provenance
declaration files, or if the lock file drifts from the declared
inventory. Run with --out-dir to write the report elsewhere; the
default mode is read-only and prints the report.
"""
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COPYLEFT = ["GPL", "AGPL", "LGPL", "SSPL", "MPL", "EPL", "CDDL"]
SCAN_DIRS = ["workspace", "solution", "tests", "db", "fixtures"]
SCAN_FILES = ["Dockerfile", "docker-compose.yml", "task.yaml",
              "requirements.lock", "instruction.md", "README.md"]
DECLARATION_FILES = {"spdx_inventory.json", "LICENSE_AND_PROVENANCE.md"}
COMPONENTS = [
    {"name": "search-reindex-sandbox-app", "version": "3.0.0",
     "spdx": "MIT", "origin": "original synthetic code and data",
     "direct": True},
    {"name": "python:3.12.7-slim-bookworm", "version": "3.12.7",
     "spdx": "PSF-2.0", "origin": "pinned Python runtime image",
     "direct": True},
    {"name": "pg8000", "version": "1.31.2", "spdx": "BSD-3-Clause",
     "origin": "Postgres DB-API driver, requirements.lock",
     "direct": True},
    {"name": "redis", "version": "5.2.1", "spdx": "MIT",
     "origin": "Redis client, requirements.lock", "direct": True},
    {"name": "scramp", "version": "1.5.0", "spdx": "BSD-3-Clause",
     "origin": "transitive dependency of pg8000", "direct": False},
    {"name": "asn1crypto", "version": "1.5.1", "spdx": "MIT",
     "origin": "transitive dependency of scramp", "direct": False},
    {"name": "python-dateutil", "version": "2.9.0.post0",
     "spdx": "Apache-2.0 OR BSD-3-Clause",
     "origin": "transitive dependency of pg8000", "direct": False},
    {"name": "six", "version": "1.16.0", "spdx": "MIT",
     "origin": "transitive dependency of python-dateutil",
     "direct": False},
    {"name": "postgres:16.4-alpine", "version": "16.4",
     "spdx": "PostgreSQL", "origin": "pinned database service image",
     "direct": True},
    {"name": "redis:7.2.4-alpine", "version": "7.2.4",
     "spdx": "BSD-3-Clause", "origin": "pinned cache service image",
     "direct": True},
]


def scan(root=ROOT):
    findings = []
    scanned = 0
    paths = []
    for name in SCAN_DIRS:
        base = root / name
        if base.exists():
            paths.extend(p for p in base.rglob("*") if p.is_file())
    paths.extend(root / name for name in SCAN_FILES)
    pattern = re.compile(r"\b(" + "|".join(COPYLEFT) + r")\b")
    for path in sorted(paths):
        if "__pycache__" in path.parts or not path.exists():
            continue
        if path.name in DECLARATION_FILES:
            continue
        scanned += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in pattern.finditer(text):
            findings.append({"file": str(path.relative_to(root)),
                             "identifier": match.group(1)})
    lock = (root / "requirements.lock").read_text(encoding="utf-8")
    pinned = {}
    for line in lock.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "==" in line:
            name, version = line.split("==", 1)
            pinned[name.strip()] = version.strip()
    declared = {c["name"]: c["version"] for c in COMPONENTS
                if c["name"] in pinned}
    lock_matches = pinned == declared
    return {
        "components": COMPONENTS,
        "third_party_packages": sorted(pinned),
        "lock_pins": pinned,
        "lock_matches_inventory": lock_matches,
        "files_scanned": scanned,
        "copyleft_findings": findings,
        "ok": not findings and lock_matches,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default=None,
                        help="write spdx_scan.json into this directory")
    args = parser.parse_args()
    report = scan()
    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "spdx_scan.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
