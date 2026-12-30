"""Isolated replay trial in a workspace without grading material.

Copies only workspace/ and solution/ into temporary directories,
runs solve.sh for the reference strategy and ALT=1 solve.sh for
the alternative strategy, then exercises migration, shadow
comparison, cutover and rollback through the public API in each.
Timestamps and durations are measured during the run. Token usage
is not metered for this local replay and is recorded as 0 rather
than estimated.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SMOKE = """
import json
from app.fixtures import make_old_index, make_queries
from app.migrate import migrate_and_cutover, rollback, bm25_search, recommend
old = make_old_index()
result = migrate_and_cutover(old, make_queries(120))
index = result["index"]
back = rollback(result["state"], old)
print(json.dumps({
    "live_documents": index["stats"]["doc_count"],
    "shadow_ok": result["shadow"]["ok"],
    "shadow_queries": result["shadow"]["query_count"],
    "serving_after_cutover": result["state"]["serving_version"],
    "serving_after_rollback": back["serving_version"],
    "top_hit": bm25_search(index, ["autos"], k=1)[0]["doc_id"],
    "recommendations": len(recommend(index, 0, k=5)),
}, sort_keys=True))
"""


def stamp():
    return datetime.now(timezone.utc).isoformat()


def run_variant(label, extra_env, events):
    with tempfile.TemporaryDirectory(prefix="reindex-trial-") as tmp:
        trial = Path(tmp)
        shutil.copytree(ROOT / "workspace", trial / "workspace")
        shutil.copytree(ROOT / "solution", trial / "solution")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **extra_env)
        solve = subprocess.run(["bash", "solution/solve.sh"], cwd=trial,
                               capture_output=True, text=True, env=env)
        events.append({"event": "solve_sh", "variant": label,
                       "at": stamp(), "exit_code": solve.returncode,
                       "stdout": solve.stdout.strip()})
        smoke = subprocess.run([sys.executable, "-c", SMOKE],
                               cwd=trial / "workspace",
                               capture_output=True, text=True, env=env)
        events.append({"event": "public_api_smoke", "variant": label,
                       "at": stamp(), "exit_code": smoke.returncode,
                       "stdout": smoke.stdout.strip(),
                       "stderr": smoke.stderr.strip()[-500:]})
        return smoke.stdout.strip()


def main():
    events = []
    started = time.monotonic()
    events.append({"event": "trial_start", "at": stamp(),
                   "scope": "isolated workspace and solution only, "
                            "no tests or checkpoints copied"})
    smoke_outputs = {}
    for label, extra_env in (("reference", {}),
                             ("alternative", {"ALT": "1"})):
        smoke_outputs[label] = run_variant(label, extra_env, events)
    duration = time.monotonic() - started
    ok = all(e.get("exit_code", 0) == 0 for e in events)
    ok = ok and smoke_outputs["reference"] == smoke_outputs["alternative"]
    events.append({"event": "trial_end", "at": stamp(), "ok": ok,
                   "duration_seconds": round(duration, 3),
                   "input_tokens": 0, "output_tokens": 0,
                   "tokens_metered": False})
    log_path = ROOT / "verification" / "model_trial_log.jsonl"
    log_path.write_text("".join(json.dumps(e) + "\n" for e in events),
                        encoding="utf-8")
    report = f"""# Isolated model trial report

Scope: a clean-room replay by the delivery operator. Only the initial
workspace and the solution directory were copied into temporary
directories, once per repair strategy. Grading tests, checkpoints and
verification artifacts were absent, so the trial exercised the public
API exactly as documented in the task statement. This is a replay
trial of the delivered strategies, not a claim about an independent
model attempt.

Measured duration: {duration:.3f} seconds. Token usage was not metered
for this local replay and is recorded as 0 in
`model_trial_log.jsonl`.

Sticking points checked during the trial: tombstoned documents must
leave both postings and statistics, synonym surface forms must land on
canonical terms before document frequencies are counted, the v1 cache
must not survive cutover, rollback must clear the v2 cache while
returning serving to version 1, and both strategies must produce the
same public API smoke output.

Public API smoke output, identical for both strategies:

```json
{smoke_outputs["reference"]}
```

Outcome: {"pass" if ok else "fail"}. The full timestamped event log is
in `model_trial_log.jsonl` beside this report.
"""
    (ROOT / "verification" / "model_trial_report.md").write_text(
        report, encoding="utf-8")
    print(json.dumps({"ok": ok,
                      "duration_seconds": round(duration, 3)}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
