"""A curated list of well-known public skill repositories an administrator can register in one
click.

Tests: ``tests/unit/skills_mgmt/test_default_sources.py``.

This is a SUGGESTION, not a trust decision. Registering a source only records where to look;
nothing is downloaded until the administrator syncs it, and nothing is installed until a skill
has been scanned and promoted by a named person. Being on this list says "worth looking at",
never "safe".

How the list was chosen (2026-12-05, from the GitHub API, not from memory):

* every entry holds at least one ``SKILL.md`` and was pushed to within the last 90 days;
* repositories that only LIST other skills or only hold a specification (no ``SKILL.md`` of
  their own) are left out, because syncing them imports nothing;
* the owner's own vault is included on purpose even though it has been quiet since
  2026-05-01: it is the source Luis curates, so a "stale" rule does not apply to it;
* the three sources already registered in the live stack come first;
* then vendor and official repositories, then community collections with the most skills and
  a clear licence.

Not everything that qualified fits in 20. Left out for room, not for quality:
``K-Dense-AI/scientific-agent-skills`` (about 471 MB, over the download cap),
``stripe/ai`` (77), ``langchain-ai/langchain-skills`` (30), ``expo/skills`` (25),
``cloudflare/skills`` (24), ``supabase/agent-skills`` (2) and
``janestreet/agent_skills`` (1). They can still be added by hand.

Corrected 2026-12-05 after a live sync: two entries had been renamed on GitHub (the old name
answers 301 and the fetcher refuses redirects on purpose), ``ComposioHQ/awesome-claude-skills``
uses ``master`` not ``main``, and ``github/awesome-copilot`` (about 146 MB) is over the 60 MB
download cap, so it was replaced by ``netlify/context-and-tools``. It can still be added by hand
once the cap is raised.

Licences differ and some repositories declare none: the licence is shown per skill and a missing
one is a warning, not a block. ``trailofbits/skills`` is CC-BY-SA-4.0 (share-alike); read it
before redistributing.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SuggestedSource:
    repo: str
    why: str
    ref: str = "main"


DEFAULT_SOURCES: tuple[SuggestedSource, ...] = (
    # already in use
    SuggestedSource("anthropics/skills", "Anthropic's reference skills and the format's origin."),
    SuggestedSource("mattpocock/skills", "Engineering workflow skills: TDD, diagnosis, planning."),
    SuggestedSource("openai/skills", "OpenAI's catalogue of skills for coding agents."),
    # your own vault
    SuggestedSource(
        "levalencia/agent-god-mode", "Your curated vault: lifecycle skills plus domain collections."
    ),
    # vendor and official
    SuggestedSource("huggingface/skills", "Hugging Face skills for models, datasets and evals."),
    SuggestedSource("microsoft/skills", "Microsoft skills, strong on Azure and AI services."),
    SuggestedSource(
        "netlify/context-and-tools", "Netlify skills for sites, functions and deploys."
    ),
    SuggestedSource("getsentry/skills", "Sentry's skills for debugging and observability."),
    SuggestedSource("vercel-labs/agent-skills", "Vercel's skills for web apps and deployment."),
    SuggestedSource("trailofbits/skills", "Trail of Bits security-review skills (CC-BY-SA-4.0)."),
    # community collections with the most skills and a clear licence
    SuggestedSource("obra/superpowers", "A complete development methodology: plan, TDD, review."),
    SuggestedSource("affaan-m/ECC", "The largest community set of coding skills."),
    SuggestedSource("alirezarezvani/claude-skills", "Broad engineering and product skill pack."),
    SuggestedSource("wshobson/agents", "Agents and skills for architecture, security and ops."),
    SuggestedSource("firecrawl/skills", "Firecrawl skills for web scraping and crawling."),
    SuggestedSource("cloudflare/skills", "Cloudflare skills for Workers, edge and networking."),
    SuggestedSource("stripe/ai", "Stripe's skills for payments integration."),
    SuggestedSource("langchain-ai/langchain-skills", "LangChain skills for agent and RAG work."),
    SuggestedSource("expo/skills", "Expo skills for React Native mobile apps."),
    SuggestedSource(
        "ComposioHQ/awesome-claude-skills",
        "Large community set; no licence declared.",
        ref="master",
    ),
)

_BY_KEY = {item.repo.lower(): item for item in DEFAULT_SOURCES}


def find_suggestion(repo: str) -> SuggestedSource | None:
    """The suggestion for a repository name, matched without regard to case."""
    return _BY_KEY.get((repo or "").strip().lower())
