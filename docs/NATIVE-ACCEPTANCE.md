# Native Ollama candidate acceptance

`scripts/check_native_ollama.py` exercises the installed strict typed candidate
against an **existing local Ollama service and an explicitly selected installed
model**. The canonical entry point is the gated self-hosted
`Integration — Ollama` workflow. Hosted pull-request tests exercise the runner
with a disposable HTTP fixture; that is not native acceptance.

The self-hosted workflow requires `OLLAMA_MODEL` as a repository variable.
`OLLAMA_ACCEPTANCE_ENDPOINT` may select a different numeric HTTP loopback origin
with an explicit port; the default is `http://127.0.0.1:11434`.
`OLLAMA_ACCEPTANCE_DIGEST` optionally binds the run to the exact expected model
manifest digest. No installer, download, upgrade, process start/stop, unload or
delete runs. The selected model is explicitly warmed with the runtime facade's
documented 30-minute keep-alive, followed by five bounded typed generation calls. The
workflow also sets `--check-legacy`, which adds two legacy strict HTTP
calls at the same validated numeric loopback endpoint and selected model.
After preparation, a separate read-only running-model snapshot must identify
the selected local model, with its installed digest matched where reported.
Runtime version and installed inventory are rechecked after preparation and
each typed or legacy generation/closure, before another generation can occur.
A changed runtime or remote model fails the run. These observations do not
provide atomic model identity or authenticate the service. The older
standalone integration smoke is not run separately by this workflow, so it
cannot select a different endpoint from ambient `OLLAMA_HOST`/`OLLAMA_PORT`.
All requests in the acceptance process are fenced to that exact origin: ambient
proxies and redirects are disabled, including for legacy inference. This scoped
transport boundary does not change ordinary library behaviour.
Known remote/cloud inventory aliases are refused before preparation or inference.

The same repository-native entry point is available in an authorised existing
development or installed-candidate environment:

```bash
python scripts/check_native_ollama.py \
  --endpoint http://127.0.0.1:11434 \
  --model EXACT_INSTALLED_TAG \
  --allow-inference \
  --output-json /existing/evidence/native-ollama.json
```

The explicit permission flag is mandatory. An unavailable service, absent or
changed selected model, transport error, incomplete answer or missing terminal
outcome produces a nonzero exit, never a successful skip. The evidence file must
be new and writable before any request. Each operation has a finite timeout
(`--timeout`, default 120 seconds); this is not a single deadline for the whole
multi-operation acceptance run. `--num-predict` defaults to 256 and can be raised
explicitly up to 8,192 for models whose reasoning uses that budget. Acceptance
does not assume deterministic wording or equal samples across independent calls.

## Evidence and scope

The JSON records the imported Modelito version and a digest of its actual Python
source, platform/Python identity, reported runtime version, installed model
identity/digest, preparation, the running-model observation, four chat/generate synchronous/streamed outcomes,
and client closure after a real provisional event. It verifies exact answer and
separate exposed reasoning against each call's captured native frames, terminal
completion, usage fidelity and streamed assembly. Capture is transient: generated
text, raw frames and provider exception messages are not written to the report.
Optional legacy smoke evidence records only whether nonempty sync and streamed
answers were observed. Reasoning absence is recorded honestly; a non-reasoning model cannot establish
empirical acceptance of returned reasoning.

Closure records that no verified response was published and that local closure
completed promptly. It does not establish server-side cancellation or a stalled
read; adversarial transport fixtures remain separate evidence. Read-only local
resource observations are included. An optional absolute `--model-store` path is
caller-supplied, not evidence that this service actually uses that store.

Passing this scope does **not** establish installer/update, model download,
managed process lifecycle, native GUI/gameplay, serving-store identity, hosted
provider or public release acceptance. Those gates retain their existing owners.
Bind a retained workflow artifact to its exact commit/run and tested package;
do not treat this document or a fixture report as a native run.


## Disposable public hosted Linux acceptance candidate

The explicitly gated `Native Ollama — isolated public hosted Linux` workflow
is a separate real-runtime acceptance path on standard GitHub-hosted Ubuntu.
It is not a self-hosted run and never uses the user's machine. Ordinary PRs
do not run it; the dedicated same-repository test branch or an affirmative
manual input selects it. The repository must remain public so the standard
runner is free; there are no paid services, credentials, or artifact uploads.

