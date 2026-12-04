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

The remaining backend must create objects with explicit protected descriptors,
bind child operations to a checked directory handle, safely reject namespace
substitution, implement interprocess locking and atomic receipt publication,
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
