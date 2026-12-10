"""Hardening tests for canonical hashing, race guards, proxy trust, and resilience."""

from datetime import timedelta
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.drafting import compute_approved_hash
from app.guard import PER_DOMAIN_HOURLY_CAP, check_send_guard
from app.models import (
    Campaign,
    Company,
    Contact,
    Message,
    Target,
    User,
    utc_now,
)
from app.search import TavilySearchClient
from app.security import get_client_ip_from_scope, validate_host_header


def _login_and_csrf(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    sess = client.get("/api/session")
    assert sess.status_code == 200
    return {"X-CSRF-Token": sess.json()["csrf_token"]}


def test_canonical_hash_prevents_delimiter_collision_and_normalizes_crlf() -> None:
    h1 = compute_approved_hash("a@b.c", "d", "ef")
    h2 = compute_approved_hash("a@b.c", "de", "f")
    assert h1 != h2

    h_lf = compute_approved_hash("a@b.c", "Subj", "Line1\nLine2")
    h_crlf = compute_approved_hash("a@b.c", "Subj", "Line1\r\nLine2")
    assert h_lf == h_crlf


def test_approve_refuses_sent_or_discarded_message(
    client: TestClient,
    db: Session,
    organizer_user: User,
    test_campaign: Campaign,
) -> None:
    company = Company(name="Acme Corp", domain="acme.com")
    db.add(company)
    db.flush()
    contact = Contact(company_id=company.id, name="Jane", email="jane@acme.com", is_valid=True)
    db.add(contact)
    db.flush()
    target = Target(
        campaign_id=test_campaign.id,
        company_id=company.id,
        owner_id=organizer_user.id,
        status="contacted",
    )
    db.add(target)
    db.flush()

    sent_msg = Message(
        target_id=target.id,
        contact_id=contact.id,
        direction="out",
        kind="first",
        subject="Hello",
        body="Body text",
        status="sent",
    )
    db.add(sent_msg)
    db.commit()

    headers = _login_and_csrf(client, organizer_user.email, "organizer_pass123")
    resp = client.post(f"/api/messages/{sent_msg.id}/approve", headers=headers)
    assert resp.status_code == 400
    assert "sent" in resp.json()["detail"].lower()


def test_convert_suggested_reply_prevents_duplicate_inflight_draft(
    client: TestClient,
    db: Session,
    organizer_user: User,
    test_campaign: Campaign,
) -> None:
    company = Company(name="Beta Inc", domain="beta.io")
    db.add(company)
    db.flush()
    contact = Contact(company_id=company.id, name="Bob", email="bob@beta.io", is_valid=True)
    db.add(contact)
    db.flush()
    target = Target(
        campaign_id=test_campaign.id,
        company_id=company.id,
        owner_id=organizer_user.id,
        status="interested",
    )
    db.add(target)
    db.flush()

    existing_draft = Message(
        target_id=target.id,
        contact_id=contact.id,
        direction="out",
        kind="first",
        subject="Existing draft",
        body="Draft body",
        status="draft",
    )
    incoming = Message(
        target_id=target.id,
        contact_id=contact.id,
        direction="in",
        kind="reply",
        subject="Re: Sponsorship",
        body="Interested!",
        status="received",
        suggested_reply="Thanks! Here is our calendar link.",
    )
    db.add_all([existing_draft, incoming])
    db.commit()

    headers = _login_and_csrf(client, organizer_user.email, "organizer_pass123")
    resp = client.post(f"/api/messages/{incoming.id}/suggested-reply", json={}, headers=headers)
    assert resp.status_code == 409


def test_guard_enforces_per_domain_hourly_cap(
    db: Session,
    organizer_user: User,
    test_campaign: Campaign,
) -> None:
    company = Company(name="MegaCorp", domain="megacorp.com")
    db.add(company)
    db.flush()
    contact = Contact(
        company_id=company.id, name="Alice", email="alice@megacorp.com", is_valid=True
    )
    db.add(contact)
    db.flush()
    target = Target(
        campaign_id=test_campaign.id,
        company_id=company.id,
        owner_id=organizer_user.id,
        status="not_contacted",
    )
    db.add(target)
    db.flush()

    now = utc_now().replace(hour=5, minute=0, second=0, microsecond=0)  # 10:30 IST
    while now.weekday() >= 5:
        now += timedelta(days=1)

    for i in range(PER_DOMAIN_HOURLY_CAP):
        db.add(
            Message(
                target_id=target.id,
                contact_id=contact.id,
                direction="out",
                kind="first",
                subject=f"Subj {i}",
                body=f"Body {i}",
                status="sent",
                sent_at=now - timedelta(minutes=10),
            )
        )

    pending = Message(
        target_id=target.id,
        contact_id=contact.id,
        direction="out",
        kind="first",
        subject="Next",
        body="Next body",
        status="approved",
        approved_by=organizer_user.id,
        approved_at=now,
        approved_hash=compute_approved_hash("alice@megacorp.com", "Next", "Next body"),
    )
    db.add(pending)
    db.commit()

    res = check_send_guard(db, pending.id, now=now)
    assert res.allowed is False
    assert "per-domain hourly cap" in (res.reason or "").lower()


def test_untrusted_x_forwarded_for_ignored() -> None:
    headers = [(b"x-forwarded-for", b"203.0.113.99")]
    untrusted_scope = {"type": "http", "client": ("198.51.100.10", 12345)}
    assert get_client_ip_from_scope(untrusted_scope, headers) == "198.51.100.10"

    trusted_scope = {"type": "http", "client": ("127.0.0.1", 12345)}
    assert get_client_ip_from_scope(trusted_scope, headers) == "203.0.113.99"


def test_wildcard_onrender_host_rejected() -> None:
    assert validate_host_header("evil.onrender.com") is False
    assert validate_host_header("localhost") is True


def test_search_retries_on_transient_503_and_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "tavily_api_key", "test-key")
    monkeypatch.setattr("app.search.time.sleep", lambda _s: None)

    resp_503 = MagicMock()
    resp_503.status_code = 503

    resp_200 = MagicMock()
    resp_200.status_code = 200
    resp_200.json.return_value = {
        "results": [{"url": "https://example.com", "content": "Fact", "title": "Title"}]
    }
    resp_200.raise_for_status = MagicMock()

    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = False
    mock_client.post.side_effect = [resp_503, resp_200]

    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: mock_client)

    results = TavilySearchClient().search("acme", max_results=2)
    assert len(results) == 1
    assert results[0].url == "https://example.com"
    assert mock_client.post.call_count == 2


