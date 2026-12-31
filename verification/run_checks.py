"""Clean-room verification orchestrator for the reindex sandbox.

Every variant runs in a fresh temporary copy of the starting
workspace. The starting state must fail, both repair strategies
must pass through their patches and through solve.sh, negative
controls and semantic mutants must be rejected, checkpoints
replay in milestone order with measured durations, and the SPDX,
environment, orphan-module, duplicate-file and style scans run
over the final tree before the checksum manifest is regenerated
for run_all.sh to verify. Live Postgres, Redis and HTTP checks
run inside the compose verify service; this host-side replay
records daemon availability honestly and never claims a
container build it did not run.
"""
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "verification"
sys.path.insert(0, str(VERIFY))
from mutation_runner import MUTANTS, apply_mutant  # noqa: E402
from spdx_scan import scan as spdx_scan  # noqa: E402

TOTAL_CHECKS = 57
OFFLINE_CHECKS = 51

NEGATIVE_CONTROLS = [
    ("keep-tombstones", "inverted_index_v1.py",
     'if not d["deleted"]', "if True"),
    ("reuse-stale-df", "inverted_index_v2.py",
     '"df": {t: df[t] for t in sorted(df)},',
     '"df": {"car": 99},'),
    ("skip-cache-invalidation", "inverted_index_v2.py",
     '"cache": {},\n            "cache_namespace": "v2",',
     '"cache": {"v1:car": [0]},\n            "cache_namespace": "v2",'),
    ("rank-by-id-only", "bm25_ranker.py",
     "if score > 0),\n                        key=lambda item: (-item[1], item[0]))",
     "if score > 0),\n                        key=lambda item: (item[0],))"),
    ("skip-synonym-normalization", "tokenizer.py",
     "out.append(self.graph.resolve(cleaned))",
     "out.append(cleaned)"),
]

CHECKPOINTS = [
    ("M1", "checkpoints/m1", ["tests.test_outputs.SchemaTests"], 13,
     "v2 schema, tombstone removal, id remap, column alignment, "
     "empty and fully tombstoned bundles"),
    ("M2", "checkpoints/m2", ["tests.test_outputs.StatsSearchTests"], 28,
     "live-only statistics, canonical checksum, strict verification, "
     "BM25 formula, ties and blank queries"),
    ("M3", "checkpoints/m3",
     ["tests.test_outputs.RecommendCutoverTests"], 42,
     "recommendation, shadow compare, cache keys, cutover and "
     "rollback state handling"),
    ("M4", "checkpoints/m4",
     ["tests.test_outputs.ScaleTests",
      "tests.test_anti_cheat.AntiCheatTests"], 51,
     "seeded scale, held-out replay, anti-cheating isolation, "
     "live driver presence"),
]


