# Isolated model trial report

Scope: a clean-room replay by the delivery operator. Only the initial
workspace and the solution directory were copied into a temporary
directory. Grading tests, checkpoints and verification artifacts were
absent, so the trial exercised the public API exactly as documented in
the task statement. This is a replay trial of the delivered reference
path, not a claim about an independent model attempt.

Measured duration: 0.135 seconds. Token usage was not metered
for this local replay and is recorded as null in
`model_trial_log.jsonl`.

Sticking points checked during the trial: tombstoned documents must
leave both postings and statistics, synonym surface forms must land on
canonical terms before document frequencies are counted, the v1 cache
must not survive cutover, and rollback must clear the v2 cache while
returning serving to version 1.

Public API smoke output:

```json
{"live_documents": 452, "recommendations": 5, "serving_after_cutover": 2, "serving_after_rollback": 1, "shadow_ok": true, "shadow_queries": 120, "top_hit": 100}
```

Outcome: pass. The full timestamped event log is
in `model_trial_log.jsonl` beside this report.
