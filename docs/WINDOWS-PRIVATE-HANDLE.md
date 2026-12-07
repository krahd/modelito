# Windows private-object evidence (unreleased native lifecycle)

The unreleased source now routes explicitly requested RuntimeManager Windows
lifecycle operations through the existing protected private-root, child, lock
and receipt implementation. Read-only inspection does not create state;
explicit start may create a private root and launch one verified local Ollama
child. Conservative stop never signals established services. All operations
fail closed if identity, ownership, NTFS capabilities or private ACL evidence
cannot be established, without POSIX chmod fallback. No third-party or
mandatory dependency is introduced. Actual native process, attachment,
restart and startup-cancellation evidence is recorded in Modelito PRs #77–79;
the public path has a separate candidate acceptance gate. This does not
approve distribution, native first-run installation or exclusive shutdown.

The accepted ACL shape is intentionally narrow: a disk object on NTFS with
persistent ACL support, an owner equal to the current process user's SID,
a non-null protected DACL, and exactly one explicit ordinary full-access ACE
for that SID. Reparse points, multiply-linked files, other grants, inherited
or conditional ACEs, unknown security evidence and impersonated threads fail
closed. The evidence includes the volume serial and object index. It neither
opens nor closes the caller's handle, repairs permissions, claims that
privileged administrators cannot access state, nor establishes a safe path
namespace or exclusive use.

The relative-child implementation exclusively creates or opens
one restricted name below an already-held, verified parent directory handle.
Creation supplies an explicit protected owner-only descriptor; opening uses
native single-component relative resolution with final reparse processing
disabled. Returned objects and the parent are rechecked by handle. No path
normalisation, ACL repair, overwrite, or automatic cleanup of an unverified
created object occurs. The caller must hold the parent throughout; the child
handle is closed on context exit. These operations do not establish a trusted
root-path opener or protect against a privileged or same-user attacker.

The separate lock candidate attempts a non-waiting exclusive byte-range lock
on byte zero of an existing dedicated private sentinel, including an empty
file. It opens the sentinel relative to the verified parent, rechecks the
object after acquisition, and unlocks and closes on context exit, including
exceptions. Contention is explicit. The default never creates a sentinel;
explicit `initialize=True` uses native FILE_OPEN_IF on a single relative name,
with a private descriptor applied only to new objects. No existing file is
truncated, replaced, repaired or removed. The same verified handle remains
open through locking, and initialization refuses nonempty files without
writing to them. All participants must use the same persistent sentinel. Lock handles request
read/write access without DELETE and do not share deletion, allowing concurrent
opens without permitting replacement of the held sentinel.
This is not exclusive service ownership or protection against mapped-file
access or nonparticipants. Native fixtures test competing handles and a
separate process, exception cleanup and unsafe/missing sentinels.

The separate internal receipt-publication candidate accepts bounded, already
schema-validated bytes and a restricted JSON filename under the held private
parent. The caller must hold the dedicated interprocess lock. It exclusively
creates a random private temporary file, writes and flushes the exact bytes,
checks size and identities, then renames the open source handle in its current
directory with replacement disabled. Existing targets (including case aliases)
are preserved. Failed operations can leave private temporary files; no
pathname-based cleanup or uncertain destination deletion occurs. This is atomic
publication to an absent name, not replacement/retirement of a stale receipt,
a crash-durable directory flush or lifecycle activation.

The internal read candidate opens only an existing receipt under the held
private parent and participating lock, with read-only access and read-only
sharing. It refuses ordinary overlapping writers and deleters, empty or
oversized files, short reads, changing metadata and unsafe identity/ACL
evidence. It returns exact bytes and observed file identity; schema validation
and ownership inference remain separate. Mapped writes and same-user
nonparticipants are outside the guarantee. No missing file is created.

A separate internal retirement candidate reopens one existing receipt with
read and DELETE access, exclusive sharing, and the same private-object checks.
The caller holds the participating lock and supplies the previously validated
exact bytes and file identity. Both must match on the same handle before
native FileDispositionInfo requests deletion on close. No pathname unlink,
replacement, ACL repair or retry occurs. Successful disposition and handle
closure are not independently observed namespace absence; other metadata-only
handles may delay deletion. No process ownership inference or lifecycle
activation follows from retirement. Native disposable-object retirement tests passed in PR #50.

The internal root candidate now accepts a bounded literal absolute drive path,
opens a fixed NTFS volume root (requiring its volume-GUID root identity), and
walks existing ancestors one component at a time with no reparse traversal or
delete sharing. Intermediate directories need not be private and are never
created. The final directory must already have the protected owner-only ACL,
or be explicitly exclusively created with that descriptor. All ancestors
remain held until context exit. Unicode component lengths use UTF-16 bytes.
UNC, device/relative paths, traversal, normalisation aliases, junctions and
missing ancestors fail closed. This does not promise future namespace identity,
protect against privileged or same-user nonparticipants, or establish process
ownership. PR #51 passed all six applicable PR checks, including the four
native root fixtures. The follow-up distinguishes native missing-name evidence
from all other open failures, retaining the existing error code. Explicit
`initialize=True` opens or exclusively creates only the final root component
under the same held parent. A creation collision, sharing violation, broad ACL
or absent intermediate directory cannot trigger fallback or repair. Native
verification of this follow-up is pending. The remaining backend must integrate
the root, lock, read, publication and guarded retirement,
verify all handles and cleanup, and test actual native process lifecycle.
A successful ACL observation is not authorisation for any of these operations.
Existing POSIX paths and Windows capability refusal are unchanged.

Windows CI runs actual disposable NTFS ACL fixtures (including owner-only
positive cases, broad/unprotected ACLs, wrong object kinds and hard links).
These establish object-level evidence only, not native Ollama acceptance.

Primary references reviewed 4 December 2026:
- https://learn.microsoft.com/windows/win32/api/aclapi/nf-aclapi-getsecurityinfo
- https://learn.microsoft.com/windows/win32/secauthz/security-descriptor-control
- https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-getvolumeinformationbyhandlew

Relative-child primary references:
- https://learn.microsoft.com/windows/win32/api/winternl/nf-winternl-ntcreatefile
- https://learn.microsoft.com/windows/win32/api/ntdef/nf-ntdef-initializeobjectattributes
- https://learn.microsoft.com/windows/win32/api/sddl/nf-sddl-convertstringsecuritydescriptortosecuritydescriptorw

Lock primary reference:
- https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-lockfile

Receipt-publication primary reference:
- https://learn.microsoft.com/windows-hardware/drivers/ddi/ntifs/ns-ntifs-_file_rename_information

Receipt-retirement primary reference:
- https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-setfileinformationbyhandle
- https://learn.microsoft.com/windows/win32/api/winbase/ns-winbase-file_disposition_info

Root primary reference: https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getfinalpathnamebyhandlew

Native status reference: https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-erref/596a1078-e883-4972-9bbc-49e60bebca55
