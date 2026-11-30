"""Production switch, CORS origins, rate limits and login lockout.

One codebase, two behaviours, chosen by the APP_ENV environment variable:

  APP_ENV unset / development   local use: /docs on, full database messages
  APP_ENV=production            hosted use: /docs off, internal database
                                details hidden, CORS from ALLOWED_ORIGINS

Rate limits and the login lockout are on in both modes.  Every limit can be
changed with an environment variable (see .env.example).

The counters live in memory, so they reset when the server restarts and are
per process.  That is enough for one backend instance; several instances would
need a shared store (e.g. Redis) instead.
"""

import os
import threading
import time
from collections import defaultdict, deque

from dotenv import load_dotenv
from fastapi import HTTPException, Request

load_dotenv()

IS_PROD = os.environ.get("APP_ENV", "development").strip().lower() == "production"

# Comma-separated list of browser origins allowed to call the API.
# Locally the Vite dev server; in production your frontend's URL,
# e.g. ALLOWED_ORIGINS=https://port-logistics.vercel.app
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get(
    "ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()]


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


LOGIN_MAX_FAILURES = _int("LOGIN_MAX_FAILURES", 5)        # wrong passwords before a lockout
LOGIN_LOCK_MINUTES = _int("LOGIN_LOCK_MINUTES", 15)       # how long the account stays locked
LOGIN_PER_IP_PER_MIN = _int("LOGIN_PER_IP_PER_MIN", 10)   # login attempts per IP per minute
AI_PER_USER_PER_MIN = _int("AI_PER_USER_PER_MIN", 6)      # /ask and /documents/extract per user per minute
AI_PER_USER_PER_DAY = _int("AI_PER_USER_PER_DAY", 200)    # same, per user per day
API_PER_IP_PER_MIN = _int("API_PER_IP_PER_MIN", 300)      # every other request, per IP per minute

_lock = threading.Lock()


def client_ip(request: Request) -> str:
    """The caller's IP.  Behind a host's proxy (Render, Railway) the real
    address is the first entry of X-Forwarded-For, so trust it only in
    production, where the proxy sets it."""
    if IS_PROD:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------- sliding-window rate limiter
_hits: dict[str, deque] = defaultdict(deque)


def _too_many(key: str, limit: int, window_s: int) -> int:
    """Record a hit for `key`; return 0 if allowed, else seconds until a slot frees up."""
    now = time.monotonic()
    with _lock:
        q = _hits[key]
        while q and now - q[0] >= window_s:
            q.popleft()
        if len(q) >= limit:
            return int(window_s - (now - q[0])) + 1
        q.append(now)
        return 0


def _reject(retry_after: int, message: str):
    raise HTTPException(429, message, headers={"Retry-After": str(retry_after)})


def limit_ip(request: Request, key: str, limit: int, window_s: int = 60):
    wait = _too_many(f"{key}:{client_ip(request)}", limit, window_s)
    if wait:
        _reject(wait, f"Too many requests. Please wait {wait} s and try again.")


def ai_quota(request: Request, user: dict):
    """Per-user limits for the AI endpoints (each call runs the language model)."""
    name = user.get("username", "?")
    wait = _too_many(f"ai-min:{name}", AI_PER_USER_PER_MIN, 60)
    if wait:
        _reject(wait, f"AI request limit reached ({AI_PER_USER_PER_MIN} per minute). Please wait {wait} s.")
    wait = _too_many(f"ai-day:{name}", AI_PER_USER_PER_DAY, 86400)
    if wait:
        _reject(wait, f"Daily AI limit reached ({AI_PER_USER_PER_DAY} requests). Try again tomorrow.")


# ---------------------------------------------------------------- login lockout
_failures: dict[str, list[float]] = defaultdict(list)    # username -> times of recent wrong passwords
_locked_until: dict[str, float] = {}


def check_not_locked(username: str):
    with _lock:
        until = _locked_until.get(username.lower(), 0)
    left = int(until - time.monotonic())
    if left > 0:
        minutes = (left + 59) // 60
        _reject(left, f"Too many failed attempts. This account is locked for {minutes} more minute(s).")


def record_failure(username: str):
    key, now = username.lower(), time.monotonic()
    window = LOGIN_LOCK_MINUTES * 60
    with _lock:
        recent = [t for t in _failures[key] if now - t < window] + [now]
        _failures[key] = recent
        if len(recent) >= LOGIN_MAX_FAILURES:
            _locked_until[key] = now + window
            _failures[key] = []


def record_success(username: str):
    with _lock:
        _failures.pop(username.lower(), None)
        _locked_until.pop(username.lower(), None)
