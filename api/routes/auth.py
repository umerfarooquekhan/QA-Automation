"""api/routes/auth.py - accounts.

POST /api/auth/signup    {email, password, name}   create an account (with the free credits) and log in
POST /api/auth/login     {email, password}
POST /api/auth/logout
GET  /api/auth/config    public: accounts on/off and the free credits of a new account
GET  /api/auth/me        who is logged in, and the workspace's credits (200 with user=null when accounts are off)
GET  /api/auth/credits   the last changes to the credits
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from api.deps import base_store, current_user, get_settings
from api.services.auth import SESSION_COOKIE, SESSION_DAYS, Accounts, AuthError
from api.services.credits import Credits, settle_finished
from api.services.run_store import ApiStore
from api.services.serialize import utc
from api.settings import ApiSettings

router = APIRouter(prefix="/api/auth", tags=["auth"])


class SignupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=200)
    password: SecretStr
    name: str = Field("", max_length=80)


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=200)
    password: SecretStr


class UserOut(BaseModel):
    id: str
    email: str
    name: str
    workspace_id: str


class MeOut(BaseModel):
    auth_required: bool
    user: Optional[UserOut] = None
    credits: Optional[int] = None          # None = no limit (accounts off)


class LedgerLine(BaseModel):
    delta: int
    reason: str
    balance: int
    at: Optional[datetime] = None


def _secure(request: Request, settings: ApiSettings) -> bool:
    if settings.cookie_secure in {"1", "true", "yes", "on"}:
        return True
    if settings.cookie_secure in {"0", "false", "no", "off"}:
        return False
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    return proto == "https"


def _set_cookie(response: Response, request: Request, settings: ApiSettings, token: str) -> None:
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax",
                        secure=_secure(request, settings), path="/")


def _me(store: ApiStore, settings: ApiSettings, user: Optional[dict]) -> MeOut:
    if not settings.auth_required or user is None:
        return MeOut(auth_required=settings.auth_required)
    settle_finished(store.db, user["workspace_id"])
    return MeOut(auth_required=True, user=UserOut(**Accounts.public(user)),
                 credits=Credits(store.db, user["workspace_id"]).balance())


def _fail(exc: AuthError):
    raise HTTPException(status_code=exc.status, detail=str(exc)) from None


class AuthConfig(BaseModel):
    auth_required: bool
    free_credits: int


@router.get("/config", response_model=AuthConfig)
def auth_config(settings: ApiSettings = Depends(get_settings)) -> AuthConfig:
    """Public: what the sign-up page needs before anyone is logged in."""
    return AuthConfig(auth_required=settings.auth_required, free_credits=settings.free_credits if settings.auth_required else 0)


@router.post("/signup", status_code=201, response_model=MeOut)
def signup(body: SignupIn, request: Request, response: Response, store: ApiStore = Depends(base_store),
           settings: ApiSettings = Depends(get_settings)) -> MeOut:
    if not settings.auth_required:
        raise HTTPException(status_code=400, detail="Accounts are turned off on this server (AUTH_REQUIRED=0)")
    acc = Accounts(store.db)
    try:
        user = acc.signup(body.email, body.password.get_secret_value(), body.name,
                          owner_email=settings.owner_email, free_credits=settings.free_credits)
    except AuthError as exc:
        _fail(exc)
    _set_cookie(response, request, settings, acc.new_session(user))
    return _me(store, settings, user)


@router.post("/login", response_model=MeOut)
def login(body: LoginIn, request: Request, response: Response, store: ApiStore = Depends(base_store),
          settings: ApiSettings = Depends(get_settings)) -> MeOut:
    if not settings.auth_required:
        raise HTTPException(status_code=400, detail="Accounts are turned off on this server (AUTH_REQUIRED=0)")
    acc = Accounts(store.db)
    try:
        user = acc.login(body.email, body.password.get_secret_value())
    except AuthError as exc:
        _fail(exc)
    _set_cookie(response, request, settings, acc.new_session(user))
    return _me(store, settings, user)


@router.post("/logout", status_code=204)
def logout(request: Request, store: ApiStore = Depends(base_store)) -> Response:
    Accounts(store.db).end_session(request.cookies.get(SESSION_COOKIE))
    resp = Response(status_code=204)
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


@router.get("/me", response_model=MeOut)
def me(request: Request, store: ApiStore = Depends(base_store), settings: ApiSettings = Depends(get_settings)) -> MeOut:
    if not settings.auth_required:
        return _me(store, settings, None)
    return _me(store, settings, current_user(request))


@router.get("/credits", response_model=list[LedgerLine])
def credit_history(request: Request, store: ApiStore = Depends(base_store),
                   settings: ApiSettings = Depends(get_settings)) -> list[LedgerLine]:
    if not settings.auth_required:
        return []
    user = current_user(request)
    return [LedgerLine(delta=l["delta"], reason=l["reason"], balance=l["balance"], at=utc(l.get("at")))
            for l in Credits(store.db, user["workspace_id"]).history()]
