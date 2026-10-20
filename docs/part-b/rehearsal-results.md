# Final-main local rehearsal results

Local rehearsal is in progress. Physical four-laptop acceptance is pending.
The [cold team runbook](rehearsal.md) and [per-laptop cards](laptops/yash.md)
are ready to follow; command/runtime completion receipts are published here as they finish.

Verified before the cutoff: all 30 five-source GUI-form/direct mutation cells passed
in both directions, equal-count edits and same-size MoRTH JSON changed current snapshots,
and all baselines were restored. All five sources passed current cleansing/TF-IDF,
stale Save and direct-edit Undo conflict checks. Insurance outage/recovery passed.
Frozen validation/selection/test/dense reproduction is identical excluding timings;
45 focused GUI tests passed in 23.98 seconds (two existing warnings).

The GUI correction-layout defect has a captured failing 590-pixel document at a
390-pixel viewport. Its small grid fix and final rendered regression are being finished.
No matcher setting was changed. The [machine receipt](rehearsal/results.json) contains
completed checks; missing entries are not claims of completion. Original native backup
is protected privately at `/tmp/setu-0073-private` and will be restored after the full gate.
