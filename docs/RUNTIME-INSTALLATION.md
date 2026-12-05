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
environment, with no ambient remote endpoint, proxy or API keys. The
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
system installation may need administrator privileges. Native installer
execution, signature validation, interactive resume UI, automatic update
support and BatLLM adoption remain separate work. Fixtures exercise the
contract without invoking an installer or claiming native acceptance.
