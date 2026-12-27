"""Login throttle with Laravel's rule (its LoginRequest): 5 tries a minute per email and IP address,
so passwords cannot be guessed by brute force."""

import math
import time

from fastapi import HTTPException, status

MAX_ATTEMPTS = 5
WINDOW_SECONDS = 60

# (email, ip) -> [attempts, when the window ends]. Every window is equally long, so the oldest is always first.
# shortcut: counts live in this process, so N uvicorn workers allow N times the limit and a restart
# resets them; move them to Redis or the database before running more than one worker.
_attempts: dict[tuple[str, str], list[float]] = {}


def attempt_or_429(email: str, ip: str, now: float | None = None) -> None:
    """Count one try. Called before the password check, so parallel guesses cannot all slip past the limit."""
    now = time.monotonic() if now is None else now
    # anyone can send made-up emails, so drop finished windows or this would grow forever
    while _attempts and _attempts[oldest := next(iter(_attempts))][1] <= now:
        del _attempts[oldest]

    window = _attempts.setdefault((email.lower(), ip), [0, now + WINDOW_SECONDS])
    if window[0] >= MAX_ATTEMPTS:
        retry_after = math.ceil(window[1] - now)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many login attempts; try again in {retry_after} seconds",
            headers={"Retry-After": str(retry_after)},
        )
    window[0] += 1


def clear_attempts(email: str, ip: str) -> None:
    """A correct password starts the count over."""
    _attempts.pop((email.lower(), ip), None)