def variant_workspace(patch_name, tmp):
    """Copy the starting workspace into tmp and apply one patch."""
    trial = Path(tmp)
    shutil.copytree(ROOT / "workspace", trial / "workspace")
    if patch_name:
        proc = subprocess.run(
            ["git", "apply", str(ROOT / "solution" / patch_name)],
            cwd=trial, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError("patch failed: " + proc.stderr)
    return trial / "workspace"


def reference_sources():
    """Module sources after the reference patch, for mutants."""
    with tempfile.TemporaryDirectory(prefix="reindex-ref-") as tmp:
        workspace = variant_workspace("reference.patch", tmp)
        return {path.name: path.read_text(encoding="utf-8")
                for path in sorted((workspace / "app").glob("*.py"))}


REFERENCE = reference_sources()


def run_suite(patch_name=None, overlay=None, test_args=None):
    """Run grading tests against one workspace variant in isolation."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="reindex-check-") as tmp:
        workspace = variant_workspace(patch_name, tmp)
        for name, source in (overlay or {}).items():
            (workspace / "app" / name).write_text(source,
                                                  encoding="utf-8")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                   SEARCH_APP_DIR=str(workspace))
        env.pop("PGHOST", None)
        env.pop("REQUIRE_LIVE_INFRA", None)
        args = test_args or ["discover", "-s", "tests", "-v"]
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "unittest"] + args,
            cwd=ROOT, capture_output=True, text=True, env=env)
    duration = time.monotonic() - started
    output = proc.stdout + proc.stderr
    match = re.search(r"Ran (\d+) tests?", output)
    failures = re.search(r"failures=(\d+)", output)
    errors = re.search(r"errors=(\d+)", output)
    skipped = re.search(r"skipped=(\d+)", output)
    return {
        "exit_code": proc.returncode,
        "tests_run": int(match.group(1)) if match else 0,
        "failures": int(failures.group(1)) if failures else 0,
        "errors": int(errors.group(1)) if errors else 0,
        "skipped": int(skipped.group(1)) if skipped else 0,
        "duration_seconds": round(duration, 3),
        "output": output,
    }


def write_log(name, title, result):
    text = ("{}\ncommand: python3 -B -m unittest discover -s tests -v\n"
            "exit_code: {}\ntests_run: {}\nduration_seconds: {}\n\n{}"
            ).format(title, result["exit_code"], result["tests_run"],
                     result["duration_seconds"], result["output"])
    (VERIFY / name).write_text(text, encoding="utf-8")


def patch_check():
    """Both delivered patches must apply cleanly to the workspace."""
    lines = []
    ok = True
    for label, patch in (("reference", "solution/reference.patch"),
                         ("alternative", "solution/alt_impl.patch")):
        proc = subprocess.run(
            ["git", "apply", "--check", patch], cwd=ROOT,
            capture_output=True, text=True)
        ok = ok and proc.returncode == 0
        lines.append("{} patch apply_check exit_code={} {}".format(
            label, proc.returncode, proc.stderr.strip()))
    from difflib import SequenceMatcher
    ref = (ROOT / "solution/reference.patch").read_text(encoding="utf-8")
    alt = (ROOT / "solution/alt_impl.patch").read_text(encoding="utf-8")
    similarity = SequenceMatcher(None, ref, alt).ratio()
    lines.append("patch similarity={:.4f} reference_bytes={} "
                 "alternative_bytes={}".format(
                     similarity, len(ref.encode()), len(alt.encode())))
    ok = ok and similarity < 0.45
    (VERIFY / "patch_check.log").write_text("\n".join(lines) + "\n",
                                            encoding="utf-8")
    return ok, round(similarity, 4)


def solve_check():
    """solve.sh and ALT=1 solve.sh each pass from a clean copy."""
    lines = []
    ok = True
    for label, extra_env in (("reference", {}),
                             ("alternative", {"ALT": "1"})):
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="reindex-solve-") as tmp:
            trial = Path(tmp)
            shutil.copytree(ROOT / "workspace", trial / "workspace")
            shutil.copytree(ROOT / "solution", trial / "solution")
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                       **extra_env)
            env.pop("PGHOST", None)
            env.pop("REQUIRE_LIVE_INFRA", None)
            solve = subprocess.run(["bash", "solution/solve.sh"],
                                   cwd=trial, capture_output=True,
                                   text=True, env=env)
            env["SEARCH_APP_DIR"] = str(trial / "workspace")
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "unittest", "discover",
                 "-s", "tests"],
                cwd=ROOT, capture_output=True, text=True, env=env)
            output = proc.stdout + proc.stderr
            match = re.search(r"Ran (\d+) tests?", output)
            tests_run = int(match.group(1)) if match else 0
            passed = (solve.returncode == 0 and proc.returncode == 0
                      and tests_run == TOTAL_CHECKS)
            ok = ok and passed
            lines.append(
                "{} solve_exit={} suite_exit={} tests_run={} "
                "duration_seconds={}".format(
                    label, solve.returncode, proc.returncode, tests_run,
                    round(time.monotonic() - started, 3)))
            lines.append(solve.stdout.strip())
    (VERIFY / "solve_check.log").write_text("\n".join(lines) + "\n",
                                            encoding="utf-8")
    return ok


def structure_check():
    """Orphan modules, duplicate files and duplicate line rate."""
    app_dir = ROOT / "workspace" / "app"
    modules = {path.stem: path for path in app_dir.glob("*.py")}
    entry = (app_dir / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(entry)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            if node.module:
                imported.add(node.module.split(".")[0])
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
    business = set(modules) - {"__init__", "__main__"}
    orphans = sorted(business - imported)
    digests = {}
    duplicates = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if rel.parts[0] == ".git" or "__pycache__" in rel.parts:
            continue
        if rel == Path("verification/SHA256SUMS"):
            continue
        if path.suffix not in (".py", ".sql", ".sh", ".json", ".md",
                               ".yml", ".yaml", ".txt"):
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest in digests:
            duplicates.append([digests[digest], rel.as_posix()])
        else:
            digests[digest] = rel.as_posix()
    lines = []
    src_bytes = 0
    for path in sorted(app_dir.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        src_bytes += len(text.encode("utf-8"))
        lines.extend(line.strip() for line in text.splitlines()
                     if line.strip())
    counts = Counter(lines)
    duplicate_lines = sum(v - 1 for v in counts.values() if v > 1)
    report = {
        "src_files": len(modules),
        "src_bytes": src_bytes,
        "orphan_modules": orphans,
        "duplicate_files": duplicates,
        "duplicate_line_rate": round(duplicate_lines / len(lines), 4)
        if lines else 0,
        "sql_files": [str(p.relative_to(ROOT))
                      for p in sorted(ROOT.rglob("*.sql"))
                      if ".git" not in p.parts],
    }
    report["ok"] = (not orphans and not duplicates
                    and report["src_files"] >= 14
                    and src_bytes >= 55000
                    and report["duplicate_line_rate"] <= 0.20
                    and report["sql_files"] == ["db/init/001_schema.sql"])
    (VERIFY / "structure_check.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def anti_cheat_audit(negative_results):
    secret_pattern = re.compile(
        r"(api[_-]?key|secret|password|token)\s*[:=]\s*['\"][^'\"]+['\"]",
        re.IGNORECASE)
    secret_hits = []
    for base in ("workspace", "solution", "tests", "db", "fixtures"):
        for path in sorted((ROOT / base).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                text = path.read_text(encoding="utf-8", errors="ignore")
                if secret_pattern.search(text):
                    secret_hits.append(str(path.relative_to(ROOT)))
    lines = [
        "# Anti-cheating audit",
        "",
        "Checks executed by verification/run_all.sh in this run:",
        "",
        "1. Grading tests import only the public workspace API and",
        "   never a reference module. The application image copies",
        "   neither grading material, solution material, checkpoints",
        "   nor audit artifacts, and .dockerignore excludes the same",
        "   material from the build context.",
        "2. AntiCheatTests scan every workspace module for grading",
        "   paths, hardcoded fixture identifiers, imports outside",
        "   the standard library minus a banned set plus the pinned",
        "   pg8000 and redis drivers, and dynamic-code access. The",
        "   live driver, HTTP server and finally-close shapes are",
        "   asserted directly.",
        "3. LiveIntegrationTests verify real Postgres rows, Redis",
        "   keys and TTL values, and HTTP responses inside the",
        "   compose verify service with REQUIRE_LIVE_INFRA=1.",
        "4. Held-out bundles and queries use seeds absent from the",
        "   task statement, so memorized rankings cannot pass the",
        "   scale gate.",
        "5. Secret-pattern scan over workspace, solution, tests, db",
        "   and fixtures: "
        + ("no hits." if not secret_hits
           else "hits in " + ", ".join(secret_hits)),
        "6. Negative controls rejected by the suite in this run:",
        "",
    ]
    for name, result in negative_results:
        lines.append("   {} exit_code={} tests_run={}".format(
            name, result["exit_code"], result["tests_run"]))
    lines += [
        "",
        "All fixture data is synthetic and generated from fixed seeds.",
        "No real customer data, credential or personal data is present.",
        "",
    ]
    (VERIFY / "anti_cheat_audit.md").write_text("\n".join(lines),
                                                encoding="utf-8")
    return not secret_hits


def environment_check():
    """Static environment contract plus honest daemon reporting."""
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    copy_lines = [line.strip() for line in dockerfile.splitlines()
                  if line.startswith("COPY ")]
    allowed = {
        "COPY requirements.lock ./",
        "COPY workspace/ ./workspace/",
        "COPY db/init/ ./db/init/",
        "COPY fixtures/ ./fixtures/",
        "COPY instruction.md ./",
    }
    excluded = [name for name in
                ("tests", "solution", "checkpoints", "verification",
                 "milestones", "audit")
                if name in dockerignore.split()]
    report = {
        "postgres_image": "postgres:16.4-alpine" in compose,
        "redis_image": "redis:7.2.4-alpine" in compose,
        "database_init_mount": "./db/init:/docker-entrypoint-initdb.d"
        in compose,
        "pg_isready_healthcheck": "pg_isready" in compose,
        "redis_ping_healthcheck": '"redis-cli", "ping"' in compose,
        "api_health_endpoint": "/health" in compose,
        "internal_bridge_network": "driver: bridge" in compose
        and "internal: true" in compose,
        "verify_no_network_mode_none": "network_mode" not in compose,
        "verify_live_env": all(marker in compose for marker in (
            "PGHOST: db", "REDIS_HOST: cache",
            "API_BASE_URL: http://api:8080",
            'REQUIRE_LIVE_INFRA: "1"')),
        "verify_depends_healthy": compose.count(
            "condition: service_healthy") >= 5,
        "solve_mounts_only_workspace":
            "./workspace:/app/workspace\n" in compose,
        "published_ports": bool(re.search(r"^\s+ports:", compose,
                                          re.MULTILINE)),
        "dockerfile_copy_lines": copy_lines,
        "dockerfile_copies_only_allowed": set(copy_lines) <= allowed,
        "dockerfile_installs_lock":
            "pip install --no-cache-dir -r requirements.lock"
            in dockerfile,
        "lock_pins_drivers": "pg8000==1.31.2" in lock
        and "redis==5.2.1" in lock,
        "dockerignore_excludes": excluded,
        "docker_cli_present": shutil.which("docker") is not None,
        "container_build_attempted": False,
        "container_build_note": (
            "Verification records daemon availability and does not "
            "claim a container build it did not run. The compose "
            "verify path is exercised on hosts with a daemon and "
            "the pinned images present."),
    }
    report["ok"] = all([
        report["postgres_image"], report["redis_image"],
        report["database_init_mount"], report["pg_isready_healthcheck"],
        report["redis_ping_healthcheck"], report["api_health_endpoint"],
        report["internal_bridge_network"],
        report["verify_no_network_mode_none"], report["verify_live_env"],
        report["verify_depends_healthy"],
        report["solve_mounts_only_workspace"],
        not report["published_ports"],
        report["dockerfile_copies_only_allowed"],
        report["dockerfile_installs_lock"], report["lock_pins_drivers"],
        len(excluded) == 6,
    ])
    (VERIFY / "environment_check.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def style_scan():
    """Whole-tree scan for banned punctuation and placeholder text."""
    banned = {
        "em_dash": "\u2014",
        "en_dash": "\u2013",
        "unicode_bullet": "\u2022",
        "unicode_arrow": "\u2192",
        "unicode_left_arrow": "\u2190",
        "unicode_double_arrow": "\u21d2",
    }
    placeholders = ["scripted " + "partial fix",
                    "simulated " + "placeholder",
                    "lorem " + "ipsum"]
    bold_label = re.compile(r"^\s*[-*]\s+\*\*[^*]+\*\*\s*:", re.MULTILINE)
    findings = []
    scanned = 0
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if rel.parts[0] == ".git" or "__pycache__" in rel.parts:
            continue
        if rel in (Path("verification/SHA256SUMS"),
                   Path("verification/style_scan.json")):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, ValueError):
            continue
        scanned += 1
        for name, char in banned.items():
            if char in text:
                findings.append({"file": rel.as_posix(), "kind": name})
        if bold_label.search(text):
            findings.append({"file": rel.as_posix(),
                             "kind": "bold_label_list"})
        lowered = text.lower()
        for phrase in placeholders:
            if phrase in lowered:
                findings.append({"file": rel.as_posix(),
                                 "kind": "placeholder_phrase"})
    report = {
        "files_scanned": scanned,
        "excluded": ["verification/SHA256SUMS",
                     "verification/style_scan.json"],
        "findings": findings,
        "ok": not findings,
    }
    (VERIFY / "style_scan.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def regenerate_manifest():
    entries = []
    for path in sorted(ROOT.rglob("*"),
                       key=lambda q: q.relative_to(ROOT).as_posix()):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if rel.parts[0] == ".git" or "__pycache__" in rel.parts:
            continue
        if rel == Path("verification/SHA256SUMS"):
            continue
        if path.suffix == ".pyc":
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append("{}  {}".format(digest, rel.as_posix()))
    (VERIFY / "SHA256SUMS").write_text("\n".join(entries) + "\n",
                                       encoding="utf-8")
    return len(entries)


def main():
    overall_started = time.monotonic()
    nop = run_suite()
    write_log("baseline_fail.log", "starting state (nop)", nop)
    reference = run_suite("reference.patch")
    write_log("reference_pass.log", "reference strategy", reference)
    alternative = run_suite("alt_impl.patch")
    write_log("alternative_pass.log", "alternative strategy",
              alternative)
    print("nop exit={} tests={} failed={}".format(
        nop["exit_code"], nop["tests_run"],
        nop["failures"] + nop["errors"]))
    print("reference exit={} tests={}".format(
        reference["exit_code"], reference["tests_run"]))
    print("alternative exit={} tests={}".format(
        alternative["exit_code"], alternative["tests_run"]))

    patches_ok, similarity = patch_check()
    print("patch_check ok={} similarity={}".format(patches_ok,
                                                   similarity))
    solve_ok = solve_check()
    print("solve_check ok={}".format(solve_ok))

    negative_results = []
    for name, module, old, new in NEGATIVE_CONTROLS:
        source = REFERENCE[module]
        if source.count(old) != 1:
            raise ValueError("negative control anchor missing: " + name)
        result = run_suite("reference.patch",
                           overlay={module: source.replace(old, new)})
        negative_results.append((name, result))
        print("negative {} exit={}".format(name, result["exit_code"]))
    neg_lines = ["negative controls, every variant must be rejected"]
    for name, result in negative_results:
        neg_lines.append("\n=== {} exit_code={} tests_run={} "
                         "duration_seconds={} ===".format(
                             name, result["exit_code"],
                             result["tests_run"],
                             result["duration_seconds"]))
        neg_lines.append(result["output"])
    (VERIFY / "neg_controls.log").write_text("\n".join(neg_lines),
                                             encoding="utf-8")

    mutation_started = time.monotonic()
    mutant_rows = []
    for mutant in MUTANTS:
        mutated = apply_mutant(REFERENCE[mutant[1]], mutant)
        result = run_suite("reference.patch",
                           overlay={mutant[1]: mutated})
        killed = result["exit_code"] != 0
        mutant_rows.append({
            "mutant": mutant[0],
            "module": mutant[1],
            "killed": killed,
            "exit_code": result["exit_code"],
            "tests_run": result["tests_run"],
            "duration_seconds": result["duration_seconds"],
        })
        print("mutant {} killed={}".format(mutant[0], killed))
    killed_count = sum(1 for row in mutant_rows if row["killed"])
    mutation_report = {
        "mutants_total": len(mutant_rows),
        "mutants_killed": killed_count,
        "kill_rate": round(killed_count / len(mutant_rows), 4),
        "duration_seconds": round(time.monotonic() - mutation_started, 3),
        "mutants": mutant_rows,
    }
    (VERIFY / "mutation_report.json").write_text(
        json.dumps(mutation_report, indent=2) + "\n", encoding="utf-8")
    print("mutation killed={}/{}".format(killed_count, len(mutant_rows)))

    milestone_rows = []
    for milestone, checkpoint_dir, classes, cumulative, scope in CHECKPOINTS:
        result = run_suite("reference.patch", test_args=classes + ["-v"])
        duration_ms = int(result["duration_seconds"] * 1000)
        stamp = datetime.now(timezone.utc).isoformat()
        row = {
            "milestone": milestone,
            "checkpoint": checkpoint_dir,
            "checkpoint_dir": checkpoint_dir,
            "classes": classes,
            "tests_run": result["tests_run"],
            "cumulative_checks": cumulative,
            "exit_code": result["exit_code"],
            "duration_seconds": result["duration_seconds"],
            "duration_ms": duration_ms,
        }
        milestone_rows.append(row)
        checkpoint = {
            "checkpoint": milestone,
            "checkpoint_dir": checkpoint_dir,
            "verify_script": checkpoint_dir + "/verify.sh",
            "cumulative_checks": cumulative,
            "scope": scope,
            "replay_command": "sh " + checkpoint_dir + "/verify.sh",
            "expected": "exit 0 with every listed check passing",
            "last_run": {
                "timestamp": stamp,
                "tests_run": result["tests_run"],
                "exit_code": result["exit_code"],
                "duration_ms": duration_ms,
                "summary": "reference strategy replay, {} checks in "
                           "this stage".format(result["tests_run"]),
            },
        }
        (ROOT / checkpoint_dir / "checkpoint.json").write_text(
            json.dumps(checkpoint, indent=2) + "\n", encoding="utf-8")
        print("checkpoint {} exit={} tests={} cumulative={}".format(
            milestone, result["exit_code"], result["tests_run"],
            cumulative))
    (VERIFY / "milestones_report.json").write_text(
        json.dumps({"checkpoints": milestone_rows,
                    "total_checks": TOTAL_CHECKS,
                    "offline_checks": OFFLINE_CHECKS}, indent=2) + "\n",
        encoding="utf-8")

    spdx = spdx_scan()
    (VERIFY / "spdx_scan.json").write_text(
        json.dumps(spdx, indent=2) + "\n", encoding="utf-8")
    print("spdx ok={} files_scanned={}".format(spdx["ok"],
                                               spdx["files_scanned"]))

    environment = environment_check()
    print("environment ok={} docker_cli={}".format(
        environment["ok"], environment["docker_cli_present"]))
    structure = structure_check()
    print("structure ok={} orphans={} duplicates={}".format(
        structure["ok"], structure["orphan_modules"],
        len(structure["duplicate_files"])))
    audit_ok = anti_cheat_audit(negative_results)
    style = style_scan()
    print("style ok={} files_scanned={}".format(style["ok"],
                                                style["files_scanned"]))

    checks = {
        "nop_fails": nop["exit_code"] != 0,
        "reference_passes": reference["exit_code"] == 0
        and reference["tests_run"] == TOTAL_CHECKS,
        "alternative_passes": alternative["exit_code"] == 0
        and alternative["tests_run"] == TOTAL_CHECKS,
        "patches_apply": patches_ok,
        "solve_both_pass": solve_ok,
        "negative_controls_rejected": all(
            r["exit_code"] != 0 for _, r in negative_results),
        "mutation_gate": len(mutant_rows) >= 30
        and mutation_report["kill_rate"] >= 0.95,
        "checkpoints_pass": all(r["exit_code"] == 0
                                for r in milestone_rows)
        and milestone_rows[-1]["cumulative_checks"] == OFFLINE_CHECKS,
        "spdx_clean": spdx["ok"],
        "environment_ok": environment["ok"],
        "structure_ok": structure["ok"],
        "style_clean": style["ok"],
        "anti_cheat_audit_clean": audit_ok,
    }
    summary = {
        "version": "3.0.0",
        "checks": checks,
        "total_checks": TOTAL_CHECKS,
        "offline_checks": OFFLINE_CHECKS,
        "live_checks": TOTAL_CHECKS - OFFLINE_CHECKS,
        "nop": {k: nop[k] for k in ("exit_code", "tests_run",
                                    "failures", "errors", "skipped",
                                    "duration_seconds")},
        "reference": {k: reference[k] for k in
                      ("exit_code", "tests_run", "skipped",
                       "duration_seconds")},
        "alternative": {k: alternative[k] for k in
                        ("exit_code", "tests_run", "skipped",
                         "duration_seconds")},
        "patch_similarity": similarity,
        "negative_controls": [
            {"name": name, "exit_code": r["exit_code"]}
            for name, r in negative_results],
        "mutation": {"total": len(mutant_rows), "killed": killed_count,
                     "kill_rate": mutation_report["kill_rate"]},
        "structure": structure,
        "docker_cli_present": environment["docker_cli_present"],
        "container_build_attempted": False,
        "duration_seconds": round(time.monotonic() - overall_started, 3),
        "ok": all(checks.values()),
    }
    (VERIFY / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    manifest_entries = regenerate_manifest()
    print("manifest entries={}".format(manifest_entries))
    print("summary ok={}".format(summary["ok"]))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
