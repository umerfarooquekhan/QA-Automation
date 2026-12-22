"""Free credits and AI calls can not be collected by a script:
- with email verification on, a new account gets nothing (no credits, no access) until the emailed link is opened
- the link works once, expires, and a newer link replaces the older one
- sign-ups per IP address and assistant messages per workspace are limited
"""
from __future__ import annotations

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.services.auth import _now
from api.services.mailer import MailError
from api.tests.conftest import VALID_RUN
from api.tests.test_accounts import PW, _settings


@pytest.fixture
def outbox():
    return []


@pytest.fixture
def make(store, outbox):
    made = []

    def _make(**kw) -> TestClient:
        fail = kw.pop("mail_fails", False)

        def mailer(to, subject, text):
            if fail:
                raise MailError("smtp down")
            outbox.append((to, subject, text))

        base = dict(email_verification=True, app_url="https://app.proofrun.test")
        base.update(kw)
        c = TestClient(create_app(store=store, settings=_settings(**base), mailer=mailer))
        c.__enter__()
        made.append(c)
        return c
    yield _make
    for c in made:
        c.__exit__(None, None, None)


def _token(outbox) -> str:
    return re.search(r"verify-email\?token=([\w-]+)", outbox[-1][2]).group(1)


def _signup(c, email="ann@example.com"):
    return c.post("/api/auth/signup", json={"email": email, "password": PW, "name": "Ann"})


def test_new_account_gets_nothing_until_the_link_is_opened(make, outbox, store):
    c = make()
    assert c.get("/api/auth/config").json()["email_verification"] is True
    me = _signup(c).json()
    assert me["email_verified"] is False and me["credits"] == 0
    assert outbox[0][0] == "ann@example.com" and "https://app.proofrun.test/verify-email?token=" in outbox[0][2]

    # logged in, but the workspace is closed: no runs, no overview, no assistant
    for call in (lambda: c.get("/api/overview"), lambda: c.get("/api/runs"),
                 lambda: c.post("/api/runs", json=VALID_RUN), lambda: c.get("/api/assistant/thread")):
        r = call()
        assert r.status_code == 403 and "email" in r.json()["detail"].lower()
    assert store.runs.count_documents({}) == 0

    done = c.post("/api/auth/verify", json={"token": _token(outbox)})
    assert done.status_code == 200 and done.json()["email_verified"] is True and done.json()["credits"] == 100
    assert c.get("/api/overview").status_code == 200
    assert c.get("/api/auth/credits").json()[0]["delta"] == 100


def test_link_gives_the_credits_only_once(make, outbox):
    c = make()
    _signup(c)
    token = _token(outbox)
    assert c.post("/api/auth/verify", json={"token": token}).json()["credits"] == 100
    again = c.post("/api/auth/verify", json={"token": token})
    assert again.status_code == 400                                   # the token is used up
    assert c.get("/api/auth/me").json()["credits"] == 100             # and no second grant


def test_link_works_on_another_device_and_logs_it_in(make, outbox):
    c, phone = make(), make()
    _signup(c)
    r = phone.post("/api/auth/verify", json={"token": _token(outbox)})
    assert r.status_code == 200 and r.json()["user"]["email"] == "ann@example.com"
    assert phone.get("/api/auth/me").json()["email_verified"] is True
    assert c.get("/api/auth/me").json()["email_verified"] is True     # the first browser is unlocked too


def test_bad_expired_and_replaced_links(make, outbox, store):
    c = make()
    _signup(c)
    first = _token(outbox)
    assert c.post("/api/auth/verify", json={"token": "x" * 43}).status_code == 400
    assert c.post("/api/auth/resend").json() == {"sent": True}
    second = _token(outbox)
    assert second != first
    assert c.post("/api/auth/verify", json={"token": first}).status_code == 400      # replaced by the newer link
    store.db["users"].update_one({"email": "ann@example.com"}, {"$set": {"verify_expires_at": _now() - timedelta(minutes=1)}})
    r = c.post("/api/auth/verify", json={"token": second})
    assert r.status_code == 400 and "expired" in r.json()["detail"]
    assert c.get("/api/auth/me").json()["credits"] == 0


def test_resend_is_limited_and_needs_a_login(make, outbox):
    c = make()
    assert c.post("/api/auth/resend").status_code == 401
    _signup(c)
    codes = [c.post("/api/auth/resend").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]                         # 1 at sign-up + 3 more per hour
    assert len(outbox) == 4


def test_signup_survives_a_mail_outage(make, outbox):
    c = make(mail_fails=True)
    r = _signup(c)
    assert r.status_code == 201 and r.json()["email_verified"] is False   # the account exists, the link can be asked again
    assert c.post("/api/auth/resend").status_code == 503


