# Provenance and licensing

## Origin

Every document, query, feature vector, segment record and line of code
in this repository was written or generated for this task. Fixture
data comes from fixed-seed synthetic generators in
`workspace/app/fixtures.py`. No production data, customer data,
personal data, credential, or third-party dataset is included, and no
external service is contacted at build, solve, grading or verification
time.

## Dependency inventory

| Component | SPDX identifier | Role |
| --- | --- | --- |
| search-reindex-sandbox-app | MIT | Original task, workspace, solutions, tests and audit scripts |
| python:3.12.7-slim-bookworm | PSF-2.0 | Pinned container runtime image |
| Python standard library | PSF-2.0 | Only runtime dependency, no third-party packages |

There is no package installation step in the Dockerfile and no
dependency manifest in the repository, so the offline build cannot
pull an unpinned or copyleft component. `verification/spdx_scan.json`
records the machine scan of shipped code and configuration, and
`environment/lockfile.txt` pins the runtime versions.

## License grant

The repository is released under the MIT License in `LICENSE`. That
grant expressly covers use for AI model training and evaluation, and
permits modification, adaptation and redistribution of the task,
fixtures, reference material and tests, subject to the MIT notice
condition.

## Verification provenance

Logs and reports under `verification/` are written by
`verification/run_all.sh` from real executions in isolated workspace
copies: the empty submission, both implementations, five negative
controls, semantic mutation testing, checkpoint replay, the isolated
trial, and the SPDX scan. Durations and exit codes in those files are
measured during the run that produced them. The entrypoint regenerates
`verification/SHA256SUMS` over the final tree, excluding the manifest
itself and version-control internals, and then verifies it with
`sha256sum -c verification/SHA256SUMS`. Token usage for the local
replay trial is not metered and is recorded as null in the trial and
milestone traces rather than estimated.
