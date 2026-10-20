# Verification guide

Use a disposable development installation for destructive provisioning tests. The full
suite can replace the five synthetic stores and their Docker resources. Preserve any
existing edits, audits, images, source keys and main review/rule state before running it
against an installation that matters; never treat reseeding as an upgrade or a backup.

## Automated gates

From the repository root, after installing the development environment and owned SQL
engines as documented in [README](../README.md):

```sh
uv run pytest
uv run ruff check .
uv run mypy src
```

All three commands must exit zero. Complete recorded Part B results are published in
[the final local verification report](part-b/rehearsal-results.md) and its linked
machine receipts, with tested revision, sample scope and limitations. Counts in a
historical receipt describe that revision rather than a required future test count.
Run Docker lifecycle scripts sequentially and finish them before pytest: the source
teardown tests assert that unrelated containers and volumes survive unchanged.

Documentation-only checks can run without starting the application services:

```sh
uv run pytest tests/docs/test_report.py
```

## Deployment and service health

Follow the [current Docker setup](../README.md#four-laptop-demo--windows-linux-or-macos-with-docker)
or [native hosting guide](distributed-hosting.md). For native services:

```sh
bin/setu status
```

Each owned service should report healthy with its expected engine. On Compose hosts,
use `docker compose -f compose.demo.yaml ps`. Each registry keeps its own store and
wrapper; main reaches sources only over HTTP. A private network address is not proof
of wrapper reachability: verify the relevant wrapper health and attach result.

## Product behaviors to reproduce

Use [the Part B walkthrough](part-b/rehearsal.md) for exact synthetic values, forms
and source-owned commands:

1. Run typed, stored-image and uploaded-image input. Keep raw OCR and manual correction
   separate; inspect scores, alternatives, source coverage and provenance.
2. Insert, modify and delete through a reviewed GUI form and the owning source's direct
   command. Both matching directions and cleansing must observe committed current data.
3. Preview a supported correction, Apply explicitly, inspect its audit, then Undo.
   A later direct edit must cause a stale Save/Undo conflict rather than be overwritten.
4. Publish a constrained RDR exception only after cornerstone regression succeeds.
   Publication changes knowledge, not the source row; Apply is a separate action.
5. Stop one source and refresh: missing evidence remains incomplete/no response.
   A bootstrapped Vehicle 360 shows Insufficient evidence where appropriate and no
   case is filed from silence. Restore the source without reattaching it.
6. Restart without deleting volumes and inspect retained rows, cases, images, audits,
   rules and configured source keys. Check both themes and visible keyboard focus.

## Reproducible evidence

The [benchmark](part-b/benchmark.md) documents the frozen method/configuration and
held-out metrics. The [deployment report](part-b/demo.md) and [final verification
report](part-b/rehearsal-results.md) separate local container results from untested
physical network/OS conditions. Synthetic image fixtures, benchmark data and verification
tools are shipped so those results can be reproduced from the repository.

Local tests do not certify a particular Wi-Fi network, firewall or host architecture.
MoRTH's document replacement and later audit append remain separate operations; an
unaudited change has no automatic Undo. OCR and unsupported cleansing cases remain
explicitly fallible, and approximate matches never establish identity or file cases.
