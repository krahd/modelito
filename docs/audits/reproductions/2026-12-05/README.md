# Pinned consolidation-audit reproductions

These are repository-native evidence for the [5 December audit](../../CONSOLIDATION-2026-12-05.md).
They describe the defective pinned source, not expected behaviour after repair.
They are separate from the normal `tests` suite and are not release acceptance.
The consumer probe's passing assertions demonstrate the reported behaviours.

Use isolated checkouts of Modelito
`aea074dbefefaaa9d16ede78f03715b067ab265e` and BatLLM
`edcf9ac7f9f60fd840969f54903ede7c20b779a1`, retaining this evidence directory
from the audit commit. The installer comparison additionally requires the
BatLLM baseline `6ec8314017bf94b841c4be1c3d5e3bc2586debd0` and PR #94 head
`8727f018cd023ed17ca1158c984fd7253bc7fdc1` to exist in that checkout's object
database. It reads them with `git show` and does not switch or modify the tree.

The verified environment was Linux/Python 3.12.16. SDK probes used Modelito's
development and optional test dependencies; consumer probes used BatLLM's
requirements and its existing state-isolation/headless fixtures. No provider
credentials are needed. All HTTP destinations are disposable loopback servers.

With `MODELITO_AUDIT_REPO`, `BATLLM_AUDIT_REPO` and `AUDIT_PROBES` set to the
three absolute directories, use the appropriate isolated Python environment:

```bash
PYTHONPATH="$MODELITO_AUDIT_REPO" python "$AUDIT_PROBES/inference_probe.py"
PYTHONPATH="$MODELITO_AUDIT_REPO" python "$AUDIT_PROBES/download_probe.py"

KIVY_WINDOW=mock KIVY_NO_ARGS=1 KIVY_NO_CONSOLELOG=1 \
  PYTHONPATH="$MODELITO_AUDIT_REPO:$BATLLM_AUDIT_REPO/src" \
  python -m pytest -q -s -p tests.conftest "$AUDIT_PROBES/consumer_probe.py"

python "$AUDIT_PROBES/installer_timeout_probe.py" \
  --batllm-checkout "$BATLLM_AUDIT_REPO"
```

| Probe | Evidence |
| --- | --- |
| `inference_probe.py` | Valid fixed-length/chunked controls; short Content-Length and missing chunk terminator; trailing error; synchronous/stream comparison; low-priority falsey image-field observation |
| `download_probe.py` | Valid controls; both broken framing variants; trailing provider error; pre-existing matching inventory |
| `consumer_probe.py` | Actual config load/download flow, malformed typed endpoints with direct-upstream controls, New Game selection gap and history-cap observation |
| `installer_timeout_probe.py` | Synthetic archive through the actual smoke wrapper at three revisions; exact helper comparison; bounded, test-owned shell/child cleanup |

The installer probe is Linux-only and uses temporary subreaper status to reap
its own fixture children after their shell exits. Its fallback signalling checks
the per-probe nonce before acting. It runs no real installer, pip, model or
service operation. Output includes disposable PIDs/nonces rather than user data.

Valid SDK framing controls should complete. At the pinned defective revision,
both broken framing variants and trailing errors also produce stream/pull
completion, while synchronous inference rejects malformed bodies. Consumer
output records the exact confirmed/requested destinations; eight assertions
pass. The installer wrapper returns near 0.5 seconds, staging is absent before
the child writes at two seconds, and all three children are reaped with exit 0.

When repairing a finding, convert its probe into a focused regression asserting
rejection or verified cleanup. Do not keep an assertion of defective behaviour
in the ordinary regression suite or weaken the contract to satisfy this snapshot.
