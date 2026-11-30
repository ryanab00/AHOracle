"""POST /v1/analyst — ask the Claude market analyst a question.

Every call costs API tokens, so the endpoint is rate limited per client IP and
globally (in-memory; fine for a single API process, swap for Redis when
scaling out), caps input sizes, and can be switched off with
AHORACLE_ANALYST=off.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from collections import deque
from typing import Literal

import anthropic
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..analyst import ask
from ..models import DimRealm
from .deps import get_market_db, get_realm

router = APIRouter(prefix="/v1", tags=["analyst"])

PER_IP_PER_HOUR = int(os.getenv("AHORACLE_ANALYST_PER_IP_PER_HOUR", "20"))
GLOBAL_PER_DAY = int(os.getenv("AHORACLE_ANALYST_PER_DAY", "300"))


class _RateLimiter:
    def __init__(self):
        self._lock = threading.Lock()
        self._by_ip: dict[str, deque] = {}
        self._all: deque = deque()

    def check(self, ip: str, now: float | None = None) -> str | None:
        now = now or time.time()
        with self._lock:
            ip_q = self._by_ip.setdefault(ip, deque())
            for q, window in ((ip_q, 3600), (self._all, 86400)):
                while q and q[0] <= now - window:
                    q.popleft()
            if len(ip_q) >= PER_IP_PER_HOUR:
                return f"Limit of {PER_IP_PER_HOUR} questions per hour reached; try again later."
            if len(self._all) >= GLOBAL_PER_DAY:
                return "The analyst has hit its daily question budget; try again tomorrow."
            ip_q.append(now)
            self._all.append(now)
            return None


limiter = _RateLimiter()


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    faction: Literal["Alliance", "Horde", "Neutral"] = "Horde"
    history: list[Turn] = Field(default=[], max_length=20)


def _api_message(e: "anthropic.APIStatusError") -> str:
    """The API's own error text (never contains the key)."""
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
    return str(getattr(e, "message", "") or e)


def get_client() -> anthropic.Anthropic:
    """Overridden in tests. Credentials come from ANTHROPIC_API_KEY or an `ant auth login` profile."""
    return anthropic.Anthropic()


@router.post("/analyst")
def analyst(body: AskIn, request: Request, realm: DimRealm = Depends(get_realm),
            db: Session = Depends(get_market_db), client: anthropic.Anthropic = Depends(get_client)):
    if os.getenv("AHORACLE_ANALYST", "on").lower() == "off":
        raise HTTPException(503, "The analyst is turned off on this server.")
    blocked = limiter.check(request.client.host if request.client else "unknown")
    if blocked:
        raise HTTPException(429, blocked)

    try:
        result = ask(body.question, db, realm, body.faction,
                     history=[t.model_dump() for t in body.history], client=client)
    except TypeError as e:
        if "authentication" in str(e).lower():
            raise HTTPException(503, "The analyst isn't configured: set ANTHROPIC_API_KEY on the API server.")
        raise
    except anthropic.AuthenticationError:
        raise HTTPException(503, "The analyst's API key was rejected.")
    except anthropic.RateLimitError:
        raise HTTPException(429, "The model is busy right now; try again in a minute.")
    except anthropic.APIStatusError as e:
        msg = _api_message(e)
        print(f"analyst: model API error {e.status_code}: {msg}", file=sys.stderr)
        if "credit balance" in msg.lower():
            raise HTTPException(503, "The analyst is out of API credit right now; try again later.")
        raise HTTPException(502, f"Model API error ({e.status_code}): {msg[:300]}")
    except anthropic.APIConnectionError:
        raise HTTPException(502, "Couldn't reach the model API.")

    return {"answer": result.answer, "tool_calls": result.tool_calls, "stop_reason": result.stop_reason,
            "model": result.model, "usage": result.usage,
            "realm": f"{realm.region}-{realm.name}", "faction": body.faction}
