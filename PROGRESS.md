# Progress

| Part | State |
|---|---|
| 1. Demo portals and 50 sample invoices | done |
| 2. Selenium bot: retries, screenshot and HTML on failure, skips files it has | done |
| 3. Simulated portal faults (`CHAOS=1`) | done |
| 4. Extraction: `qwen2.5:7b` for text, `qwen2.5vl:3b` for scans | done |
| 5. Accuracy measurement | done, see README |
| 6. Review screen and CSV | done |
| Docker Compose, one command from sign-in to CSV | done, run for real on 2026-12-22: 50 files, all 5 wrong totals in needs_review |

Left for the owner: the split-screen video for the portfolio (SPEC section 10).

Commands: see README. Measure again with `python -m eval.run`.
