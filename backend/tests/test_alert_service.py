"""Alert service rules with a fake repository (API-05, docs/alerts.md section 2).

The database side is in test_alert_endpoints_db.py.
"""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest

from app.core.config import Settings
from app.core.errors import ApiError
from app.core.tokens import is_well_formed, token_hash, unsubscribe_token
from app.repositories.alerts import SavedPending
from app.schemas.alerts import AlertSubscribeRequest
from app.services import alert_service
from app.services.email import EmailSendError, memory_backend, sender
from conftest import FakeAlertRepo

SECRET = "s" * 40
EMAIL = "someone@example.com"


@pytest.fixture(autouse=True)
def alert_settings(monkeypatch):
    settings = Settings(
        _env_file=None,
        email_backend="memory",
        environment="development",
        alerts_token_secret=SECRET,
        alerts_frontend_base_url="https://map.example",
        alerts_api_base_url="https://api.example",
    )
    monkeypatch.setattr(alert_service, "get_settings", lambda: settings)
    monkeypatch.setattr(sender, "get_settings", lambda: settings)
    memory_backend.outbox.clear()
    yield
    memory_backend.outbox.clear()


def run_now(func, *args):
    func(*args)


def subscribe(repo, defer=run_now, **body):
    request = AlertSubscribeRequest(email=EMAIL, **(body or {"zip": "95928"}))
    return alert_service.subscribe(repo, request, defer)


def token_in(url: str, marker: str) -> str:
    token = url.split(marker, 1)[1].split()[0]
    assert is_well_formed(token)
    return token


def test_subscribe_sends_one_confirmation_with_fragment_and_one_click_links():
    repo = FakeAlertRepo(SavedPending("sub-1", "ZIP 95928", "sub-1"))
    assert subscribe(repo) == {"status": "pending_confirmation"}

    [message] = memory_backend.outbox
    assert message.to == EMAIL
    assert "ZIP 95928" in message.subject
    confirm = token_in(message.text, "https://map.example/alerts/confirm#token=")
    assert repo.signups[0].confirm_hash == token_hash(confirm)
    # List-Unsubscribe is the only link with ?token=, and it unsubscribes this row.
    assert message.unsubscribe_url == (
        f"https://api.example/api/v1/alerts/unsubscribe?token={unsubscribe_token(SECRET, 'sub-1')}"
    )
    assert "?token=" not in message.text and "?token=" not in message.html
    assert repo.recorded == [("sub-1", True, None)]


def test_the_email_is_deferred_until_after_the_response():
    deferred = []
    repo = FakeAlertRepo(SavedPending("sub-1", "ZIP 95928", "sub-1"))
    assert subscribe(repo, defer=lambda func, *args: deferred.append((func, args))) == {
        "status": "pending_confirmation"
    }
    assert not memory_backend.outbox and not repo.recorded  # nothing sent inside the request
    [(func, args)] = deferred
    func(*args)
    assert len(memory_backend.outbox) == 1


def test_a_replacing_signup_links_to_the_active_rows_unsubscribe():
    repo = FakeAlertRepo(SavedPending("pending-2", "ZIP 95928", "active-1"))
    subscribe(repo)
    [message] = memory_backend.outbox
    assert message.unsubscribe_url.endswith(f"?token={unsubscribe_token(SECRET, 'active-1')}")
    assert repo.recorded == [("pending-2", True, None)]  # recorded against the pending row


def test_subscribe_passes_the_rules_and_a_new_rows_unsubscribe_hash():
    repo = FakeAlertRepo()
    subscribe(repo, lat=39.7285, lon=-121.8375)
    [signup] = repo.signups
    assert signup.email == EMAIL
    assert (signup.point.lat, signup.point.lon) == (39.7285, -121.8375)
    assert signup.expires_at - signup.now == timedelta(hours=48)
    assert (signup.send_limit, signup.send_window) == (3, timedelta(hours=24))
    assert signup.new_unsubscribe_hash == token_hash(unsubscribe_token(SECRET, signup.new_id))


def test_nothing_to_send_is_the_same_202_and_sends_nothing():
    repo = FakeAlertRepo(saved=None)  # rate-limited, or already active for the cell
    assert subscribe(repo) == {"status": "pending_confirmation"}
    assert not memory_backend.outbox
    assert not repo.recorded


def test_outside_california_is_404_before_the_repository():
    repo = FakeAlertRepo()
    with pytest.raises(ApiError) as err:
        subscribe(repo, lat=45.52, lon=-122.68)
    assert (err.value.status, err.value.code) == (404, "out_of_scope")
    assert not repo.signups


def test_a_failed_confirmation_email_is_recorded_and_still_202(monkeypatch, caplog):
    def fail(message):
        raise EmailSendError("SMTP delivery failed (ConnectionRefusedError)")

    monkeypatch.setattr(alert_service.email, "send", fail)
    repo = FakeAlertRepo(SavedPending("sub-1", "ZIP 95928", "sub-1"))
    with caplog.at_level(logging.DEBUG):
        assert subscribe(repo) == {"status": "pending_confirmation"}
    assert repo.recorded == [("sub-1", False, "SMTP delivery failed (ConnectionRefusedError)")]
    assert EMAIL not in caplog.text and "example.com" not in caplog.text


def test_no_email_or_token_is_logged(caplog):
    repo = FakeAlertRepo(SavedPending("sub-1", "ZIP 95928", "sub-1"))
    with caplog.at_level(logging.DEBUG):
        subscribe(repo)
        alert_service.confirm(repo, "A" * 43)
        alert_service.unsubscribe(repo, "B" * 43)
    [message] = memory_backend.outbox
    confirm = token_in(message.text, "#token=")
    for secret_value in (EMAIL, confirm, "A" * 43, "B" * 43, unsubscribe_token(SECRET, "sub-1")):
        assert secret_value not in caplog.text


@pytest.mark.parametrize(
    ("outcome", "status", "code"),
    [("unknown", 404, "invalid_token"), ("expired", 410, "token_expired")],
)
def test_confirm_errors(outcome, status, code):
    with pytest.raises(ApiError) as err:
        alert_service.confirm(FakeAlertRepo(outcome=outcome), "A" * 43)
    assert (err.value.status, err.value.code) == (status, code)
    assert "A" * 43 not in err.value.message


@pytest.mark.parametrize("outcome", ["confirmed", "already_confirmed"])
def test_confirm_looks_up_the_token_hash(outcome):
    repo = FakeAlertRepo(outcome=outcome)
    assert alert_service.confirm(repo, "A" * 43) == {"status": outcome}
    assert repo.confirmed == [token_hash("A" * 43)]


@pytest.mark.parametrize("token", ["", "short", "A" * 42, "A" * 44, "A" * 42 + "=", "A" * 42 + "+"])
def test_malformed_tokens_are_404_without_a_lookup(token):
    repo = FakeAlertRepo()
    for call in (alert_service.confirm, alert_service.unsubscribe):
        with pytest.raises(ApiError) as err:
            call(repo, token)
        assert (err.value.status, err.value.code) == (404, "invalid_token")
    assert not repo.confirmed and not repo.unsubscribed


def test_unsubscribe_is_idempotent_and_deletes_by_hash():
    repo = FakeAlertRepo()
    for _ in range(2):
        assert alert_service.unsubscribe(repo, "B" * 43) == {"status": "unsubscribed"}
    assert repo.unsubscribed == [token_hash("B" * 43)] * 2


def test_purge_expired_pending_delegates():
    assert alert_service.purge_expired_pending(FakeAlertRepo()) == 2
