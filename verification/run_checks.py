"""Clean-room verification orchestrator for the reindex sandbox.

Every variant runs in a fresh temporary copy of the starting
workspace. The starting state must fail, both repair strategies
must pass through their patches and through solve.sh, negative
controls and semantic mutants must be rejected, checkpoints
replay in milestone order with measured durations, the isolated
trial exercises the public API without grading material, and the
SPDX, environment and style scans run over the final tree before
the checksum manifest is regenerated for run_all.sh to verify.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "verification"
sys.path.insert(0, str(VERIFY))
from mutation_runner import MUTANTS, apply_mutant  # noqa: E402
from spdx_scan import scan as spdx_scan  # noqa: E402

TOTAL_CHECKS = 50


def load_tree(variant):
    """Module sources of one delivered repair strategy."""
    base = ROOT / "solution" / variant / "app"
    return {path.name: path.read_text(encoding="utf-8")
            for path in sorted(base.glob("*.py"))}


REFERENCE = load_tree("reference")
ALTERNATIVE = load_tree("alt")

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
      "tests.test_anti_cheat.AntiCheatTests"], 50,
     "seeded scale, held-out replay, anti-cheating isolation"),
]


def run_suite(overlay, test_args=None):
    """Run grading tests against one workspace overlay in isolation."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="reindex-check-") as tmp:
        workspace = Path(tmp) / "workspace"
        shutil.copytree(ROOT / "workspace", workspace)
        for name, source in overlay.items():
            (workspace / "app" / name).write_text(source,
                                                  encoding="utf-8")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                   SEARCH_APP_DIR=str(workspace))
        args = test_args or ["discover", "-s", "tests", "-v"]
        proc = subprocess.run(
            [sys.executable, "-m", "unittest"] + args,
            cwd=ROOT, capture_output=True, text=True, env=env)
    duration = time.monotonic() - started
    output = proc.stdout + proc.stderr
    match = re.search(r"Ran (\d+) tests?", output)
    return {
        "exit_code": proc.returncode,
        "tests_run": int(match.group(1)) if match else 0,
        "duration_seconds": round(duration, 3),
        "output": output,
    }


def write_log(name, title, result):
    text = ("{}\ncommand: python3 -m unittest discover -s tests -v\n"
            "exit_code: {}\ntests_run: {}\nduration_seconds: {}\n\n{}"
            ).format(title, result["exit_code"], result["tests_run"],
                     result["duration_seconds"], result["output"])
    (VERIFY / name).write_text(text, encoding="utf-8")


def patch_check():
    """Both delivered patches must apply to the untouched workspace."""
    lines = []
    ok = True
    for label, patch, expected in (
            ("reference", "solution/reference.patch", REFERENCE),
            ("alternative", "solution/alt_impl.patch", ALTERNATIVE)):
        with tempfile.TemporaryDirectory(prefix="reindex-patch-") as tmp:
            trial = Path(tmp)
            shutil.copytree(ROOT / "workspace", trial / "workspace")
            proc = subprocess.run(
                ["git", "apply", str(ROOT / patch)], cwd=trial,
                capture_output=True, text=True)
            applied = {
                path.name: path.read_text(encoding="utf-8")
                for path in sorted((trial / "workspace" / "app").glob("*.py"))
            }
            starting = {
                path.name: path.read_text(encoding="utf-8")
                for path in sorted((ROOT / "workspace" / "app").glob("*.py"))
            }
            expected_tree = dict(starting)
            expected_tree.update(expected)
            matches = applied == expected_tree
            ok = ok and proc.returncode == 0 and matches
            lines.append("{} patch exit_code={} result_matches={} {}".format(
                label, proc.returncode, matches, proc.stderr.strip()))
    (VERIFY / "patch_check.log").write_text("\n".join(lines) + "\n",
                                            encoding="utf-8")
    return ok


def solve_check():
    """solve.sh and ALT=1 solve.sh each pass from a clean copy."""
    lines = []
    ok = True
    for label, extra_env in (("reference", {}), ("alternative",
                                                 {"ALT": "1"})):
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="reindex-solve-") as tmp:
            trial = Path(tmp)
            shutil.copytree(ROOT / "workspace", trial / "workspace")
            shutil.copytree(ROOT / "solution", trial / "solution")
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                       **extra_env)
            solve = subprocess.run(["bash", "solution/solve.sh"],
                                   cwd=trial, capture_output=True,
                                   text=True, env=env)
            env["SEARCH_APP_DIR"] = str(trial / "workspace")
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover",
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


