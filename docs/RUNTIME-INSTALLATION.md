# Runtime installation evidence

This bounded installation slice complements the runtime lifecycle API.
Discovery and planning do not execute installation scripts, package managers,
elevation, browser launches, updates or downloads. Explicit download and OS
handoff are separate consent-bound operations described below. The published legacy helpers are unchanged
apart from recognising a user-local macOS app bundle in the existing location
enumerator. No public dependency or release changes are made.

```python
from modelito.runtime import RuntimeManager

runtime = RuntimeManager(endpoint="http://127.0.0.1:11434", application_id="my-app")
evidence = runtime.inspect_installation()
if evidence.status == "not_found":
    plan = runtime.plan_installation()
    # Present plan.instructions_url, plan.download_url and instructions.
    # The user completes the official OS workflow explicitly.
    # Then inspect again; opening a URL is not installation.
elif evidence.status == "candidate_found":
    verified = runtime.verify_installation(expected_executable=evidence.executable)
```

Inspection is filesystem-only and distinguishes a candidate, no candidate
in the checked locations, inaccessible/unknown state and an unsupported
target. It never launches the GUI binary. The discovery scope is absolute PATH entries in order and the existing common
platform locations, not an exhaustive filesystem scan. Relative or empty PATH
entries and current-directory candidates are not selected; a rejected early
entry does not hide later absolute entries. The legacy public lookup is unchanged.
A custom location should be placed on PATH. The explicit verification
operation rechecks the selected path, executes its CLI version command
once and accepts only a uniquely reported client version with a successful
exit. It does not use the server's version as a client version. The subprocess
uses a temporary non-listening numeric loopback origin and a minimal
environment, with no ambient remote endpoint, proxy or API keys. A newly
created disposable home and temporary directory satisfy Ollama's native
startup requirements without reading or writing the user's usual home or
model store. The directory is cleaned on normal exit and subprocess failure;
this is not an OS sandbox for an untrusted executable. The
timeout bounds the ordinary CLI subprocess wait, not arbitrary filesystem
stalls or hostile child descendants. This does not verify signatures,
binary authenticity, install receipt, compatibility, or model readiness.

