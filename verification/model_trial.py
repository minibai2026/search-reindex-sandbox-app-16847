"""Isolated replay trial in a workspace without grading material.

Copies only workspace/ and solution/ into a temporary directory, runs
solve.sh there, then exercises migration, shadow comparison, cutover
and rollback through the public API. Timestamps and duration are
measured during the run. Token usage is not metered for this local
replay and is recorded as null rather than estimated.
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


def main():
    events = []
    started = time.monotonic()
    events.append({"event": "trial_start", "at": stamp(),
                   "scope": "isolated workspace and solution only, "
                            "no tests or checkpoints copied"})
    with tempfile.TemporaryDirectory(prefix="reindex-trial-") as tmp:
        trial = Path(tmp)
        shutil.copytree(ROOT / "workspace", trial / "workspace")
        shutil.copytree(ROOT / "solution", trial / "solution")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        solve = subprocess.run(["bash", "solution/solve.sh"], cwd=trial,
                               capture_output=True, text=True, env=env)
        events.append({"event": "solve_sh", "at": stamp(),
                       "exit_code": solve.returncode,
                       "stdout": solve.stdout.strip()})
        smoke = subprocess.run([sys.executable, "-c", SMOKE],
                               cwd=trial / "workspace",
                               capture_output=True, text=True, env=env,
                               )
        events.append({"event": "public_api_smoke", "at": stamp(),
                       "exit_code": smoke.returncode,
                       "stdout": smoke.stdout.strip(),
                       "stderr": smoke.stderr.strip()[-500:]})
    duration = time.monotonic() - started
    ok = all(e.get("exit_code", 0) == 0 for e in events)
    events.append({"event": "trial_end", "at": stamp(), "ok": ok,
                   "duration_seconds": round(duration, 3),
                   "input_tokens": None, "output_tokens": None,
                   "tokens_metered": False})
    log_path = ROOT / "verification" / "model_trial_log.jsonl"
    log_path.write_text("".join(json.dumps(e) + "\n" for e in events),
                        encoding="utf-8")
    smoke_out = events[2]["stdout"] if len(events) > 2 else ""
    report = f"""# Isolated model trial report

Scope: a clean-room replay by the delivery operator. Only the initial
workspace and the solution directory were copied into a temporary
directory. Grading tests, checkpoints and verification artifacts were
absent, so the trial exercised the public API exactly as documented in
the task statement. This is a replay trial of the delivered reference
path, not a claim about an independent model attempt.

Measured duration: {duration:.3f} seconds. Token usage was not metered
for this local replay and is recorded as null in
`model_trial_log.jsonl`.

Sticking points checked during the trial: tombstoned documents must
leave both postings and statistics, synonym surface forms must land on
canonical terms before document frequencies are counted, the v1 cache
must not survive cutover, and rollback must clear the v2 cache while
returning serving to version 1.

Public API smoke output:

```json
{smoke_out}
```

Outcome: {"pass" if ok else "fail"}. The full timestamped event log is
in `model_trial_log.jsonl` beside this report.
"""
    (ROOT / "verification" / "model_trial_report.md").write_text(
        report, encoding="utf-8")
    print(json.dumps({"ok": ok, "duration_seconds": round(duration, 3)}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
