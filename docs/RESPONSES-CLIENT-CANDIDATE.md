# Explicit OpenAI Responses Client

Unit 8, bounded non-streaming hosted route. Existing `openai` still selects Chat Completions.

```python
from modelito import Client, ChatOptions

client = Client("openai-responses", model=chosen_model,
                api_key=explicit_credential, timeout=30)
response = client.chat(messages, {"max_output_tokens": 256},
                       options=ChatOptions(capture_reasoning=True))
```

The caller must select the provider explicitly; automatic selection cannot enter this route.
Credentials must be supplied explicitly; the application may resolve them from its own
credential store. Never place real credentials in source. The model identifier must match
the provider response exactly. A dated model identifier is preferable to an alias.
Each call may incur charges. An output-token budget is mandatory and does not cap input
costs or guarantee a monetary ceiling. Capture does not request additional computation or
reasoning summaries; the caller must explicitly specify supported native controls.
Storage defaults false, which is not a zero-retention guarantee. Raw capture is separate,
off by default, and may contain sensitive generated content.

The adapter delegates the existing bounded native transport and output mapping. No
automatic retries, redirects, tools, continuation, endpoint overrides, ambient proxy or
provider substitution. Legacy text calls, structured JSON convenience calls, typed
streaming and model discovery fail explicitly, without a generation attempt. The
provider has no embedding capability. The route is available in Modelito 1.5.0.
The separately approved live acceptance request returned a provider error and
left live acceptance open. Downstream integration is tracked separately.


## Explicit one-request live acceptance

The repository includes `scripts/check_live_openai_responses.py`, a
**separately authorised** acceptance entry point for the existing synchronous
Responses route. It runs separately from default CI. No hosted call occurs
without the literal `--allow-paid` flag, an explicit model identifier, and
the `OPENAI_API_KEY` environment credential. Never supply the key on the
command line or commit it to a repository.

In an environment where the maintainer has already supplied the credential
through a secure secrets mechanism, select a fresh absolute report path:

```sh
python scripts/check_live_openai_responses.py \
  --model EXACT_PROVIDER_MODEL_ID \
  --allow-paid \
  --max-output-tokens 256 \
  --timeout 30 \
  --report-json /absolute/existing/directory/new-response-report.json
```

The fixed request asks for the word OK. The runner performs at most one native
request and verifies provider/model identity, completed response, answer
versus exposed reasoning or summary, and usage against the transient native
payload. If reasoning is not exposed, absence is recorded rather than
reconstructed. The report includes fixed status codes, source digest, model
identity and counts, not the credential, raw response, provider exception
bodies, generated text or reasoning text. It refuses to overwrite evidence.
Raw capture is transient for verification, not permission to retain it.
On a provider failure, an optional numeric `http_status` records the observed
HTTP status when available; no status is inferred from exception text, and
no response body, headers or request ID is copied. A status alone does not
identify a specific provider-side cause (for example, 429 may be quota or rate
limiting). Failure does not permit an automatic second request.

Output-token limits and a timeout do **not** cap API charges, input-token
costs or provider-side retention. An actual run requires explicit separate
approval of the selected account/model and possible charges. The earlier
approved attempt failed without recording an HTTP status; the diagnostic
change does not establish the cause or authorise another request. Offline regressions exercise
gating, exact-request semantics, redaction, incomplete/refused/changed-model
responses and one-attempt behaviour. They are not live acceptance.
A passing one-request report would not establish desktop credential storage,
cloud desktop selection, streaming, additional providers, or public release.
