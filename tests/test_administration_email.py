from app.schemas.administration_email import AdminSendEmailRequest
from app.services.mailing_system import email_service


def test_admin_email_request_accepts_supported_sender_and_valid_recipient():
    payload = AdminSendEmailRequest(
        recipient="creator@example.com",
        sender_handle="creator_partnerships",
        subject="Lumina Creator Partnership",
        html_body="<p>Hello</p>",
        text_body="Hello",
    )
    assert payload.recipient == "creator@example.com"
    assert payload.sender_handle == "creator_partnerships"


def test_admin_email_request_rejects_invalid_recipient():
    try:
        AdminSendEmailRequest(
            recipient="not-an-email",
            sender_handle="marketing",
            subject="Hello",
            html_body="<p>Hello</p>",
            text_body="Hello",
        )
    except Exception:
        return
    raise AssertionError("Invalid recipient should be rejected.")


def test_sender_registry_exposes_configured_handles_without_secrets(monkeypatch):
    monkeypatch.setenv("MAIL_FROM_EMAIL", "verify@luminatv.xyz")
    monkeypatch.setenv("MAIL_SENDER_MARKETING_EMAIL", "marketing@luminatv.xyz")
    monkeypatch.setenv(
        "MAIL_SENDER_CREATOR_PARTNERSHIPS_EMAIL",
        "cpteam.mail@luminatv.xyz",
    )
    monkeypatch.setenv("MAIL_SENDER_FINANCE_EMAIL", "finance.mail@luminatv.xyz")

    senders = {
        item["handle"]: item
        for item in email_service.list_email_senders()
    }

    assert senders["verification"]["email"] == "verify@luminatv.xyz"
    assert senders["marketing"]["email"] == "marketing@luminatv.xyz"
    assert senders["creator_partnerships"]["email"] == "cpteam.mail@luminatv.xyz"
    assert senders["finance"]["email"] == "finance.mail@luminatv.xyz"
    assert all("api_key" not in item for item in senders.values())


def test_send_email_uses_selected_sender(monkeypatch):
    monkeypatch.setattr(email_service, "RESEND_API_KEY", "test-resend-key")
    monkeypatch.setenv(
        "MAIL_SENDER_CREATOR_PARTNERSHIPS_EMAIL",
        "cpteam.mail@luminatv.xyz",
    )
    captured = {}

    class FakeResponse:
        is_error = False

        @staticmethod
        def json():
            return {"id": "re_test_123"}

    def fake_post(url, headers, json, timeout):
        captured["url"] = url
        captured["headers"] = headers
        captured["payload"] = json
        return FakeResponse()

    monkeypatch.setattr(email_service.httpx, "post", fake_post)

    assert email_service.send_email(
        recipient="creator@example.com",
        subject="Partnership",
        html_body="<p>Hello</p>",
        text_body="Hello",
        sender_handle="creator_partnerships",
    ) is True

    assert captured["payload"]["from"] == (
        "Lumina Creator Partnerships <cpteam.mail@luminatv.xyz>"
    )
    assert captured["payload"]["to"] == ["creator@example.com"]
