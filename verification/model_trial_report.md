# Isolated model trial report

Scope: a clean-room replay by the delivery operator. Only the initial
workspace and the solution directory were copied into temporary
directories, once per repair strategy. Grading tests, checkpoints and
verification artifacts were absent, so the trial exercised the public
API exactly as documented in the task statement. This is a replay
trial of the delivered strategies, not a claim about an independent
model attempt.

Measured duration: 0.307 seconds. Token usage was not metered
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
{"live_documents": 452, "recommendations": 5, "serving_after_cutover": 2, "serving_after_rollback": 1, "shadow_ok": true, "shadow_queries": 120, "top_hit": 229}
```

Outcome: pass. The full timestamped event log is
in `model_trial_log.jsonl` beside this report.
