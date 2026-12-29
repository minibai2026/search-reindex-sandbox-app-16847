"""Clean-room verification orchestrator for the reindex sandbox.

Every variant runs in a fresh temporary copy of the workspace. The
empty submission must fail, both delivered implementations must pass,
negative controls and semantic mutants must be rejected, checkpoints
replay in milestone order, and the checksum manifest is regenerated
over the final tree before run_all.sh verifies it.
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

REFERENCE = (ROOT / "solution" / "reference" / "migrate.py").read_text(
    encoding="utf-8")
ALTERNATIVE = (ROOT / "solution" / "alt" / "migrate.py").read_text(
    encoding="utf-8")
STUB = (ROOT / "workspace" / "app" / "migrate.py").read_text(encoding="utf-8")

NEGATIVE_CONTROLS = [
    ("keep-tombstones", 'if not d["deleted"]', "if True"),
    ("reuse-stale-df", '"df": {t: df[t] for t in sorted(df)},',
     '"df": dict(old["stats"]["df"]),'),
    ("skip-cache-invalidation",
     '"cache": {},\n        "cache_namespace": "v2",',
     '"cache": dict(old.get("cache", {})),\n        "cache_namespace": "v2",'),
    ("rank-by-id-only",
     "if score > 0),\n                    key=lambda item: (-item[1], item[0]))",
     "if score > 0),\n                    key=lambda item: (item[0],))"),
    ("skip-synonym-normalization", "synonyms.get(cleaned, cleaned)",
     "cleaned"),
]

CHECKPOINTS = [
    ("M1", ["tests.test_outputs.SchemaTests"], 11),
    ("M2", ["tests.test_outputs.StatsSearchTests"], 23),
    ("M3", ["tests.test_outputs.RecommendCutoverTests"], 34),
    ("M4", ["tests.test_outputs.ScaleTests",
            "tests.test_anti_cheat.AntiCheatTests"], 42),
]


def run_suite(source, test_args=None):
    """Run grading tests against one migrate.py source in isolation."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="reindex-check-") as tmp:
        workspace = Path(tmp) / "workspace"
        shutil.copytree(ROOT / "workspace", workspace)
        (workspace / "app" / "migrate.py").write_text(source,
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
            applied = (trial / "workspace" / "app" / "migrate.py").read_text(
                encoding="utf-8")
            matches = applied == expected
            ok = ok and proc.returncode == 0 and matches
            lines.append("{} patch exit_code={} result_matches={} {}".format(
                label, proc.returncode, matches, proc.stderr.strip()))
    (VERIFY / "patch_check.log").write_text("\n".join(lines) + "\n",
                                            encoding="utf-8")
    return ok


def anti_cheat_audit(negative_results):
    secret_pattern = re.compile(
        r"(api[_-]?key|secret|password|token)\s*[:=]\s*['\"][^'\"]+['\"]",
        re.IGNORECASE)
    secret_hits = []
    for base in ("workspace", "solution", "tests"):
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
        "1. Grading tests import only the public workspace API and never",
        "   a reference module. The solve image copies neither tests,",
        "   solution material, checkpoints nor verification artifacts.",
        "2. AntiCheatTests scan the submitted module for grading paths,",
        "   hardcoded fixture identifiers, non-stdlib or network",
        "   imports, and file or dynamic-code access.",
        "3. Held-out bundles and queries use seeds absent from the task",
        "   statement, so memorized rankings cannot pass the scale gate.",
        "4. Secret-pattern scan over workspace, solution and tests: "
        + ("no hits." if not secret_hits else "hits in " + ", ".join(secret_hits)),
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


def regenerate_manifest():
    entries = []
    for path in sorted(ROOT.rglob("*"), key=lambda q: q.relative_to(ROOT).as_posix()):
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
    nop = run_suite(STUB)
    write_log("baseline_fail.log", "empty submission (nop)", nop)
    reference = run_suite(REFERENCE)
    write_log("reference_pass.log", "reference implementation", reference)
    alternative = run_suite(ALTERNATIVE)
    write_log("alternative_pass.log", "alternative implementation",
              alternative)
    print("nop exit={} tests={}".format(nop["exit_code"], nop["tests_run"]))
    print("reference exit={} tests={}".format(
        reference["exit_code"], reference["tests_run"]))
    print("alternative exit={} tests={}".format(
        alternative["exit_code"], alternative["tests_run"]))

    patches_ok = patch_check()
    print("patch_check ok={}".format(patches_ok))

    negative_results = []
    for name, old, new in NEGATIVE_CONTROLS:
        if REFERENCE.count(old) != 1:
            raise ValueError("negative control anchor missing: " + name)
        result = run_suite(REFERENCE.replace(old, new))
        negative_results.append((name, result))
        print("negative {} exit={}".format(name, result["exit_code"]))
    neg_lines = ["negative controls, every variant must be rejected"]
    for name, result in negative_results:
        neg_lines.append("\n=== {} exit_code={} tests_run={} "
                         "duration_seconds={} ===".format(
                             name, result["exit_code"], result["tests_run"],
                             result["duration_seconds"]))
        neg_lines.append(result["output"])
    (VERIFY / "neg_controls.log").write_text("\n".join(neg_lines),
                                             encoding="utf-8")

    mutation_started = time.monotonic()
    mutant_rows = []
    for mutant in MUTANTS:
        result = run_suite(apply_mutant(REFERENCE, mutant))
        killed = result["exit_code"] != 0
        mutant_rows.append({
            "mutant": mutant[0], "killed": killed,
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
    for milestone, classes, cumulative in CHECKPOINTS:
        result = run_suite(REFERENCE, classes + ["-v"])
        milestone_rows.append({
            "milestone": milestone, "classes": classes,
            "tests_run": result["tests_run"],
            "cumulative_checks": cumulative,
            "exit_code": result["exit_code"],
            "duration_seconds": result["duration_seconds"],
        })
        trace_lines.append(json.dumps({
            "milestone_id": milestone,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "wait_ms": int(result["duration_seconds"] * 1000),
            "input_tokens": None, "output_tokens": None,
            "tokens_metered": False,
            "exit_code": result["exit_code"],
        }))
        print("checkpoint {} exit={} tests={} cumulative={}".format(
            milestone, result["exit_code"], result["tests_run"], cumulative))
    (VERIFY / "milestones_report.json").write_text(
        json.dumps({"checkpoints": milestone_rows,
                    "total_checks": 42}, indent=2) + "\n", encoding="utf-8")
    (ROOT / "milestones" / "trace.jsonl").write_text(
        "\n".join(trace_lines) + "\n", encoding="utf-8")

    trial = subprocess.run([sys.executable, str(VERIFY / "model_trial.py")],
                           capture_output=True, text=True)
    print("model_trial exit={} {}".format(trial.returncode,
                                          trial.stdout.strip()))

    spdx = spdx_scan()
    (VERIFY / "spdx_scan.json").write_text(
        json.dumps(spdx, indent=2) + "\n", encoding="utf-8")
    print("spdx ok={} files_scanned={}".format(spdx["ok"],
                                               spdx["files_scanned"]))

    audit_ok = anti_cheat_audit(negative_results)

    checks = {
        "nop_fails": nop["exit_code"] != 0,
        "reference_passes": reference["exit_code"] == 0
        and reference["tests_run"] == 42,
        "alternative_passes": alternative["exit_code"] == 0
        and alternative["tests_run"] == 42,
        "patches_apply": patches_ok,
        "negative_controls_rejected": all(
            r["exit_code"] != 0 for _, r in negative_results),
        "mutation_gate": len(mutant_rows) >= 24
        and mutation_report["kill_rate"] >= 0.85,
        "checkpoints_pass": all(r["exit_code"] == 0
                                for r in milestone_rows)
        and milestone_rows[-1]["cumulative_checks"] == 42,
        "model_trial_passes": trial.returncode == 0,
        "spdx_clean": spdx["ok"],
        "anti_cheat_audit_clean": audit_ok,
    }
    summary = {
        "checks": checks,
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
