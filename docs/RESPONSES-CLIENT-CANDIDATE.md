# Explicit Responses Client candidate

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
provider is not an embedder. No live request or BatLLM cloud selection is authorised
by this candidate. Live acceptance, release and downstream integration remain open.
