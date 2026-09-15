**Rubric item 2 — new / innovative aspects.**

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

One mark, and the easiest to lose, because "innovative" invites a feature list. Each
claim below is a *design* position, tied to a named section and a named step of the
demo in [`08-gui-demo.md`](08-gui-demo.md). The claim that carries the mark is the
first one.

## The seven claims

### Claim 1 — `INSUFFICIENT_EVIDENCE` as a first-class verdict (`§14.2`)

Most integration projects collapse "the source said no" and "the source said nothing"
into one empty join. Setu keeps them apart, and the separation is what prevents a
network timeout from becoming a fine. A stopped insurance wrapper on
`FIXTURE_CLEAN_INSURED` (`ZZ0AAA0001`) yields `INSUFFICIENT_EVIDENCE`, not
`UNINSURED`. **Demo step 9.** This is the course's own standing question (`C§1.4`)
answered in code rather than in a viva.

### Claim 2 — evidence-carrying integration (`§15`)

Every attribute that reaches the GUI carries source, mapping rule and transform chain,
so a citizen contesting an enforcement notice can be shown exactly which registry said
what, and when. Hover or focus the Make field on a Vehicle 360: it names `rto`,
`registration`, `MR-004`. **Demo step 5.**

### Claim 3 — fusion that refuses to hide disagreement (`§13.3`)

Contested attributes are rendered as contested. The system decides what to display and
declines to decide what to believe. `FIXTURE_OVERLAPPING_POLICIES` (`ZZ0AAA0010`) is
`INSURED` and still shows both live policies. **Demo step 7.**

### Claim 4 — a matcher with a review gate, and a published error rate (`§8.3`, `§19.4`)

The correspondence set is a reviewed, versioned artifact. Against a 60-pair gold set
labelled before any score existed:

```
precision  1.000
recall     0.667
```

Re-run: `uv run python -m src.match.report`. The matcher **rejects** the three `H13`
status false friends; a matcher that never says no has not been demonstrated.
**Demo step 2**, on the `/review` screen.

### Claim 5 — failure as a designed state (`§16`, `§19.2`)

Completeness is computed and displayed. Sources that were pruned and sources that
failed are distinguished on the primary screen, not buried in a log. `C§2.8`'s fourth
question is usually answered by a timeout; here it is answered by a contract.
**Demo step 9** (and the source strip on every 360).

### Claim 6 — predicate inversion for pushdown (`§10.2`)

Because `canon_vrn` is invertible per source descriptor, the mediator pushes a
canonical predicate into five different source-side literals instead of fetching
relations and filtering locally. One plate becomes `ZZ 0A AA 0001`, `ZZ0AAA0001`,
`ZZ-0A-AA-0001`, `zz0aaa0001`. **Demo step 4**, on the `/trace` screen.

### Claim 7 — a three-tier answer to rubric item 6 (`§10`, `§17`, `§18`)

Federation for decisions, incremental materialization for the dashboard, STP for
action — with an explicit, defended boundary between them. The 360 view never reads
the dashboard counts file. **Demo step 4** (federation), **demo step 6** (STP file),
**demo step 10** (dashboard).

Item 6's "or" is not an or here. The three clauses are the three tiers of one design.