def test_csv_export_neutralizes_formula_injection(
    client: TestClient,
    db: Session,
    admin_user: User,
    test_campaign: Campaign,
) -> None:
    company = Company(name="=CMD|' /C calc'!A0", domain="formula.com")
    db.add(company)
    db.flush()
    target = Target(
        campaign_id=test_campaign.id,
        company_id=company.id,
        owner_id=admin_user.id,
        status="not_contacted",
    )
    db.add(target)
    db.commit()

    _login_and_csrf(client, admin_user.email, "admin_secure_pass123")
    resp = client.get("/api/export/tracker.csv")
    assert resp.status_code == 200
    assert "'=CMD|" in resp.text


def test_brochure_download_sanitizes_content_disposition_filename(
    client: TestClient,
    db: Session,
    admin_user: User,
) -> None:
    import os
    from pathlib import Path

    from app.config import settings
    from app.models import Brochure

    os.makedirs(settings.brochures_upload_dir, exist_ok=True)
    stored = "safe_test_brochure.pdf"
    path = Path(settings.brochures_upload_dir) / stored
    path.write_bytes(b"%PDF-1.4\n%%EOF")

    try:
        b = Brochure(
            tier="cash",
            filename='evil"\r\nX-Injected: true.pdf',
            stored_name=stored,
            uploaded_by=admin_user.id,
        )
        db.add(b)
        db.commit()
        db.refresh(b)

        _login_and_csrf(client, admin_user.email, "admin_secure_pass123")
        resp = client.get(f"/api/brochures/{b.id}")
        assert resp.status_code == 200
        cd = resp.headers.get("content-disposition", "")
        assert "\r" not in cd and "\n" not in cd
        assert "X-Injected" not in resp.headers
        assert cd == 'attachment; filename="evilX-Injected: true.pdf"'
    finally:
        if path.exists():
            path.unlink()


def test_campaign_rejects_javascript_calendar_link(
    client: TestClient,
    admin_user: User,
) -> None:
    headers = _login_and_csrf(client, admin_user.email, "admin_secure_pass123")
    resp = client.post(
        "/api/admin/campaigns",
        json={
            "name": "Bad Link Event",
            "event_summary": "Summary",
            "calendar_link": "javascript:alert(1)",
        },
        headers=headers,
    )
    assert resp.status_code == 422


def test_edit_and_discard_refused_for_sent_message(
    client: TestClient,
    db: Session,
    organizer_user: User,
    test_campaign: Campaign,
) -> None:
    company = Company(name="Sent Corp", domain="sentcorp.com")
    db.add(company)
    db.flush()
    target = Target(
        campaign_id=test_campaign.id,
        company_id=company.id,
        owner_id=organizer_user.id,
        status="contacted",
    )
    db.add(target)
    db.flush()
    sent_msg = Message(
        target_id=target.id,
        direction="out",
        kind="first",
        subject="Sent Subject",
        body="Sent Body",
        status="sent",
    )
    db.add(sent_msg)
    db.commit()

    headers = _login_and_csrf(client, organizer_user.email, "organizer_pass123")
    edit_resp = client.put(
        f"/api/messages/{sent_msg.id}",
        json={"subject": "Tampered", "body": "Tampered"},
        headers=headers,
    )
    assert edit_resp.status_code == 400

    discard_resp = client.post(f"/api/messages/{sent_msg.id}/discard", headers=headers)
    assert discard_resp.status_code == 400


