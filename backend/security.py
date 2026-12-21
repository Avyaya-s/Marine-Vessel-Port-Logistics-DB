"""Hosting protections: production switch, CORS origins, rate limits, login
lockout, password re-confirmation (step-up) and the AI on/off switch.

One codebase, two behaviours, chosen by the APP_ENV environment variable:

  APP_ENV unset / development   local use: everything as before, none of the
                                protections below are active
  APP_ENV=production            hosted use: /docs off, internal database
                                details hidden, CORS from ALLOWED_ORIGINS,
                                rate limits, login lockout, step-up, AI off

Each protection can still be switched on or off on its own with an
environment variable (see .env.example), e.g. STEP_UP=true to try the
password popup locally.

The counters live in memory, so they reset when the server restarts and are
per process.  That is enough for one backend instance; several instances would
need a shared store (e.g. Redis) instead.
"""

import os
import threading
import time
import uuid
from collections import defaultdict, deque

import jwt
from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request

from auth import JWT_SECRET, current_user

load_dotenv()

IS_PROD = os.environ.get("APP_ENV", "development").strip().lower() == "production"


def _flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None or not v.strip() else v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


# Comma-separated list of browser origins allowed to call the API.
# Locally the Vite dev server; in production your frontend's URL,
# e.g. ALLOWED_ORIGINS=https://port-logistics.vercel.app
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get(
    "ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()]

# each protection defaults to "on when hosted, off locally"
RATE_LIMITS = _flag("RATE_LIMITS", IS_PROD)
LOGIN_LOCKOUT = _flag("LOGIN_LOCKOUT", IS_PROD)
STEP_UP = _flag("STEP_UP", IS_PROD)
HIDE_DB_ERRORS = _flag("HIDE_DB_ERRORS", IS_PROD)
# the language model runs on a local GPU (Ollama); free hosting has none
AI_ENABLED = _flag("AI_ENABLED", not IS_PROD)

LOGIN_MAX_FAILURES = _int("LOGIN_MAX_FAILURES", 2)        # wrong passwords before a lockout
LOGIN_LOCK_MINUTES = _int("LOGIN_LOCK_MINUTES", 15)       # how long the account (or its actions) stays locked
LOGIN_PER_IP_PER_MIN = _int("LOGIN_PER_IP_PER_MIN", 5)    # login / action-password attempts per IP per minute
AI_PER_USER_PER_MIN = _int("AI_PER_USER_PER_MIN", 3)      # AI calls per user per minute
AI_PER_USER_PER_DAY = _int("AI_PER_USER_PER_DAY", 30)     # same, per user per day
API_PER_IP_PER_MIN = _int("API_PER_IP_PER_MIN", 120)      # every other request, per IP per minute
STEP_UP_SECONDS = _int("STEP_UP_SECONDS", 120)           # an unused action confirmation expires after this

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


def too_many(key: str, limit: int, window_s: int) -> int:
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


def limit_login_ip(request: Request):
    if not RATE_LIMITS:
        return
    wait = too_many(f"login:{client_ip(request)}", LOGIN_PER_IP_PER_MIN, 60)
    if wait:
        _reject(wait, f"Too many login attempts. Please wait {wait} s and try again.")


# ---------------------------------------------------------------- lockout
# Two separate counters per user:
#   "login:<user>"   wrong login passwords   -> the account cannot sign in
#   "action:<user>"  wrong action passwords  -> the user can still sign in and
#                                               look, but cannot change data
_failures: dict[str, list[float]] = defaultdict(list)    # key -> times of recent wrong passwords
_locked_until: dict[str, float] = {}

_LOCK_TEXT = {
    "login": "Too many wrong passwords. This account is locked for {m} more minute(s).",
    "action": "Too many wrong action passwords. Changes are locked for this account for {m} more minute(s).",
}


def check_not_locked(username: str, kind: str = "login"):
    if not LOGIN_LOCKOUT:
        return
    with _lock:
        until = _locked_until.get(f"{kind}:{username.lower()}", 0)
    left = int(until - time.monotonic())
    if left > 0:
        _reject(left, _LOCK_TEXT[kind].format(m=(left + 59) // 60))


def record_failure(username: str, kind: str = "login"):
    if not LOGIN_LOCKOUT:
        return
    key, now = f"{kind}:{username.lower()}", time.monotonic()
    window = LOGIN_LOCK_MINUTES * 60
    with _lock:
        recent = [t for t in _failures[key] if now - t < window] + [now]
        _failures[key] = recent
        if len(recent) >= LOGIN_MAX_FAILURES:
            _locked_until[key] = now + window
            _failures[key] = []


def record_success(username: str, kind: str = "login"):
    key = f"{kind}:{username.lower()}"
    with _lock:
        _failures.pop(key, None)
        _locked_until.pop(key, None)


# ---------------------------------------------------------------- step-up (re-enter password)
# After the user enters their ACTION password (a second password, different
# from the login password; see manage_users.py), the server hands out a short-lived
# "step-up" token.  The browser sends it in the X-Step-Up header; endpoints
# that change data (or run the language model) require it.  A stolen login
# token alone is then not enough to change anything.
#
# One confirmation = one action: every token carries a unique id (jti) and
# the server refuses an id it has already accepted, so the next action asks
# for the action password again.  An unused token also expires after
# STEP_UP_SECONDS.
STEP_UP_HEADER = "X-Step-Up"
STEP_UP_REQUIRED = "step_up_required"     # detail code the frontend reacts to


_used_step_ups: dict[str, int] = {}       # jti -> expiry (epoch s) of tokens already spent


def make_step_up_token(username: str) -> tuple[str, int]:
    exp = int(time.time()) + STEP_UP_SECONDS
    claims = {"sub": username, "typ": "step_up", "exp": exp, "jti": uuid.uuid4().hex}
    return jwt.encode(claims, JWT_SECRET, algorithm="HS256"), exp


def _spend(jti: str, exp: int) -> bool:
    """Mark a step-up token as used; False if it was used before."""
    now = int(time.time())
    with _lock:
        for k in [k for k, e in _used_step_ups.items() if e < now]:   # forget expired ids
            del _used_step_ups[k]
        if jti in _used_step_ups:
            return False
        _used_step_ups[jti] = exp
        return True


def _step_up_ok(request: Request, username: str) -> bool:
    raw = request.headers.get(STEP_UP_HEADER)
    if not raw:
        return False
    try:
        claims = jwt.decode(raw, JWT_SECRET, algorithms=["HS256"])
    except jwt.InvalidTokenError:          # includes expired
        return False
    # typ stops a normal login token being passed off as a step-up token
    if claims.get("typ") != "step_up" or claims.get("sub") != username or not claims.get("jti"):
        return False
    return _spend(claims["jti"], claims["exp"])          # single use


def require_step_up(request: Request, user: dict = Depends(current_user)):
    """Dependency for data-changing endpoints.  428 = 'confirm your password first'."""
    if STEP_UP and not _step_up_ok(request, user["username"]):
        raise HTTPException(428, STEP_UP_REQUIRED)


# ---------------------------------------------------------------- AI endpoints
def require_ai_enabled(request: Request, user: dict = Depends(current_user)):
    """AI switched on.  Used alone for HS suggestions: a read-only embedding
    lookup that the upload form calls on every edit, so it asks for no action
    password and has no per-minute quota."""
    if not AI_ENABLED:
        raise HTTPException(503, "AI features (questions, document reading, HS suggestions) are switched off "
                                 "on the hosted version: they need the local language model. "
                                 "They are shown in the local demo.")


def require_ai(request: Request, user: dict = Depends(current_user)):
    """Dependency for endpoints that run the chat model (Ask, B/L extraction):
    AI switched on, action password confirmed, plus per-user limits."""
    require_ai_enabled(request, user)
    require_step_up(request, user)
    if RATE_LIMITS:
        name = user["username"]
        wait = too_many(f"ai-min:{name}", AI_PER_USER_PER_MIN, 60)
        if wait:
            _reject(wait, f"AI request limit reached ({AI_PER_USER_PER_MIN} per minute). Please wait {wait} s.")
        wait = too_many(f"ai-day:{name}", AI_PER_USER_PER_DAY, 86400)
        if wait:
            _reject(wait, f"Daily AI limit reached ({AI_PER_USER_PER_DAY} requests). Try again tomorrow.")