Plans are scoped to direct local HTTP loopback origins on macOS, Windows
and Linux. No local operation is proposed for remote, proxied or unsupported
targets. The official user-mediated routes were checked on 4 December 2026:
[macOS](https://docs.ollama.com/macos),
[Windows](https://docs.ollama.com/windows), [Linux](https://docs.ollama.com/linux).
The [upstream version handler](https://github.com/ollama/ollama/blob/main/cmd/cmd.go)
separates the client and server version when they differ. Older outputs
that do not identify the client are conservatively unverified.

The plan's status is awaiting_user, not success. macOS may request
permission for the CLI link; Windows normally installs per user; Linux
system installation may need administrator privileges.

### Verify an explicitly selected distribution and resume

For an exact stable release, the application may explicitly validate a
downloaded official platform asset before the user performs the OS step:

```python
plan = runtime.plan_installation(action="install")  # or "update"
digest = runtime.validate_installation_distribution(
    plan, artifact=absolute_local_artifact, release_version="0.40.18",
)
# Present digest, exact release and OS instructions. User completes the OS step.
candidate = runtime.inspect_installation()
if candidate.status == "candidate_found":
    verified = runtime.resume_installation(
        plan, expected_executable=candidate.executable,
        release_version="0.40.18", user_step_completed=True,
    )
```

The verifier reads the exact tag from the official Ollama GitHub release API
using direct HTTPS without proxies, credentials or redirects. It requires a
stable published release, a unique uploaded platform asset and its published
SHA-256 and size. It then hashes the staged regular file without extracting
or executing it. Supported asset names follow the official
[release assets](https://github.com/ollama/ollama/releases/expanded_assets/v0.40.18):
`Ollama.dmg`, `OllamaSetup.exe` and the Linux amd64/arm64
`.tar.zst` archives. Other asset formats and accelerator-specific packages
are outside this slice. The version above is an example, not a runtime pin.
The operation uses a shared deadline for metadata and hashing, and checks
cancellation between reads; arbitrary filesystem stalls cannot be interrupted.
A digest authenticates observed bytes against the selected repository's
HTTPS metadata, not an OS signature or the identity of subsequently executed
bytes. The user remains responsible for the OS step and OS trust checks.

Resume requires the original matching local plan, explicit user-step
confirmation, selected executable and exact version. A mismatch never
produces verified CLI evidence. Even a match cannot prove the user ran
the previously checked artifact, that an update occurred, or server
readiness. It never starts a service or repeats the installation.

Native installer execution, OS signature validation, interactive resume UI
and BatLLM adoption remain separate work. Fixtures exercise the contract
without invoking an installer or claiming native acceptance.


### Download the exact official installer without executing it

Modelito provides an explicit, consent-bound operation
on the existing `RuntimeManager`. It complements the previously implemented
official SHA-256/size verifier and exact-version user-step resume. It does
**not** execute or install software and does not automatically choose a
release, architecture, size budget, destination or provider.

```python
plan = runtime.plan_installation(action="install")
# BatLLM presents the selected exact release, size ceiling, destination
# and download consent. These values come from the application and user.
verified_sha256 = runtime.download_installation_distribution(
    plan, destination=absolute_unused_official_asset_path,
    release_version=exact_stable_release, max_bytes=explicit_ceiling,
    confirmed=True, timeout=3600, cancellation=token,
    on_progress=lambda received, total: show_progress(received, total),
)
# The result is a staged distribution, not an installation.
# A separate OS-trust/user-mediated step and exact-version resume still follow.
```

The asset filename must be exactly the expected platform asset (for example
`Ollama.dmg`, `OllamaSetup.exe` or the supported Linux amd64/arm64
`.tar.zst`). The parent directory must exist and be an absolute, non-aliased
path; the target must not exist. The operation verifies the exact published
release's GitHub metadata and digest, refuses a distribution larger than the
user-confirmed bound, then downloads with one deadline, explicit progress and
cancellation. Ambient proxies, credentials, HTTP downgrades and redirects to
hosts outside an explicit GitHub HTTPS allowlist are prohibited. A changed
GitHub asset delivery host must be reviewed rather than silently followed.

Data is written to a unique private partial file in the target directory.
A complete transfer must match the published byte count and SHA-256. The
flushed staging file is independently read back through its held descriptor,
under the same deadline, and must match the digest and unchanged descriptor
identity before exclusive hard-link publication. Cancellation and deadline
are checked again immediately before starting publication; once the filesystem
operation begins, subsequent cancellation cannot promise to undo it. The operation also checks
the published size, identity and observed modification time. These checks
detect ordinary staging corruption, not arbitrary concurrent modification by
another process running as the same user; validation before a later use remains
necessary. Publication cannot overwrite an existing user file. After publication, the
temporary name is checked again against the created file's identity before
removal. An observed replacement, missing name or failed removal is reported
as a distribution change; uncertain cleanup is not retried and the published
target is preserved for explicit reinspection. This check is not an atomic
compare-and-unlink operation and does not eliminate a concurrent namespace
race between inspection and removal. The routine uses no installer shell, package manager, elevation,
browser or user preference mutation. Running it on an application-controlled
thread is necessary for a responsive user interface. Application callbacks
remain ordinary synchronous Python callbacks and cannot be pre-empted by a
network deadline.

**Unverified:** execution of Windows/macOS interactive installers,
Authenticode/Gatekeeper handling by the final user, Linux system setup and
privilege requests, updates preserving state, distribution portability and
the complete no-technical-knowledge onboarding experience. Those remain
native/application acceptance gates, rather than being inferred from a
successful file transfer or a synthetic HTTP fixture.


### User-mediated native installer handoff

Modelito provides a separate, explicit
`RuntimeManager.handoff_installation_distribution()` method after verified
download or validation. This operation is optional. It never runs during
ordinary import, discovery, CI or user-interface startup.

```python
plan = runtime.plan_installation(action="install")
# User explicitly approves opening this exact, already staged OS installer.
pending = runtime.handoff_installation_distribution(
    plan, artifact=absolute_verified_asset_path,
    release_version=exact_stable_release, confirmed=True,
    timeout=180, cancellation=token,
)
assert pending.status == "awaiting_user"
# The application waits for the actual user to finish the OS workflow.
# Only then may it call resume_installation with the explicitly selected
# executable path and verify the exact installed client version.
```

A Windows handoff first validates official release metadata and the exact
staged SHA-256. It then opens the file through the existing native local NTFS
namespace traversal, retaining all ancestor handles without delete sharing and
the file handle with read sharing only. It rejects reparse traversal, hard
links, competing write handles and unsupported volumes. The native volume-GUID
path is hashed, checked by system PowerShell Authenticode and hashed again.
Direct process creation with both volume-GUID and global-device names failed
on the hosted Windows VM (WinError 87). Modelito uses the explicit DOS
application path only to create one suspended child, then compares the kernel's
native image name exactly to the pinned file's native name before resuming its
initial thread. Rejected or cancelled children are terminated only through
the newly returned process handle and their exit must be observed. The handles
remain held throughout. The launch environment is scrubbed of provider credentials and does not use
an asynchronous shell or automatic elevation. If acquisition or native
creation fails, the caller must use the official manual instructions; no
path-based fallback or retry occurs. The process creation result is not
installation, ownership or readiness. These guards address ordinary concurrent
filesystem replacement, not a compromised OS or process.

On macOS, LaunchServices accepts a pathname asynchronously and cannot bind
the later-opened bytes to the verified object. Until an equivalent binding is
demonstrated, `handoff_installation_distribution` explicitly refuses that
operation with `installer_handoff_unbound`. Verified DMG acquisition,
manual user-mediated installation and same-plan exact-version resume remain
available. Linux archives likewise require the official manual instructions.
No actual installer or elevation is invoked in CI. Native NTFS sharing tests
attempt writes, replacement and parent rename; the disposable public Windows
distribution job additionally verifies the real signed asset under the production
guard and separately exercises image creation using a copied system command
with a fixed immediate exit. None is interactive installation acceptance.

This operation does not stop or replace any running Ollama service and
does not change installed model weights, application state, file
permissions or runtime preferences. Actual native interactive
installer/update, provider-distribution signatures and clean-platform
first-run/upgrade acceptance remain release gates. The installer
handoff is never used as an inference or service-readiness signal.

### Native official-distribution acquisition acceptance

The isolated Linux hosted workflow exercises the installed candidate wheel's
public download and validation methods against the exact official v0.40.18
amd64 archive (1,648,243,083 bytes), not a substitute curl transfer. It
requires consent and byte-ceiling refusal, actual cancellation after receiving
bytes with an empty staging directory, strictly increasing progress through the
full transfer, the independently pinned SHA-256, refusal to overwrite the
staged asset, and separate public validation before the existing native runtime
acceptance harness. The standard public hosted runner is disposable and never
performs system installation or accesses an existing user's model store. This
candidate does not establish actual interactive installation, upgrade, or
clean-machine application acceptance. Exact-head CI results must be checked
before treating the new acquisition path as native evidence.

### Native install and upgrade acceptance

`scripts/check_native_ollama_install_upgrade.py` tests verified official
0.40.18 and 0.40.19 releases in a disposable environment. It checks the
installed CLI version, serves with the installed binary, and verifies the
same named model and digest after the upgrade. The hosted Windows test runs
the Authenticode-verified native unattended installer. The Linux and macOS
tests use private prefixes with the native archive or signed app bundle.
The [hosted matrix](https://github.com/krahd/modelito/actions/runs/47975818355)
passed on Linux x86_64, macOS arm64 and Windows x64. Interactive installation
and clean-machine GUI onboarding still require separate acceptance.

The Intel macOS follow-up selects a standard disposable `macos-15-intel`
runner and requires the shell and installed Python architecture to match the
explicit selection. The revised harness uses the installed wheel's public
consent-bound distribution downloader and a separate public revalidation of
both exact release assets before mounting or executing either. It compares
pinned SHA-256 and byte counts, requires complete monotonic transfer progress
and checks that no partial staging files remain. No alternate download source
or retry is used. The previously accepted three-platform install/upgrade
results refer to the preceding harness. [Native Intel job 147468494079](https://github.com/krahd/modelito/actions/runs/48063820232/job/147468494079)
passed both public acquisitions, native signatures, Gatekeeper, exact CLI/server
versions, typed inference and identical model digest across upgrade. All eight
applicable PR checks passed, and #92 merged at the identical tested tree. No automatic macOS handoff, GUI,
physical hardware or installed-client update is inferred.

On an Apple M1 Max, both private app installs passed signature, Gatekeeper,
exact CLI/server version and typed inference checks. The pre-existing
application and model store were outside the test directory. The macOS
handoff remains manual. A local test of `hdiutil attach` against an inherited
descriptor for a synthetic disk image failed with `Bad file descriptor`.

The Windows public-acquisition follow-up reuses this same harness to exercise
the actual installed wheel on a disposable public hosted x64 runner. It
additionally requires consent and byte-ceiling refusal, actual cancellation
after partial receipt with an empty staging directory, a separate explicit
full transfer, overwrite refusal, and independent digest revalidation before
the existing guarded Authenticode check. The benign process-identity probe
remains separate. The official installer is never executed, and this does
not establish an interactive Windows installation or update.

### Native Linux ARM64 candidate

The public distribution selector also supports Linux ARM64. The native
install/upgrade harness now explicitly distinguishes Linux `aarch64` from
`x86_64` and refuses other Linux architectures before acquisition. Its
branch-scoped public hosted job selects `ubuntu-24.04-arm` only. The
[0.40.18](https://api.github.com/repos/ollama/ollama/releases/tags/v0.40.18)
and [0.40.19](https://api.github.com/repos/ollama/ollama/releases/tags/v0.40.19)
official metadata independently pin `ollama-linux-arm64.tar.zst` for each
release (1,704,011,634 and 1,705,316,386 bytes respectively). The same
public acquisition and independent revalidation, private prefix,
exact-version resume, native inference and model-store continuity checks
apply. No system installer, root access, or clean-machine GUI acceptance is
claimed. Exact-head native and ordinary CI results are required.
