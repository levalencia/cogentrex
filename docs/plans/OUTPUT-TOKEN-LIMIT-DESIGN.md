# Design: admin-configurable model output limit, prompt notice, bounded continuation

Status: implementation in progress on `feat/admin-output-token-limit`. Not merged, not deployed.

## Problem

`AgentRuntime` hard-codes `max_tokens = min(4096, remaining)` for every model call
(`runtime/engine.py`). When a model reaches that cap the provider stops generation, answers
`stop_reason: max_tokens`, and the runtime ends the run as `provider_length_limit` with
`status=failed`. The partial answer is lost to the user, the tokens are billed, and the model was
never told a limit existed.

Observed run: 4,096 output tokens billed, run failed, $0.17 spent of a $50 run limit.

## Decisions

1. **Where the value lives.** A new single-row table `runtime_settings` (key/value, integer),
   not an in-process dict. The existing `routes/admin.py` `_settings` dict is memory-only, resets on
   restart, and nothing reads it. `agent_max_output_tokens` is stored durably with `updated_by`
   and `updated_at`.
2. **Fallback.** If the row is absent, the code default is used. The code default is the value that
   was hard-coded before (4096), so behaviour is unchanged until an admin acts.
3. **Bounds.** `MIN = 256`, `MAX = 128000`, enforced in the pydantic request model, in the
   repository, and by a database CHECK constraint (migration `20260930_27`, pinned to the code
   constant by a test). The first version of this design used `MAX = 32000`, taken from third-party
   sources and flagged as unverified. It was wrong in practice: an admin saved 32000 and every chat
   request failed, because the Anthropic SDK refuses a NON-streaming request above about 21,333
   tokens. Streaming (decision 12) removed that cause, so the fence moved to a documented model
   ceiling. 128000 is an outer fence only; a provider that rejects a value states what it accepts,
   and the runtime learns that (decision 13).
4. **Per-call cap.** `provider max_tokens = min(configured_output_limit, remaining_token_budget)`.
   `RuntimeBudget.max_output_tokens` carries it; `context_output_reserve_tokens` is raised to at
   least the configured limit so context admission still reserves room for the reply.
5. **Prompt notice.** One sentence appended to the system prompt stating the per-reply limit and
   telling the model to be concise and to expect continuation. Deterministic string, unit-tested.
6. **Continuation.** When a response ends with `max_tokens` AND has no tool calls AND has text:
   append the partial text as an assistant message, append a short user instruction to continue
   exactly where it stopped, and call again. Bounded by `max_continuations` (default 3), by the
   existing token, tool, time and iteration budgets, and by the monetary budget. Partial pieces are
   concatenated into the final content.
7. **Truncated tool calls are never executed or continued.** If `max_tokens` arrives together with
   tool calls, the arguments may be cut mid-JSON. That stays `provider_length_limit` (unchanged).
8. **Exhausted continuations.** After the last allowed continuation the run still stops
   `provider_length_limit`, but `content` holds everything gathered so far and the event payload
   says `continuations: N`. Nothing is silently dropped.
9. **Events.** A new `CONTINUATION_STARTED` event kind is NOT added (it would change the
   25-kind enum and the ledger allow-list). Continuations are recorded as `model_response` events
   with `provider_stop_reason: max_tokens`, one per call, which already exist.
10. **Audit.** Every admin change writes an audit entry with old and new value and the admin id.
11. **Auth.** Existing `require_admin` dependency.

## Explicit non-goals / known limits

- No UI in this change. API only.
- Not verified against a live provider. Deterministic tests with scripted models only.
- The Foundry/Claude real output ceiling is unverified.
- Continuation uses the model's own output; quality of stitched text is not evaluated.
- Does not change `final_synthesis_tokens` (2048) used by the post-tool-exhaustion finalizer.

12. **Streaming for every adapter.** Anthropic/Foundry use the SDK's `messages.stream()`; the
    OpenAI-compatible adapter reads server-sent events; Ollama reads newline-delimited JSON. Each
    reader rebuilds a standard response body and passes it to the adapter's existing strict parser,
    so a streamed reply is validated by the same rules as a non-streamed one. A stream that ends
    before the provider signals completion is an error, never a silent partial reply.
13. **Learning a limit from a rejection.** `LimitLearningProvider` sits inside the circuit breaker.
    If a provider rejects `max_tokens` as too large and says what it accepts, the number is read,
    the call is retried once, and the value is remembered per model (in memory) and applied up
    front. It never invents a limit and never retries twice. Provider metadata is not used: the
    Foundry Anthropic endpoint answers `models.retrieve` with `api_not_supported`.
14. **Breaker logging.** The provider boundary logs the failure's exception TYPE, HTTP status and a
    client-error vs server/network flag. Never the message, which can echo prompts or credentials.
