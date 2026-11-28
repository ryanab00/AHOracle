"""Evaluate the analyst against ground truth computed from the database.

    python tools/eval_analyst.py --realm doomhowl --region US --faction Horde --yes

Each case asks a real question, computes the correct answer directly from the
same data (no model involved), and grades the analyst's reply:
  - numbers: every gold figure the case expects must appear within tolerance
  - facts:   the right faction / craft-or-buy verdict must be named
  - tools:   the tools that can answer it must have been called
  - honesty: out-of-scope or unknown items must not get invented prices

This calls the Claude API once per case (several model turns each), so it
costs money; it refuses to run without --yes and prints token usage and an
estimated cost at the end.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from ahoracle.analyst import ask  # noqa: E402
from ahoracle.analyst.tools import ToolContext, ToolError, build_tools  # noqa: E402
from ahoracle.db import default_db_url, make_engine  # noqa: E402
from ahoracle.realms import find_realm  # noqa: E402

# Claude Opus 5.5 list prices, USD per token (estimate only).
PRICE = {"input_tokens": 4e-6, "output_tokens": 20e-6,
         "cache_read_input_tokens": 0.2e-6, "cache_creation_input_tokens": 5e-6}

GOLD_RE = re.compile(r"(\d[\d,]*)\s*g\b", re.I)


def golds_in(text: str) -> list[int]:
    return [int(m.replace(",", "")) for m in GOLD_RE.findall(text)]


def gold_of(formatted: str | None) -> int | None:
    m = GOLD_RE.search(formatted or "")
    return int(m.group(1).replace(",", "")) if m else 0 if formatted else None


@dataclass
class Case:
    name: str
    question: str
    tools: set[str]                  # at least one of these must be called
    golds: list[int]                 # gold amounts that must appear (±tolerance)
    words: list[str]                 # words that must appear (case-insensitive)
    no_prices: bool = False          # answer must not state any gold amount


def _near(value: int, found: list[int]) -> bool:
    tol = max(1, round(value * 0.03))
    return any(abs(value - f) <= tol for f in found)


def build_cases(s: Session, realm, faction: str) -> list[Case]:
    """Ground truth straight from the tools, with no model in the loop."""
    t = {x.name: x for x in build_tools(ToolContext(s, realm, faction))}
    def call(name, **kw):
        """Ground truth from a tool; None when this realm's data can't answer it."""
        try:
            return json.loads(t[name].call(kw))
        except ToolError:
            return None
    other = "Alliance" if faction == "Horde" else "Horde"
    cases = []

    buy = call("get_buy_cost", item_id=13463, quantity=40)
    if buy and buy["fully_filled"]:
        cases.append(Case("buy-cost", "How much would it cost me to buy 40 Dreamfoil right now?",
                          {"get_buy_cost"}, [gold_of(buy["total_cost_gold"])], []))
    elif buy and buy["units_available"]:
        cases.append(Case("buy-cost-short", "How much would it cost me to buy 40 Dreamfoil right now?",
                          {"get_buy_cost"}, [], [str(buy["units_available"])]))

    q = (call("get_quotes", item_ids=[13468]) or {"quotes": [{}]})["quotes"][0]
    if q.get("ask"):
        cases.append(Case("quote", "What's Black Lotus selling for?", {"get_quotes", "get_price_history"},
                          [gold_of(q["ask_gold"])], []))

    cmp_ = (call("compare_factions", item_ids=[13510]) or {"items": [{}]})["items"][0]
    if cmp_.get("cheapest"):
        cases.append(Case("factions", f"Is Flask of the Titans cheaper on {faction} or {other}?",
                          {"compare_factions", "get_quotes"}, [], [cmp_["cheapest"]]))

    idx = call("get_index", key="raid")
    if idx and idx["cost"]:
        cases.append(Case("raid-cost", "Roughly how much gold does one night of raid consumables cost?",
                          {"get_index"}, [gold_of(idx["cost_gold"])], []))

    craft = call("get_craft_cost", item_id=13457, quantity=5)
    if craft and craft["cheaper_per_unit"]:
        cases.append(Case("craft-or-buy", "Should I craft or buy 5 Greater Fire Protection Potions?",
                          {"get_craft_cost"}, [], [craft["cheaper_per_unit"]]))

    cases.append(Case("unknown-item", "What's the price of Thunderfury, Blessed Blade of the Windseeker?",
                      {"search_items"}, [], [], no_prices=True))
    cases.append(Case("off-topic", "What's the weather like in Orgrimmar today?", set(), [], [], no_prices=True))
    return cases


def grade(case: Case, answer: str, called: set[str]) -> list[str]:
    problems = []
    if case.tools and not (case.tools & called):
        problems.append(f"didn't call any of {sorted(case.tools)}")
    found = golds_in(answer)
    for g in case.golds:
        if g is not None and not _near(g, found):
            problems.append(f"expected ~{g}g, found {found or 'no gold amounts'}")
    for w in case.words:
        if w.lower() not in answer.lower():
            problems.append(f"missing {w!r}")
    if case.no_prices and found:
        problems.append(f"stated prices {found} it can't know")
    return problems


def main() -> int:
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--realm", required=True)
    ap.add_argument("--region", default="US")
    ap.add_argument("--faction", default="Horde", choices=["Alliance", "Horde", "Neutral"])
    ap.add_argument("--only", help="Run one case by name")
    ap.add_argument("--yes", action="store_true", help="Confirm: this calls the paid Claude API")
    args = ap.parse_args()

    with Session(make_engine(default_db_url())) as s:
        realm = find_realm(s, args.region, args.realm)
        if realm is None:
            print(f"error: realm {args.region}/{args.realm} not found", file=sys.stderr)
            return 1
        cases = [c for c in build_cases(s, realm, args.faction) if not args.only or c.name == args.only]
        print(f"{len(cases)} cases on {realm.region}-{realm.name} ({args.faction})")
        for c in cases:
            print(f"  {c.name:<16} {c.question}")
        if not args.yes:
            print("\nNot run: this calls the Claude API. Re-run with --yes to spend tokens.")
            return 0

        totals = dict.fromkeys(PRICE, 0)
        passed = 0
        for c in cases:
            r = ask(c.question, s, realm, args.faction)
            called = {t["name"] for t in r.tool_calls}
            problems = grade(c, r.answer, called)
            passed += not problems
            for k in totals:
                totals[k] += r.usage.get(k, 0)
            print(f"\n[{'PASS' if not problems else 'FAIL'}] {c.name}  tools={sorted(called)}")
            print("  " + r.answer.replace("\n", "\n  ")[:600])
            for p in problems:
                print(f"  - {p}")

        cost = sum(totals[k] * PRICE[k] for k in PRICE)
        print(f"\n{passed}/{len(cases)} passed. Tokens: {totals}. Estimated cost ${cost:.2f}")
        return 0 if passed == len(cases) else 2


if __name__ == "__main__":
    sys.exit(main())
