# Isolated Blind Model Trial Report

## Protocol

This trial ran an independent external AI model (`gpt-6.3-astra` via OpenAI Codex CLI `--json`) inside a physically isolated clean-room workspace containing only the starter source tree and task environment. Hidden tests, solutions, checkpoints, and audit files were absent during every model turn and were never shown or applied to the trial workspace.

## Measured Results

| Step | Stage | Model | Input / Output Tokens (API Metered) | Wall Time | Outcome |
| ---: | :--- | :--- | :--- | ---: | :--- |
| 1 | blind_model_attempt_M1 | gpt-6.3-astra | 20200 / 2397 | 52.017 s | edited 2 file(s) |
| 2 | blind_model_attempt_M2 | gpt-6.3-astra | 20493 / 3096 | 66.07 s | edited 2 file(s) |
| 3 | blind_model_attempt_M3 | gpt-6.3-astra | 19894 / 2364 | 51.424 s | edited 0 file(s) |
| 4 | blind_model_attempt_M4 | gpt-6.3-astra | 18082 / 3425 | 72.758 s | edited 0 file(s) |
| 5 | blind_model_live_grading | gpt-6.3-astra (cumulative clean-room diff) | 0 / 0 | 30.362 s | exit 1; Ran 51 tests in 0.574s | FAILED (failures=20, errors=1) |

## Calibration Summary

- Total API-metered tokens consumed: `78669` input tokens, `11282` output tokens.
- Distinct files modified autonomously by the blind model: `4` (`workspace/app/bm25_ranker.py, workspace/app/dual_indexer.py, workspace/app/inverted_index_v1.py, workspace/app/inverted_index_v2.py`).
- Complete unified diff preserved in `verification/model_trial_diff.patch` (`21626` bytes), verified clean with `git apply --check`.
- Final blind model live grading outcome: `exit 1` (`exit 1; Ran 51 tests in 0.574s | FAILED (failures=20, errors=1)`).
