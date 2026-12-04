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

## Internal request transport candidate

The private `_responses_transport.request_responses` uses the existing
wall-clock HTTP transport for one synchronous POST to the official HTTPS
Responses origin. Redirects, ambient proxies and automatic retries are
disabled. No external credentials are read automatically. An explicit key,
finite positive timeout and positive integer `max_output_tokens` are required.
The request accepts only validated text history and the native settings
`max_output_tokens`, `store`, `reasoning.effort`, `reasoning.summary`,
`temperature` and `top_p`. Unknown settings fail before delivery. Native
model-specific support remains subject to provider validation; no setting is
silently removed or remapped. Capture alone never requests a reasoning summary.
Storage defaults to false; explicitly requesting true is passed unchanged.
This setting is not a zero-data-retention guarantee. Background operation,
automatic context truncation and streaming are disabled. No tools or native
continuation are enabled. Exact model identity remains required.

The response is bounded to 16 MiB, decoded as strict UTF-8 JSON and mapped
by the existing output parser. An ambiguous timeout does not prove the server
cancelled generation. Errors exclude provider error bodies and credentials.
The private loopback fixtures replace the module's fixed URL; production has
no configurable origin or proxy support in this candidate.

No provider capability is registered yet. No paid request, actual account
permission check or real hosted acceptance has been performed. Public Client
dispatch and BatLLM cloud consent remain subsequent separate work.

Requested controls and provider-reported values are retained separately in
non-raw response metadata; missing or null values do not establish effective
settings. A reported change to the fixed storage/background/truncation
controls or an increased token budget invalidates the result, but cannot
undo an already delivered request. The reported reasoning and sampling
controls remain distinct from those requested. A narrowly validated
`x-request-id` may be retained; other transport headers are discarded.
The request-ID header is documented at
https://developers.openai.com/api/reference/overview.
The Windows regression workflow includes these request and output fixtures.
