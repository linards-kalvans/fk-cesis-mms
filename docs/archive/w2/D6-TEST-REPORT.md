# W2 D6 independent test report

**PASS on candidate `7e8cf09b6dc639cde80b6632b85907f311749c06`.** The full repository suite passed **4,305 tests** with zero failures, errors or skips. Separate final acceptance passed all 18 criteria and the supplemental date-boundary check. Code and security re-reviews both passed.

The lead ran the independent test commands after the designated test agent's shell tool returned `Permission denied: shell` on the earlier candidate. The runner created and removed a disposable PostgreSQL 18 container and used real headless Chromium with `W2_STRICT_ACCEPTANCE=1`. Every command below exited 0.

| Command | Observed result |
|---|---|
| `uv run ruff check .` | All checks passed |
| `uv run --python 3.14 python manage.py makemigrations --check --dry-run` | No changes detected |
| `uv run --python 3.14 python manage.py check` | System check found no issues |
| `uv run --python 3.14 pytest -q .` | 4,305 passed, zero failures, errors or skips |

See [VERDICT.md](VERDICT.md) for the frozen acceptance commands and observed results. D5 evidence remains available at `ae668e0:VERDICT.md` and `ae668e0:TEST-REPORT.md`.

Harness task logs under `tasks/w2-d6-register-exports/logs/`:

- Independent suite: `independent-test-gates-20261215-190901.log`
- Final acceptance: `accept-20261215-190904.log`
- Code re-review: `review-followup-20261215-191038.log`
- Security re-review: `security-followup-20261215-190845.log`
