"""LIVE Foundry check (spends a few cents). Run inside the backend container:

    docker exec -i <backend> python - < live_foundry_probe.py

It builds the same stack the application builds (real FoundryAdapter, LimitLearningProvider,
AgentRuntime) and prints only sizes, stop reasons, token counts and call counts. Never prompt text
beyond a short head, never credentials.

Test A  continuation: a small output cap forces cut-off replies; the runtime must stitch them.
Test B  large cap: ONE long streamed reply at max_tokens=32000, the value the SDK used to refuse.
"""

import asyncio
import re

from app.agents.foundry_adapter import FoundryAdapter
from app.config import Settings
from app.runtime import AgentRuntime, Message, Role, RuntimeBudget
from app.runtime.output_limit_learning import LearnedLimits, LimitLearningProvider
from app.tools.registry import SecureToolRegistry

s = Settings()
key = (
    s.llm_api_key.get_secret_value()
    if hasattr(s.llm_api_key, "get_secret_value")
    else s.llm_api_key
)
adapter = FoundryAdapter(api_key=key, base_url=s.llm_base_url, model=s.llm_model)


class Counting:
    """Counts real provider calls and records the max_tokens actually sent. Pure pass-through."""

    def __init__(self, inner):
        self._inner = inner
        self.capabilities = inner.capabilities
        self.routes_capabilities = False
        self.calls = []

    async def complete(self, messages, tools=(), *, max_tokens=4096, **kw):
        r = await self._inner.complete(messages, tools, max_tokens=max_tokens, **kw)
        self.calls.append((max_tokens, r.provider_stop_reason, r.usage.output_tokens))
        return r


async def run(label, prompt, *, cap, max_continuations):
    counting = Counting(adapter)
    provider = LimitLearningProvider(counting, LearnedLimits(), model_key="foundry:" + s.llm_model)
    runtime = AgentRuntime(
        provider,
        SecureToolRegistry(),
        budget=RuntimeBudget(max_output_tokens=cap, max_continuations=max_continuations),
    )
    result = await runtime.run([Message(Role.USER, prompt)])
    text = result.content or ""
    print(f"\n=== {label}")
    print("  stop_reason       :", result.stop_reason.value)
    print("  provider calls    :", len(counting.calls))
    for i, (mt, stop, out) in enumerate(counting.calls, 1):
        print(f"    call {i}: max_tokens={mt} stop={stop} output_tokens={out}")
    print(
        "  total output tok  :",
        sum(c[2] for c in counting.calls),
        "| usage reported:",
        result.usage.output_tokens,
    )
    print("  stitched length   :", len(text), "chars")
    return text, counting


async def main():
    # ---- A: continuation ------------------------------------------------------------------
    prompt_a = (
        "Count from 1 to 400. Write each number on its own line in the form 'n: word', where "
        "word is the number spelled out in English. Do not add any other text."
    )
    text, c = await run(
        "A. continuation (cap 256 tokens/call, up to 3 continuations)",
        prompt_a,
        cap=256,
        max_continuations=3,
    )
    nums = [int(m.group(1)) for m in re.finditer(r"(?m)^\s*(\d+)\s*:", text)]
    ordered = nums == sorted(nums) and len(nums) == len(set(nums))
    print(
        "  numbers found     :", len(nums), "| first/last:", (nums[0], nums[-1]) if nums else None
    )
    print(
        "  strictly ascending, no duplicates, no gaps in what was kept:",
        ordered and (not nums or nums == list(range(nums[0], nums[-1] + 1))),
    )
    print(
        "  cut-off then continued:", any(x[1] == "max_tokens" for x in c.calls) and len(c.calls) > 1
    )

    # ---- B: large cap, one streamed reply -------------------------------------------------
    prompt_b = (
        "Write a numbered list of 60 short facts about lighthouses, one sentence each, "
        "formatted exactly as 'N. sentence'. No introduction and no closing remarks."
    )
    text_b, cb = await run(
        "B. large cap 32000, single streamed reply", prompt_b, cap=32000, max_continuations=0
    )
    nums_b = [int(m.group(1)) for m in re.finditer(r"(?m)^\s*(\d+)\.\s", text_b)]
    print("  items found       :", len(nums_b), "| last:", nums_b[-1] if nums_b else None)
    print("  finished normally :", cb.calls and cb.calls[-1][1] == "end_turn")


asyncio.run(main())
