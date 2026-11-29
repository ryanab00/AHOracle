"""The AHOracle analyst: Claude answering market questions with read-only tools.

One question = one Tool Runner loop (Anthropic Python SDK, beta helper):
Claude picks tools, the runner executes them against this realm's data and
feeds results back, until Claude answers. The system prompt and tool list are
static so they're served from the prompt cache across loop iterations and
questions; per-question context (realm, faction, date) goes in the user turn.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

import anthropic
from sqlalchemy.orm import Session

from ..models import DimRealm
from .tools import ToolContext, build_tools

# Haiku: cheap and fast, plenty for tool lookups + arithmetic ($0.10 / $0.50 per MTok).
MODEL = os.getenv("AHORACLE_ANALYST_MODEL", "claude-haiku-5-5")
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1"}
MAX_ITERATIONS = 10          # model turns per question
MAX_TOKENS = 16000
MAX_HISTORY_TURNS = 10
MAX_TURN_CHARS = 4000

SYSTEM_PROMPT = """\
You are the AHOracle market analyst for World of Warcraft Classic auction houses. \
You answer questions about prices, trends, crafting, and buying or selling decisions \
on one realm, using the tools provided.

How to work:
- Every number you state must come from a tool result in this conversation. Never \
estimate a price from memory or general WoW knowledge; if the tools have no data, say so.
- Item names map to IDs through search_items. If a search is ambiguous, pick the \
obvious match and say which item you used.
- For "buy N of X", use get_buy_cost (stacks run out; ask x N understates the cost). \
For craft-or-buy questions, use get_craft_cost. For cross-faction questions, use \
compare_factions. Call independent tools in parallel.
- Prices are per unit. The "ask" is the lowest buyout seen that day. Use the \
pre-formatted *_gold fields when quoting prices.
- Data comes from player scans, so it can be days old and markets can be thin (a \
single listing can set the ask). Mention the data date when it is more than a day \
old, and flag thin markets (few listings or units) instead of presenting them as solid.
- Selling on a faction AH costs a 5% cut of the sale; the neutral AH costs 15%. \
Include the cut when you talk about profit.

Answer style: lead with the answer in a sentence or two, then the supporting numbers. \
Use a short markdown table when comparing several items. Keep it under about 200 words \
unless the user asks for detail. Don't describe your tool calls; the interface shows them.\
"""


@dataclass
class AnalystResult:
    answer: str
    tool_calls: list[dict]
    stop_reason: str | None
    model: str
    usage: dict = field(default_factory=dict)


def _context_line(realm: DimRealm, faction: str) -> str:
    return (f"[Context: realm {realm.region}-{realm.name} ({realm.flavor}), "
            f"user's faction {faction}, today {time.strftime('%Y-%m-%d', time.gmtime())}]")


def _history_messages(history: list[dict] | None) -> list[dict]:
    """Prior turns as plain text, newest last; must alternate user/assistant."""
    msgs = []
    for turn in (history or [])[-2 * MAX_HISTORY_TURNS:]:
        role, text = turn.get("role"), str(turn.get("content") or "")[:MAX_TURN_CHARS]
        if role in ("user", "assistant") and text.strip():
            if msgs and msgs[-1]["role"] == role:
                msgs[-1]["content"] += "\n\n" + text
            else:
                msgs.append({"role": role, "content": text})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    if msgs and msgs[-1]["role"] == "user":
        msgs.pop()  # the new question is appended separately
    return msgs


def ask(question: str, session: Session, realm: DimRealm, faction: str,
        history: list[dict] | None = None, client: anthropic.Anthropic | None = None) -> AnalystResult:
    client = client or anthropic.Anthropic()
    ctx = ToolContext(session=session, realm=realm, default_faction=faction)
    messages = _history_messages(history) + [{
        "role": "user",
        "content": f"{_context_line(realm, faction)}\n\n{question.strip()[:MAX_TURN_CHARS]}",
    }]

    runner = client.beta.messages.tool_runner(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        max_iterations=MAX_ITERATIONS,
        system=SYSTEM_PROMPT,
        tools=build_tools(ctx),
        messages=messages,
        output_config={"effort": "medium"},
        cache_control={"type": "ephemeral"},
        # Server-side refusal fallbacks exist only for some models (not Haiku).
        **({"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
           if MODEL in FALLBACK_MODELS else {}),
    )

    usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
             "cache_creation_input_tokens": 0, "model_turns": 0}
    last = None
    for message in runner:
        last = message
        usage["model_turns"] += 1
        for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            usage[k] += getattr(message.usage, k, 0) or 0

    stop = getattr(last, "stop_reason", None)
    text = "\n\n".join(b.text for b in (last.content if last else []) if b.type == "text").strip()
    if stop == "refusal":
        text = "I can't help with that one. Try asking about prices, trends, or crafting on this realm."
    elif stop == "max_tokens":
        text = (text + "\n\n_(Answer cut off at the length limit.)_").strip()
    elif stop == "tool_use" or not text:
        text = ("I ran out of steps before finishing. Try a narrower question, "
                "e.g. one item or one faction at a time.")

    return AnalystResult(answer=text, tool_calls=ctx.calls, stop_reason=stop,
                         model=getattr(last, "model", MODEL), usage=usage)
