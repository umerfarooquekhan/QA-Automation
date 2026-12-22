"""api/routes/auth.py - accounts.

POST /api/auth/signup    {email, password, name}   create an account (with the free credits) and log in
POST /api/auth/login     {email, password}
POST /api/auth/logout
POST /api/auth/verify    {token}                   the emailed link was opened: confirm the address, give the credits
POST /api/auth/resend                              send the confirmation email again
GET  /api/auth/config    public: accounts on/off and the free credits of a new account
GET  /api/auth/me        who is logged in, and the workspace's credits (200 with user=null when accounts are off)
GET  /api/auth/credits   the last changes to the credits
"""
from __future__ import annotations

import ipaddress
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from api.deps import base_store, current_user, get_settings
from api.services import ratelimit
from api.services.auth import SESSION_COOKIE, SESSION_DAYS, Accounts, AuthError
from api.services.credits import Credits, settle_finished
from api.services.mailer import MailError, smtp_mailer, verification_email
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
    is_operator: bool = False              # runs this server: Settings shows the system status
    email_verified: bool = True            # False: the app waits for the emailed link (no credits yet)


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
    if not settings.auth_required:
        return MeOut(auth_required=False, is_operator=True)
    if user is None:
        return MeOut(auth_required=True)
    settle_finished(store.db, user["workspace_id"])
    owner = settings.owner_email.strip().lower()
    verified = Accounts.is_verified(user)
    return MeOut(auth_required=True, user=UserOut(**Accounts.public(user)),
                 credits=Credits(store.db, user["workspace_id"]).balance(),
                 is_operator=verified and bool(owner) and (user.get("email") or "").strip().lower() == owner,
                 email_verified=verified)


def client_ip(request: Request, settings: ApiSettings) -> str:
    """The visitor's address for the sign-up limit.

    X-Forwarded-For is a header anyone can write, so it is believed only when the request reached us through
    a reverse proxy we can trust: TRUST_PROXY=1, or the connection itself comes from this machine / a private
    address (that can only be our own proxy - without this every visitor would count as the proxy's one IP
    and the limit would lock everybody out). The LAST entry is used: it is the one our proxy added; earlier
    entries were sent by the client."""
    peer = (request.client.host if request.client else "") or "unknown"
    behind_proxy = settings.trust_proxy
    if not behind_proxy:
        try:
            behind_proxy = not ipaddress.ip_address(peer).is_global
        except ValueError:
            behind_proxy = False
    if behind_proxy:
        hops = [h.strip() for h in (request.headers.get("x-forwarded-for") or "").split(",") if h.strip()]
        if hops:
            return hops[-1][:64]
    return peer


def _send_verification(request: Request, settings: ApiSettings, acc: Accounts, user: dict) -> bool:
    """Email the confirmation link. False when it could not be sent (the user can ask again)."""
    send = getattr(request.app.state, "mailer", None) or smtp_mailer(settings)
    subject, text = verification_email(settings.app_url, acc.new_email_token(user), settings.free_credits)
    try:
        send(user["email"], subject, text)
        return True
    except MailError as exc:
        print(f"[auth] could not send the confirmation email: {exc}", flush=True)
        return False


def _fail(exc: AuthError):
    raise HTTPException(status_code=exc.status, detail=str(exc)) from None


class AuthConfig(BaseModel):
    auth_required: bool
    free_credits: int
    email_verification: bool = False       # the free credits come after the emailed link is opened


@router.get("/config", response_model=AuthConfig)
def auth_config(settings: ApiSettings = Depends(get_settings)) -> AuthConfig:
    """Public: what the sign-up page needs before anyone is logged in."""
    return AuthConfig(auth_required=settings.auth_required, free_credits=settings.free_credits if settings.auth_required else 0,
                      email_verification=settings.auth_required and settings.email_verification)


@router.post("/signup", status_code=201, response_model=MeOut)
def signup(body: SignupIn, request: Request, response: Response, store: ApiStore = Depends(base_store),
           settings: ApiSettings = Depends(get_settings)) -> MeOut:
    if not settings.auth_required:
        raise HTTPException(status_code=400, detail="Accounts are turned off on this server (AUTH_REQUIRED=0)")
    acc = Accounts(store.db)
    ip_key = f"signup:{client_ip(request, settings)}"
    if not ratelimit.allowed(store.db, ip_key, settings.signup_ip_limit, 24 * 3600):
        raise HTTPException(status_code=429, detail="Too many new accounts from this network today. Try again tomorrow.")
    try:
        user = acc.signup(body.email, body.password.get_secret_value(), body.name,
                          owner_email=settings.owner_email, free_credits=settings.free_credits,
                          verify_email=settings.email_verification)
    except AuthError as exc:
        _fail(exc)
    if settings.signup_ip_limit > 0:
        ratelimit.record(store.db, ip_key)
    if settings.email_verification:
        ratelimit.record(store.db, f"verify-mail:{user['_id']}")
        _send_verification(request, settings, acc, user)
    _set_cookie(response, request, settings, acc.new_session(user))
    return _me(store, settings, user)


class VerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=10, max_length=200)


class Sent(BaseModel):
    sent: bool


@router.post("/verify", response_model=MeOut)
def verify_email(body: VerifyIn, request: Request, response: Response, store: ApiStore = Depends(base_store),
                 settings: ApiSettings = Depends(get_settings)) -> MeOut:
    """The link from the email. Works without being logged in (the email is often opened on another device);
    opening it also logs this browser in."""
    acc = Accounts(store.db)
    try:
        user = acc.confirm_email(body.token)
    except AuthError as exc:
        _fail(exc)
    _set_cookie(response, request, settings, acc.new_session(user))
    return _me(store, settings, user)


@router.post("/resend", response_model=Sent)
def resend_verification(request: Request, store: ApiStore = Depends(base_store),
                        settings: ApiSettings = Depends(get_settings)) -> Sent:
    user = current_user(request)
    if Accounts.is_verified(user):
        return Sent(sent=False)
    if not ratelimit.take(store.db, f"verify-mail:{user['_id']}", 4, 3600):
        raise HTTPException(status_code=429, detail="We already sent it a few times. Check your spam folder, or try again in an hour.")
    if not _send_verification(request, settings, Accounts(store.db), user):
        raise HTTPException(status_code=503, detail="The email could not be sent right now. Try again in a few minutes.")
    return Sent(sent=True)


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
