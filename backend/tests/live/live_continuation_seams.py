"""LIVE seam validation (spends a few cents). Run inside a backend container built from this branch:

    docker exec -i <backend> python - < live_continuation_seams.py

Counts 1..300 in words, forced to continue by a small output cap, at several caps. A seam is
judged defective when the stitched text contains a line that is not exactly 'N: words', or when a
number is duplicated, out of order, or missing between the first and last number found. It prints
counts and positions only, never credentials.
"""

import asyncio
import re

from app.agents.foundry_adapter import FoundryAdapter
from app.config import Settings
from app.runtime import AgentRuntime, Message, Role, RuntimeBudget
from app.runtime.output_limit_learning import LearnedLimits, LimitLearningProvider
from app.tools.registry import SecureToolRegistry

s = Settings()
secret = s.llm_api_key
key = secret.get_secret_value() if hasattr(secret, "get_secret_value") else secret
adapter = FoundryAdapter(api_key=key, base_url=s.llm_base_url, model=s.llm_model)
LINE = re.compile(r"^(\d+): [a-z]+(?:[- ][a-z]+)*$")
PROMPT = (
    "Count from 1 to 300. One per line as 'n: word' with the number spelled out in English "
    "in lowercase. No other text."
)


class Recording:
    def __init__(self, inner):
        self._inner = inner
        self.capabilities = inner.capabilities
        self.routes_capabilities = False
        self.pieces = []
        self.output_tokens = 0

    async def complete(self, messages, tools=(), *, max_tokens=4096, **kwargs):
        reply = await self._inner.complete(messages, tools, max_tokens=max_tokens, **kwargs)
        self.pieces.append(reply.content or "")
        self.output_tokens += reply.usage.output_tokens
        return reply


async def trial(cap):
    rec = Recording(adapter)
    provider = LimitLearningProvider(rec, LearnedLimits(), model_key="live")
    runtime = AgentRuntime(
        provider,
        SecureToolRegistry(),
        budget=RuntimeBudget(max_output_tokens=cap, max_continuations=3),
    )
    result = await runtime.run([Message(Role.USER, PROMPT)])
    text = result.content or ""
    lines = [ln for ln in text.split("\n") if ln.strip()]
    # the very last line may legitimately be cut mid-word by the final cap; judge the rest
    judged = lines[:-1] if result.stop_reason.value == "provider_length_limit" else lines
    bad = [ln for ln in judged if not LINE.match(ln.strip())]
    nums = [int(LINE.match(ln.strip()).group(1)) for ln in judged if LINE.match(ln.strip())]
    expected = list(range(nums[0], nums[-1] + 1)) if nums else []
    seams = len(rec.pieces) - 1
    print(
        f"cap={cap} stop={result.stop_reason.value} calls={len(rec.pieces)} seams={seams} "
        f"out_tokens={rec.output_tokens} lines={len(nums)} last={nums[-1] if nums else None} "
        f"defective_lines={len(bad)} dup_or_gap={nums != expected}"
    )
    for ln in bad[:3]:
        print("    defective:", repr(ln[:60]))
    return seams, len(bad), nums != expected


async def main():
    total_seams = total_bad = total_gaps = 0
    for cap in (256, 300, 331, 417):
        seams, bad, gap = await trial(cap)
        total_seams += seams
        total_bad += bad
        total_gaps += int(gap)
    print(
        f"TOTAL seams={total_seams} defective_lines={total_bad} trials_with_dup_or_gap={total_gaps}"
    )


asyncio.run(main())
