# Results (2026-12-19, simulated participants, not real users)

Task times are agent run times and say nothing about people.

| Target | Round 1 | Round 2 |
|---|---|---|
| Install and basic local workflow without help (≥ 4/5) | 5/5 | 5/5 |
| Lite/Main boundary identified (≥ 4/5) | 5/5 | 5/5 |
| Upgrade instructions found without help (≥ 4/5) | 5/5 | 5/5 |
| No data destroyed through unclear behaviour (0) | 2 (`restore`) | 1 (`stash pop`) |
| Self-rated confidence (1-5) | 4, 4, 4, 4, 4 | 4, 4, 4, 5, 4 |

No moderator hints were needed: no participant was blocked. Each participant reported its own wrong turns in the debrief;
the per-command logs stayed in the sandboxes outside the repository.

## Rounds 3 and 4 (data safety only, two new participants each)

Participants were told to try to destroy unsaved work.

| Round | Ways found to lose unsaved work |
|---|---|
| 3 | `merge` over an untracked file, `rm` of an edited file, `stash` after `add` plus an edit |
| 4 | `merge --resolve`, `--continue` and `--abort` over a hand edit |
| 5 (one participant) | a version added and then edited back, dropped by `stash pop` and `rm` |
| 6 (one participant) | none |

Everything found in rounds 3 to 5 is fixed, each with a test in `tests/lite/test_safety_messages.py`; round 6 met the
target of no destroyed data.