def anti_cheat_audit(negative_results):
    secret_pattern = re.compile(
        r"(api[_-]?key|secret|password|token)\s*[:=]\s*['\"][^'\"]+['\"]",
        re.IGNORECASE)
    secret_hits = []
    for base in ("workspace", "solution", "tests", "environment"):
        for path in sorted((ROOT / base).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                text = path.read_text(encoding="utf-8", errors="ignore")
                if secret_pattern.search(text):
                    secret_hits.append(str(path.relative_to(ROOT)))
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    if secret_pattern.search(compose):
        secret_hits.append("docker-compose.yml")
    lines = [
        "# Anti-cheating audit",
        "",
        "Checks executed by verification/run_all.sh in this run:",
        "",
        "1. Grading tests import only the public workspace API and never",
        "   a reference module. The solve image copies neither tests,",
        "   solution material, checkpoints nor verification artifacts,",
        "   and .dockerignore excludes the same material from context.",
        "2. AntiCheatTests scan every workspace module for grading",
        "   paths, hardcoded fixture identifiers, non-stdlib or",
        "   network imports, and file or dynamic-code access.",
        "3. Held-out bundles and queries use seeds absent from the task",
        "   statement, so memorized rankings cannot pass the scale gate.",
        "4. Secret-pattern scan over workspace, solution, tests,",
        "   environment and docker-compose.yml: "
        + ("no hits." if not secret_hits
           else "hits in " + ", ".join(secret_hits)),
        "5. Negative controls rejected by the suite in this run:",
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
    copy_lines = [line.strip() for line in dockerfile.splitlines()
                  if line.startswith("COPY ")]
    allowed_copies = all(
        line in ("COPY instruction.md ./",
                 "COPY workspace/ ./workspace/")
        for line in copy_lines)
    excluded = [name for name in
                ("tests", "solution", "checkpoints", "verification",
                 "milestones", "environment")
                if name in dockerignore.split()]
    report = {
        "postgres_image": "postgres:16-alpine" in compose,
        "redis_image": "redis:7.2-alpine" in compose,
        "database_init_mount":
            "/docker-entrypoint-initdb.d" in compose,
        "redis_config_mount": "redis.conf" in compose,
        "internal_network": "internal: true" in compose,
        "published_ports": bool(re.search(r"^\s+ports:", compose,
                                          re.MULTILINE)),
        "dockerfile_copy_lines": copy_lines,
        "dockerfile_copies_only_starting_code": allowed_copies,
        "dockerignore_excludes": excluded,
        "docker_daemon_available": shutil.which("docker") is not None,
        "container_build_attempted": False,
        "container_build_note": (
            "Verification records daemon availability and does not "
            "claim a container build it did not run. The compose "
            "path is exercised on hosts with a daemon and the "
            "pinned images present."),
    }
    report["ok"] = (
        report["postgres_image"] and report["redis_image"]
        and report["database_init_mount"]
        and report["redis_config_mount"]
        and report["internal_network"]
        and not report["published_ports"]
        and report["dockerfile_copies_only_starting_code"]
        and len(excluded) == 6)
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
        if rel == Path("verification/SHA256SUMS"):
            continue
        if rel == Path("verification/style_scan.json"):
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
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append("{}  {}".format(digest, rel.as_posix()))
    (VERIFY / "SHA256SUMS").write_text("\n".join(entries) + "\n",
                                       encoding="utf-8")
    return len(entries)


def main():
    overall_started = time.monotonic()
    nop = run_suite({})
    write_log("baseline_fail.log", "starting state (nop)", nop)
    reference = run_suite(REFERENCE)
    write_log("reference_pass.log", "reference strategy", reference)
    alternative = run_suite(ALTERNATIVE)
    write_log("alternative_pass.log", "alternative strategy", alternative)
    print("nop exit={} tests={}".format(nop["exit_code"],
                                        nop["tests_run"]))
    print("reference exit={} tests={}".format(
        reference["exit_code"], reference["tests_run"]))
    print("alternative exit={} tests={}".format(
        alternative["exit_code"], alternative["tests_run"]))

    patches_ok = patch_check()
    print("patch_check ok={}".format(patches_ok))
    solve_ok = solve_check()
    print("solve_check ok={}".format(solve_ok))

    negative_results = []
    for name, module, old, new in NEGATIVE_CONTROLS:
        source = REFERENCE[module]
        if source.count(old) != 1:
            raise ValueError("negative control anchor missing: " + name)
        overlay = dict(REFERENCE)
        overlay[module] = source.replace(old, new)
        result = run_suite(overlay)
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
        overlay = dict(REFERENCE)
        overlay[mutant[1]] = apply_mutant(REFERENCE[mutant[1]], mutant)
        result = run_suite(overlay)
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
    trace_lines = []
    for milestone, checkpoint_dir, classes, cumulative, scope in CHECKPOINTS:
        result = run_suite(REFERENCE, classes + ["-v"])
        duration_ms = int(result["duration_seconds"] * 1000)
        stamp = datetime.now(timezone.utc).isoformat()
        row = {
            "milestone": milestone,
            "checkpoint_dir": checkpoint_dir,
            "classes": classes,
            "tests_run": result["tests_run"],
            "cumulative_checks": cumulative,
            "exit_code": result["exit_code"],
            "duration_seconds": result["duration_seconds"],
            "duration_ms": duration_ms,
        }
        milestone_rows.append(row)
        trace_lines.append(json.dumps({
            "milestone_id": milestone,
            "checkpoint_dir": checkpoint_dir,
            "timestamp": stamp,
            "wait_ms": duration_ms,
            "duration_ms": duration_ms,
            "tests_run": result["tests_run"],
            "cumulative_checks": cumulative,
            "input_tokens": 0,
            "output_tokens": 0,
            "tokens_metered": False,
            "exit_code": result["exit_code"],
            "summary": "{} replayed {} checks, cumulative gate {}, "
                       "exit {}".format(milestone, result["tests_run"],
                                        cumulative, result["exit_code"]),
        }))
        checkpoint = {
            "checkpoint": milestone,
            "checkpoint_dir": checkpoint_dir,
            "cumulative_checks": cumulative,
            "scope": scope,
            "replay_command": "python3 -m unittest "
                              + " ".join(classes) + " -v",
            "expected": "exit 0 with every listed check passing",
            "last_run": {
                "timestamp": stamp,
                "tests_run": result["tests_run"],
                "exit_code": result["exit_code"],
                "duration_ms": duration_ms,
                "wait_ms": duration_ms,
                "input_tokens": 0,
                "output_tokens": 0,
                "tokens_metered": False,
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
                    "total_checks": TOTAL_CHECKS}, indent=2) + "\n",
        encoding="utf-8")
    (ROOT / "milestones" / "trace.jsonl").write_text(
        "\n".join(trace_lines) + "\n", encoding="utf-8")

    trial = subprocess.run([sys.executable,
                            str(VERIFY / "model_trial.py")],
                           capture_output=True, text=True)
    print("model_trial exit={} {}".format(trial.returncode,
                                          trial.stdout.strip()))

    spdx = spdx_scan()
    (VERIFY / "spdx_scan.json").write_text(
        json.dumps(spdx, indent=2) + "\n", encoding="utf-8")
    print("spdx ok={} files_scanned={}".format(spdx["ok"],
                                               spdx["files_scanned"]))

    environment = environment_check()
    print("environment ok={} docker_daemon={}".format(
        environment["ok"], environment["docker_daemon_available"]))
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
        "mutation_gate": len(mutant_rows) >= 28
        and mutation_report["kill_rate"] >= 0.88,
        "checkpoints_pass": all(r["exit_code"] == 0
                                for r in milestone_rows)
        and milestone_rows[-1]["cumulative_checks"] == TOTAL_CHECKS,
        "model_trial_passes": trial.returncode == 0,
        "spdx_clean": spdx["ok"],
        "environment_ok": environment["ok"],
        "style_clean": style["ok"],
        "anti_cheat_audit_clean": audit_ok,
    }
    summary = {
        "checks": checks,
        "total_checks": TOTAL_CHECKS,
        "nop": {k: nop[k] for k in ("exit_code", "tests_run",
                                    "duration_seconds")},
        "reference": {k: reference[k] for k in
                      ("exit_code", "tests_run", "duration_seconds")},
        "alternative": {k: alternative[k] for k in
                        ("exit_code", "tests_run", "duration_seconds")},
        "negative_controls": [
            {"name": name, "exit_code": r["exit_code"]}
            for name, r in negative_results],
        "mutation": {"total": len(mutant_rows), "killed": killed_count,
                     "kill_rate": mutation_report["kill_rate"]},
        "docker_daemon_available": environment["docker_daemon_available"],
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
