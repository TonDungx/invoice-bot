# Progress

| Part | State |
|---|---|
| 1. Demo portals and 50 sample invoices | done |
| 2. Selenium bot: retries, screenshot and HTML on failure, skips files it has | done |
| 3. Simulated portal faults (`CHAOS=1`), at most 2 in 12 requests | done |
| 4. Extraction: `qwen2.5:7b` for text, `qwen2.5vl:3b` for scans | done |
| 5. Accuracy measurement | done, see README |
| 6. Review screen and CSV | done |
| Docker Compose, one command from sign-in to CSV | done, run from empty volumes on 2026-12-23: 50 files, 36 ready, 14 in needs_review (all 5 wrong totals and all 10 scans) |
| Review round 1 (2 serious, 6 medium, 7 small findings) | fixed, and every code fix has a test that fails on the old code. Two stay open by design and are in README, Limits: planted text in fields other than amounts and tax ID, and approving two spellings of one invoice number |
| Review round 2 (2 medium, 5 small findings) | fixed, and every code fix has a test that fails on the old code. Still open, see README, Limits: a tax ID label the code does not know sends a correct invoice to review |

Left for the owner: the split-screen video for the portfolio.

Commands: see README. Measure again with `python -m eval.run`.
