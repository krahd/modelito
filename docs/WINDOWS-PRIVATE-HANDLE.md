# Windows private-object evidence (internal candidate)

The local lifecycle continues to reject Windows private-state creation.
This bounded implementation adds read-only, same-handle native evidence
for the next Windows backend, without enabling process launch or filesystem
mutation. No third-party or mandatory dependency is introduced.

The accepted ACL shape is intentionally narrow: a disk object on NTFS with
persistent ACL support, an owner equal to the current process user's SID,
a non-null protected DACL, and exactly one explicit ordinary full-access ACE
for that SID. Reparse points, multiply-linked files, other grants, inherited
or conditional ACEs, unknown security evidence and impersonated threads fail
closed. The evidence includes the volume serial and object index. It neither
opens nor closes the caller's handle, repairs permissions, claims that
privileged administrators cannot access state, nor establishes a safe path
namespace or exclusive use.

The separate internal relative-child candidate now exclusively creates or opens
one restricted name below an already-held, verified parent directory handle.
Creation supplies an explicit protected owner-only descriptor; opening uses
native single-component relative resolution with final reparse processing
disabled. Returned objects and the parent are rechecked by handle. No path
normalisation, ACL repair, overwrite, or automatic cleanup of an unverified
created object occurs. The caller must hold the parent throughout; the child
handle is closed on context exit. These operations do not establish a trusted
root-path opener or protect against a privileged or same-user attacker.

The remaining backend must establish the initial private directory namespace,
implement interprocess locking and atomic receipt publication, verify all
handles and cleanup, and test actual native process lifecycle.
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
