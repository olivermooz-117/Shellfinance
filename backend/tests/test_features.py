from datetime import timedelta
from unittest.mock import MagicMock

import fakeredis
import pytest

from app import create_app, events
from app.extensions import db
from app.models import AccountSummary, OutboxEvent, User, utcnow

PASSWORD = "correct-horse-battery-staple"


@pytest.fixture()
def app():
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-secret-key-for-shellfinance-tests-32-bytes-minimum",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "REDIS_URL": None,
        "GOOGLE_CLIENT_ID": None,
    })
    app.extensions["redis"] = fakeredis.FakeRedis(decode_responses=True)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def signup(client, email="person@example.com"):
    client.post("/api/auth/register", json={"email": email, "password": PASSWORD})


def open_account(client, amount="100"):
    signup(client)
    client.post("/api/accounts", json={
        "name": "Main", "account_type": "bank", "opening_balance": amount})


def drain():
    while events.process_one():
        pass


def test_sixth_login_attempt_is_blocked(client):
    signup(client)
    bad = {"email": "person@example.com", "password": "wrong-password-here"}
    assert [client.post("/api/auth/login", json=bad).status_code for _ in range(5)] == [401] * 5
    blocked = client.post("/api/auth/login", json=bad)
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0


def test_summary_is_cached_until_worker_updates_it(client):
    open_account(client)
    drain()
    assert client.get("/api/summary").headers["X-Cache"] == "MISS"
    assert client.get("/api/summary").headers["X-Cache"] == "HIT"
    client.post("/api/transactions", json={
        "account_id": 1, "transaction_type": "expense", "amount": "40", "category": "Food"})
    drain()
    fresh = client.get("/api/summary")
    assert fresh.headers["X-Cache"] == "MISS"
    assert fresh.get_json()["totals"]["KES"] == {
        "balance": "60.0000", "income": "0.0000", "expense": "40.0000"}


def test_duplicate_event_does_not_double_count(client):
    open_account(client)
    drain()
    first = OutboxEvent.query.one()
    db.session.add(OutboxEvent(user_id=first.user_id, account_id=first.account_id))
    db.session.commit()
    drain()
    assert db.session.get(AccountSummary, first.account_id).balance == 100


def test_failed_event_backs_off_then_succeeds(client, monkeypatch):
    open_account(client)
    real = events.refresh_summary
    monkeypatch.setattr(events, "refresh_summary", MagicMock(side_effect=RuntimeError))
    start = utcnow()
    assert events.process_one(start)
    assert OutboxEvent.query.one().attempts == 1
    assert not events.process_one(start)
    monkeypatch.setattr(events, "refresh_summary", real)
    assert events.process_one(start + timedelta(seconds=3))
    assert OutboxEvent.query.one().processed_at is not None


def test_event_stops_after_max_attempts(client, monkeypatch):
    open_account(client)
    monkeypatch.setattr(events, "refresh_summary", MagicMock(side_effect=RuntimeError))
    for hour in range(events.MAX_ATTEMPTS):
        assert events.process_one(utcnow() + timedelta(hours=hour + 1))
    assert not events.process_one(utcnow() + timedelta(days=1))
    assert OutboxEvent.query.one().processed_at is None


def fake_google(app, email, verified=True):
    google = MagicMock()
    google.authorize_access_token.return_value = {
        "userinfo": {"sub": "g-1", "email": email, "email_verified": verified}}
    app.extensions["oauth"] = MagicMock(create_client=MagicMock(return_value=google))


def test_google_sign_in_creates_one_user(app, client):
    fake_google(app, "new@example.com")
    for _ in range(2):
        assert client.get("/api/auth/google/callback").status_code == 302
    assert User.query.count() == 1
    assert client.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize("verified,reason", [(True, "account_exists"), (False, "email_unverified")])
def test_google_sign_in_refuses_unsafe_matches(app, client, verified, reason):
    signup(client)
    client.post("/api/auth/logout")
    fake_google(app, "person@example.com", verified)
    response = client.get("/api/auth/google/callback")
    assert reason in response.headers["Location"]
    assert client.get("/api/auth/me").status_code == 401


def test_readiness_reports_redis(client):
    assert client.get("/api/health/ready").get_json()["redis"] == "connected"