def test_owner_email_gives_nothing_before_verification(make, outbox, store):
    """Before: whoever signed up first with OWNER_EMAIL got the old 'default' workspace and the system status."""
    store.runs.insert_one({"start_url": "http://old.example/", "status": "completed"})     # data from before accounts
    c = make(owner_email="boss@example.com")
    me = _signup(c, "boss@example.com").json()
    assert me["is_operator"] is False
    assert c.get("/api/runs").status_code == 403
    assert set(c.get("/api/health").json()) == {"worker_online"}
    me = c.post("/api/auth/verify", json={"token": _token(outbox)}).json()
    assert me["is_operator"] is True and len(c.get("/api/runs").json()) == 1


def test_signups_per_ip_are_limited(make):
    c = make(email_verification=False, signup_ip_limit=3)
    codes = [_signup(c, f"u{i}@example.com").status_code for i in range(5)]
    assert codes == [201, 201, 201, 429, 429]
    assert _signup(c, "not-an-email").status_code == 429              # refused before anything else is looked at


def test_failed_signups_do_not_use_up_the_limit(make):
    c = make(email_verification=False, signup_ip_limit=2)
    assert _signup(c, "not-an-email").status_code == 422
    assert [_signup(c, f"u{i}@example.com").status_code for i in range(3)] == [201, 201, 429]


def test_forwarded_ip_is_believed_only_behind_our_proxy(make):
    plain = make(email_verification=False, signup_ip_limit=1)
    hdr = lambda ip: {"X-Forwarded-For": ip}      # noqa: E731
    post = lambda c, i, ip: c.post("/api/auth/signup", headers=hdr(ip),      # noqa: E731
                                   json={"email": f"f{i}@example.com", "password": PW, "name": "F"}).status_code
    assert [post(plain, 1, "1.1.1.1"), post(plain, 2, "2.2.2.2")] == [201, 429]      # the header is ignored
    proxied = make(email_verification=False, signup_ip_limit=1, trust_proxy=True)
    assert [post(proxied, 3, "3.3.3.3"), post(proxied, 4, "4.4.4.4"), post(proxied, 5, "4.4.4.4")] == [201, 201, 429]


def test_forwarded_ip_uses_the_entry_our_proxy_added(make):
    """A client can send its own X-Forwarded-For; the proxy appends the real address at the end."""
    c = make(email_verification=False, signup_ip_limit=1, trust_proxy=True)
    post = lambda i, xff: c.post("/api/auth/signup", headers={"X-Forwarded-For": xff},      # noqa: E731
                                 json={"email": f"s{i}@example.com", "password": PW, "name": "S"}).status_code
    assert post(1, "9.9.9.9") == 201
    assert post(2, "1.2.3.4, 9.9.9.9") == 429          # a made-up first entry does not hide the real address
    assert post(3, "9.9.9.9, 8.8.4.4") == 201          # really another visitor


def test_a_local_reverse_proxy_is_recognised_without_configuration(store):
    """nginx on the same machine: every request arrives from 127.0.0.1. The limit must count the visitors,
    not lock everybody out after the first few sign-ups."""
    app = create_app(store=store, settings=_settings(email_verification=False, signup_ip_limit=1))
    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        post = lambda i, ip: c.post("/api/auth/signup", headers={"X-Forwarded-For": ip},      # noqa: E731
                                    json={"email": f"p{i}@example.com", "password": PW, "name": "P"}).status_code
        assert [post(1, "5.5.5.5"), post(2, "6.6.6.6"), post(3, "6.6.6.6")] == [201, 201, 429]


def test_without_verification_everything_is_as_before(make, outbox):
    c = make(email_verification=False)
    me = _signup(c).json()
    assert me["email_verified"] is True and me["credits"] == 100 and outbox == []
    assert c.get("/api/overview").status_code == 200


def test_accounts_from_before_verification_keep_working(make, store):
    c = make(email_verification=False)
    _signup(c)
    store.db["users"].update_one({"email": "ann@example.com"}, {"$unset": {"email_verified": ""}})   # an old account
    strict = make()                                                                                   # verification now on
    r = strict.post("/api/auth/login", json={"email": "ann@example.com", "password": PW})
    assert r.json()["email_verified"] is True and strict.get("/api/overview").status_code == 200


def test_assistant_messages_per_hour_are_limited(store):
    from api.tests.test_assistant import ScriptedModel, say
    model = ScriptedModel([say("one"), say("two"), say("three")])
    app = create_app(store=store, settings=_settings(auth_required=False, assistant_hourly_limit=2),
                     assistant_model=lambda: model)
    with TestClient(app) as c:
        codes = [c.post("/api/assistant/messages", json={"text": "hi"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