def test_smtp_failure_marks_failed_and_preserves_target_state(
    db: Session,
    organizer_user: User,
    test_campaign: Campaign,
) -> None:
    from app.mailer import send_message

    company = Company(name="FailSMTP Corp", domain="failsmtp.com")
    db.add(company)
    db.flush()
    contact = Contact(company_id=company.id, name="Sam", email="sam@failsmtp.com", is_valid=True)
    db.add(contact)
    db.flush()
    target = Target(
        campaign_id=test_campaign.id,
        company_id=company.id,
        owner_id=organizer_user.id,
        status="not_contacted",
    )
    db.add(target)
    db.flush()

    now = utc_now().replace(hour=5, minute=0, second=0, microsecond=0)  # 10:30 IST
    while now.weekday() >= 5:
        now += timedelta(days=1)

    msg = Message(
        target_id=target.id,
        contact_id=contact.id,
        direction="out",
        kind="first",
        subject="Hello",
        body="Body text",
        status="approved",
        approved_by=organizer_user.id,
        approved_at=now,
        approved_hash=compute_approved_hash("sam@failsmtp.com", "Hello", "Body text"),
    )
    db.add(msg)
    db.commit()

    failing_transport = MagicMock()
    failing_transport.send_message.side_effect = OSError("SMTP connection reset")

    sent = send_message(db, msg.id, transport=failing_transport, now=now)
    assert sent is False
    db.refresh(msg)
    db.refresh(target)
    assert msg.status == "failed"
    assert target.status == "not_contacted"
    assert target.last_contacted_at is None


def test_rate_limiter_fails_closed_on_auth_db_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy.exc import OperationalError

    from app.security import is_rate_limited

    def broken_get_db():
        raise OperationalError("SELECT 1", {}, Exception("db down"))
        yield  # pragma: no cover

    monkeypatch.setattr("app.db.get_db", broken_get_db)
    # Auth endpoints must fail closed (rate-limited) when DB is unavailable
    assert is_rate_limited("198.51.100.5", "/api/login") is True
    assert is_rate_limited("198.51.100.5", "/api/login/code") is True


def test_trusted_proxy_cidr_and_exact_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import settings
    from app.security import is_trusted_proxy

    monkeypatch.setattr(settings, "trusted_proxies", "127.0.0.1,::1,172.18.0.0/16")
    assert is_trusted_proxy("127.0.0.1") is True
    assert is_trusted_proxy("172.18.0.5") is True
    assert is_trusted_proxy("10.0.0.5") is False
    assert is_trusted_proxy("198.51.100.1") is False


def test_concurrent_send_queue_and_sending_lease_prevents_resends(
    db: Session,
    organizer_user: User,
    test_campaign: Campaign,
) -> None:
    from app.send_job import process_send_queue

    company = Company(name="Lease Corp", domain="leasecorp.com")
    db.add(company)
    db.flush()
    contact = Contact(company_id=company.id, name="Pat", email="pat@leasecorp.com", is_valid=True)
    db.add(contact)
    db.flush()
    target = Target(
        campaign_id=test_campaign.id,
        company_id=company.id,
        owner_id=organizer_user.id,
        status="not_contacted",
    )
    db.add(target)
    db.flush()

    now = utc_now().replace(hour=5, minute=0, second=0, microsecond=0)  # 10:30 IST
    while now.weekday() >= 5:
        now += timedelta(days=1)

    msg = Message(
        target_id=target.id,
        contact_id=contact.id,
        direction="out",
        kind="first",
        subject="Lease Subject",
        body="Lease Body",
        status="approved",
        approved_by=organizer_user.id,
        approved_at=now,
        approved_hash=compute_approved_hash("pat@leasecorp.com", "Lease Subject", "Lease Body"),
    )
    db.add(msg)
    db.commit()

    transport = MagicMock()
    assert process_send_queue(db, transport=transport, now=now, jitter_fn=lambda: 0) == 1
    assert process_send_queue(db, transport=transport, now=now, jitter_fn=lambda: 0) == 0
    assert transport.send_message.call_count == 1

    # Simulate a message stuck in 'sending' after SMTP accepted it (DB commit failure)
    msg2 = Message(
        target_id=target.id,
        contact_id=contact.id,
        direction="out",
        kind="followup",
        subject="Stuck Sending",
        body="Stuck Body",
        status="sending",
        message_id_header="<already-sent@club.org>",
        approved_by=organizer_user.id,
        approved_at=now,
        approved_hash=compute_approved_hash("pat@leasecorp.com", "Stuck Sending", "Stuck Body"),
    )
    db.add(msg2)
    db.commit()

    assert (
        process_send_queue(
            db, transport=transport, now=now + timedelta(minutes=10), jitter_fn=lambda: 0
        )
        == 0
    )
    assert transport.send_message.call_count == 1


def test_csv_import_rejects_oversized_file(
    client: TestClient,
    admin_user: User,
    test_campaign: Campaign,
) -> None:
    headers = _login_and_csrf(client, admin_user.email, "admin_secure_pass123")
    oversized = b"name,website\n" + (b"Acme,acme.com\n" * 160_000)
    resp = client.post(
        "/api/targets/import",
        data={"campaign_id": str(test_campaign.id)},
        files={"file": ("big.csv", oversized, "text/csv")},
        headers=headers,
    )
    assert resp.status_code == 400
    assert "2 mb" in resp.json()["detail"].lower()
