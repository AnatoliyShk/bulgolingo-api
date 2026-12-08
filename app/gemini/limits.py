"""Per-user hourly budget for requests that make Gemini generate (POST /ask, dialogue trees over REST
and MCP), so one account, or a looping AI client, cannot run up the Gemini bill."""

import math
import time
from collections import defaultdict, deque

from fastapi import HTTPException, status

from app.auth.models import User
from app.config import settings

WINDOW_SECONDS = 3600

# shortcut: counts live in this process, so N uvicorn workers allow N times the limit and a restart
# resets them; move them to Redis or the database before running more than one worker.
# Only touched from the event loop (async routes and tools), so no lock is needed.
_recent: dict[int, deque[float]] = defaultdict(deque)


class BudgetExceeded(Exception):
    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after
        super().__init__(
            f"Limit of {settings.gemini_requests_per_hour} AI generations per hour reached; "
            f"try again in {math.ceil(retry_after / 60)} min"
        )


def spend(user_pk: int, now: float | None = None) -> None:
    """Count one generation for this user, or raise BudgetExceeded once the last hour's budget is used."""
    now = time.monotonic() if now is None else now
    recent = _recent[user_pk]
    while recent and recent[0] <= now - WINDOW_SECONDS:
        recent.popleft()
    if len(recent) >= settings.gemini_requests_per_hour:
        raise BudgetExceeded(math.ceil(recent[0] + WINDOW_SECONDS - now))
    recent.append(now)


def spend_or_429(user: User) -> None:
    """REST form of `spend`: called first thing in a handler, so only valid requests are counted."""
    try:
        spend(user.pk)
    except BudgetExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
