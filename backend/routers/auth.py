from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

import security
from auth import check_action_password, check_login, current_user, has_action_password, make_token

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/login")
def login(body: LoginRequest, request: Request):
    username = body.username.strip()
    # hosted only (no-ops locally): attempts per IP, then per-account lockout
    security.limit_login_ip(request)
    security.check_not_locked(username, "login")
    user = check_login(username, body.password)
    if not user:
        security.record_failure(username, "login")
        # same message for "no such user" and "wrong password": don't reveal which
        raise HTTPException(401, "Wrong username or password.")
    security.record_success(username, "login")
    return {"token": make_token(user), "user": user}


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return user


class StepUpRequest(BaseModel):
    password: str


@router.get("/config")
def config():
    """What the frontend should expect (no secrets): whether actions ask for
    the password again, and whether the AI features are available."""
    return {"step_up": security.STEP_UP, "ai_enabled": security.AI_ENABLED,
            "step_up_per_action": True}


@router.post("/step-up")
def step_up(body: StepUpRequest, request: Request, user: dict = Depends(current_user)):
    """Enter the ACTION password (not the login password) before a data-
    changing action.  Returns a single-use step-up token for that one action;
    the browser sends it in the X-Step-Up header.  Wrong action passwords have their own
    lockout: the user can still sign in and look, but not change anything."""
    username = user["username"]
    security.limit_login_ip(request)
    security.check_not_locked(username, "action")
    if not has_action_password(username):
        raise HTTPException(403, "No action password is set for this account. "
                                 "Ask the administrator to set one (manage_users.py set-action).")
    if not check_action_password(username, body.password):
        security.record_failure(username, "action")
        # 403, not 401: the login itself is still valid, only this password was wrong
        raise HTTPException(403, "Wrong action password.")
    security.record_success(username, "action")
    token, exp = security.make_step_up_token(username)
    return {"step_up_token": token, "expires_at": exp}
