# Responses output contract candidate

This internal parser is a bounded unit-8 implementation slice. It does not
enable an OpenAI provider route, change the existing Chat Completions adapter,
send a request, execute tools, request reasoning, or publish anything.

It maps native terminal response objects to the existing typed Response:
exact output text, ordered block identities, separate summary or unclassified
reasoning parts, provider-reported usage (reasoning tokens are a subset of
output), and categorical outcomes. Explicit commentary is retained separately
in provider_metadata, never as answer text. The only unphased mapping accepted
is one assistant message without a tool call; multiple or mixed unphased
messages are rejected. Exact model identity is required until a documented
alias/snapshot mapping is implemented. Unknown output item types and concurrent
summary/native-text representations fail rather than lose semantics. Explicit
refusal, tool requests and incomplete/cancelled outcomes cannot become
completed answers. Failed or nonterminal responses raise typed errors.

Raw payload capture is opt-in; encrypted state is never decoded or copied into
ordinary metadata. No continuation, persistence, transport or provider storage
policy is implemented by this slice. Commentary may contain generated content
and must not be logged or persisted implicitly.

References checked 4 December 2026:
- https://developers.openai.com/api/reference/resources/responses/methods/create
- https://developers.openai.com/api/docs/guides/reasoning

Next: an explicitly selected, text-only hosted adapter with strict request
validation, official SDK or verified transport, single attempt, a total deadline,
explicit credentials and storage policy, and no paid live call without approval.
Only then advertise typed capability. Native local and Windows ACL gates remain
independent and open.
