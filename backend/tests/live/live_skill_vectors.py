"""LIVE embedding probe (a few real provider calls, a fraction of a cent).

Run inside the backend container:   docker exec -i <backend> python - < live_skill_vectors.py

Embeds the 10 bundled skills ONCE (one batch call), then embeds a handful of queries and prints,
for each, the best-matching skills by cosine similarity next to what the lexical selector alone
would have chosen. It writes nothing to the database. It prints scores and names only: never keys,
hosts or skill text.
"""

import asyncio
import re

from app.capabilities.index import CapabilityIndex
from app.capabilities.models import CapabilityDescriptor
from app.capabilities.selector import SelectionRequest, select_capabilities
from app.config import Settings
from app.services.chunker import EmbeddingService
from app.skills.bundled import bundled_skills
from app.skills.ranking import cosine, embedding_text

QUERIES = [
    "what is 12 times 34",
    "hi, how are you today?",
    "my app is sluggish",
    "why is my program slow? it needs to be faster",
    "Please do a code review of this function",
    "we have an incident, the API is returning 500s",
    "make sure the release goes out safely",
    "how do I change a table without losing data",
    "help me design a REST API for orders",
    "write tests for a function that parses dates",
    "can someone look over my pull request",
    "the database schema needs a new column",
]

s = Settings()
service = EmbeddingService(
    provider=s.embedding_provider,
    model=s.embedding_model,
    api_key=s.embedding_api_key or s.llm_api_key,
    dimensions=s.embedding_dimensions,
    base_url=s.embedding_base_url,
    allowed_hosts=s.embedding_allowed_hosts,
    allow_private_endpoint=s.embedding_allow_private_endpoint,
    api_version=s.embedding_api_version,
    cache_path=s.embedding_cache_path,
)
skills = list(bundled_skills())
W = re.compile(r"[a-z0-9]+")


def descriptors() -> list[CapabilityDescriptor]:
    return [
        CapabilityDescriptor(
            id=f"cogentrex.{x.parsed.name}",
            kind="skill",
            name=x.parsed.name,
            description=x.parsed.description,
            triggers=tuple(x.parsed.triggers),
            negative_triggers=tuple(x.parsed.negative_triggers),
            tags=tuple(x.parsed.tags),
            context_cost=x.parsed.context_cost,
            version="1",
            content_hash="a" * 64,
        )
        for x in skills
    ]


async def main() -> None:
    print("provider:", service.provider, "| model:", service.model, "| dims:", service.dimensions)
    texts = [
        embedding_text(
            name=x.parsed.name,
            description=x.parsed.description,
            triggers=x.parsed.triggers,
            tags=x.parsed.tags,
        )
        for x in skills
    ]
    vectors = await service.embed_batch(texts)
    print("embedded", len(vectors), "skills, vector length", len(vectors[0]))
    names = [x.parsed.name for x in skills]
    index = CapabilityIndex(descriptors())

    for query in QUERIES:
        qv = await service.embed(query)
        sims = {f"cogentrex.{n}": cosine(qv, v) for n, v in zip(names, vectors, strict=True)}
        ranked = sorted(sims.items(), key=lambda kv: -kv[1])[:3]
        lexical = select_capabilities(
            index, SelectionRequest(intent=query, context_budget=1_000_000, limit=3)
        )
        hybrid = select_capabilities(
            index,
            SelectionRequest(intent=query, context_budget=1_000_000, limit=3, similarities=sims),
        )
        short = lambda cid: cid.removeprefix("cogentrex.")  # noqa: E731
        print(f"\n> {query}")
        print("   top cosine :", [(short(k), round(v, 2)) for k, v in ranked])
        print("   lexical    :", [short(m.descriptor.id) for m in lexical.selected] or "(none)")
        print("   hybrid     :", [(short(m.descriptor.id)) for m in hybrid.selected] or "(none)")


asyncio.run(main())