It uses the exact official v0.40.18 amd64 release archive (default), or the
ARM64 archive on the separately selected standard hosted ARM64 candidate
branch. Both shell and Python architecture must agree with the selected
runner before acquisition; the ARM64 candidate uses the #94-verified
1,704,011,634-byte asset with SHA-256
`63f01dae3b65641866991e75e2aecb7aed8a4041f4c2c3c7d92862c5a47ebed6`.
ARM64 full lifecycle/download/removal acceptance requires its own native job;
the earlier ARM64 install/upgrade result alone does not establish it.
The harness uses the published SHA-256,
and the official qwen3:0.6b tag (manifest digest prefix 7df6b6e09427).
The staged file is verified using the installation facade before extracting
into a fresh private directory, without sudo or installer scripts. The
actual installed CLI version is checked. A real local managed process,
private model store, explicitly cancelled pull, independently restarted
owned process, explicit complete pull, actual manifest digest, and existing
typed/legacy native inference runner are exercised. For this exact runtime
release, the authoritative named tag is under
`manifests-v2/ollama.com/library/qwen3/0.6b`, with a content-addressed
`blobs/sha256-<digest>` target or copy. The old `manifests` tree may
contain a different downgrade anchor. The acceptance check verifies the
v2 tag's exact relationship to the same-store blob and its full reported
SHA-256, without falling back to the legacy anchor. This follows the
upstream [manifest paths](https://github.com/ollama/ollama/blob/v0.40.18/manifest/paths.go)
and [manifest storage](https://github.com/ollama/ollama/blob/v0.40.18/manifest/manifest.go).
It is an isolated-store observation, not atomic model identity. The test-owned process
handle is captured only for bounded cleanup, never to infer exclusive
authority for ordinary callers. The regular library stop must preserve
the established service. The follow-up candidate additionally exercises native
running-target and stale-digest deletion refusal, explicit unload preserving the
installed manifest, and confirmed deletion with empty running/installed inventory
and absence of the exact named v2 manifest. These operations are confined to the
same verified disposable store, not the user's store; no reclaimed-byte claim.

This is Linux archive-install and isolated CPU runtime evidence only.
System-wide installers, OS signatures, updates, macOS/Windows, real desktop
first-run, paid Responses, and public release authorisation remain separate.
The report is printed to the run log; no model, executable or generated
answer text is uploaded.


## Disposable public hosted macOS acceptance

The separately gated `Native Ollama — isolated public hosted macOS`
workflow reuses the existing native harness on standard public
`macos-15-intel` or `macos-15` runners. Manual dispatch selects one
architecture explicitly (Intel by default); the dedicated arm64 branch
selects Apple Silicon. Both shell architecture and native Python architecture
must match the selected runner; mismatch fails before staging or execution.
Linux uses a separate workflow and never accepts a macOS selection. It uses the exact official v0.40.18
[DMG](https://github.com/ollama/ollama/releases/expanded_assets/v0.40.18),
whose pinned SHA-256 is
`78880366c6ecc18891bf32eb6dd7d132938aaf55fa8bc9007503701ad6d7d1ed`.
The public runtime facade verifies the file against official metadata before
a read-only mount; the app is copied to a fresh private directory and the
image is detached. Both app and CLI must pass strict codesign verification
and the enabled Gatekeeper must affirmatively accept the application before
CLI execution. The CLI resides at the documented
`Ollama.app/Contents/Resources/ollama` path. No GUI launch, system-wide
installation, system PATH change, trust-policy change or sudo is used.
The initial Intel job (146418481079) passed DMG digest, signatures and enabled
Gatekeeper acceptance but timed out on the isolated 15-second CLI version
probe before runtime startup. The follow-up permits 60 seconds for the single
macOS cold-start probe; the Linux limit remains 15 seconds. No retry, fallback,
trust-policy change, version relaxation or inferred acceptance is permitted.
Timeout evidence records only the bounded budget and failure classification.
The same explicit resume, private model store, cancelled/complete pull,
typed/legacy inference, inventory and removal checks follow. Any unavailable
OS trust or process ownership evidence fails closed. The [exact Intel job
146441098086](https://github.com/krahd/modelito/actions/runs/47762829835/job/146441098086)
passed the entire sequence, including the cold CLI probe, four typed routes,
legacy inference, model removal and owned-child exits. PR #74 is integrated
at `9719a07989885b151db3a0fb9fe51131b3eb915d`; seven ordinary PR jobs passed.
[Real Apple Silicon job 146468176598](https://github.com/krahd/modelito/actions/runs/47771304320/job/146468176598)
passed the same entire sequence on native arm64 Python; #75 merged at
`c93e6a481ff417278679bdfe923cb9c0dd3eaf3b` with exact changed-blob parity
and seven ordinary PR jobs passed. Neither VM establishes physical hardware, GUI first-run or upgrade
acceptance.
Fixture regressions exercise the command sequence and refusals, not macOS
itself. Standard public hosted runners are free; no secrets or artefact
uploads are used.


## Disposable public hosted Windows distribution candidate

The separately gated standard public Windows x64 workflow downloads only the
[official v0.40.18 OllamaSetup.exe](https://github.com/ollama/ollama/releases/expanded_assets/v0.40.18)
with pinned SHA-256 `ad2bb47aa969b21cf8dd81b2d9f9a6d5030270ed242ef55087118c37c510acc2`.
The exact installed Modelito wheel verifies the staged artifact against release
metadata; Windows PowerShell Get-AuthenticodeSignature must report Valid with a
signer certificate. A second hash binds the result to the original bytes. No
installer is executed and no trust setting changes. This verifies only the
staged installer and OS signature acceptance, not SmartScreen, interactive
installation, installed CLI provenance, upgrade or Windows runtime ownership.
The exact native and ordinary CI must pass; fixture results alone are not acceptance.

 
[Exact Windows distribution job 146499353172](https://github.com/krahd/modelito/actions/runs/47780898296/job/146499353172)
passed pinned installer digest and native Authenticode. Seven ordinary PR jobs
passed; #76 merged with identical tested Git tree.

## Disposable public hosted Windows standalone runtime candidate

The separate Windows x64 workflow explicitly selects the official standalone
v0.40.18 `ollama-windows-amd64.zip` (SHA-256 `ca97292ac1e9acc77fcf473bb2741fa6acd12e3798f261b419680068b7cc4c16`).
The existing official release metadata helper and pinned hash bind the bytes;
strict member validation and exclusive extraction precede native CLI signature
and same-plan exact version verification. The same native inference, download,
store and removal harness historically called the internal Windows
private-lifecycle candidate in PRs #77–79. The new unreleased public-routing
candidate replaces those private calls with explicit RuntimeManager
start/inspection/stop, preserving identical process identity, ACL/receipt
and foreign-owner requirements. Public stop remains an assessment and
never signals an established process. Only captured test-owned direct
Popen handles are eligible for harness teardown; no general descendant
or established-service shutdown authority, SmartScreen, interactive
installation or upgrade is claimed. The new public route requires its
own exact-head native execution and normal CI before integration.


[Actual Windows native job 146534431855](https://github.com/krahd/modelito/actions/runs/47791451836/job/146534431855)
passed the above sequence with Ollama 0.40.18 and qwen3:0.6b. All seven applicable
ordinary PR jobs passed; #77 merged with identical tested tree. The next
Windows-only candidate extends the same harness with real same-endpoint
attachment without launch, foreign-owner preservation, dead foreign receipt
refusal, same-app restart with new receipt and observed already-stopped status.
The test terminates only its own captured direct children; no public shutdown
authority or descendant cleanup is claimed. Exact-head native and ordinary CI
remain required.


[Native Windows restart job 146577727718](https://github.com/krahd/modelito/actions/runs/47804192847/job/146577727718)
passed the five restart observations and captured direct-child exits. PR #78
merged with the identical tested tree. The next Windows-only candidate uses
real startup cancellation immediately after actual spawn and immediately after
actual receipt publication. A passing observation requires cancellation,
production cleanup of the captured direct child, receipt absence and a refused
connection before the test fallback can run. This is not a descendant-cleanup
or public shutdown-authority claim; exact-head native and ordinary CI remain
required.
