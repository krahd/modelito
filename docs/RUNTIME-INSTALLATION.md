# Runtime installation evidence candidate

This bounded installation slice complements the runtime lifecycle API. It
does not execute installation scripts, package managers, elevation, browser
launches, updates or downloads. The published legacy helpers are unchanged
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
