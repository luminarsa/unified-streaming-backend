from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import Mock

from app.models.creator_program import CreatorApplication
from app.models.identity import Account
from app.services import administration_creators


def test_rejection_sends_email_after_decision_is_committed(monkeypatch):
    application_id = uuid4()
    account_id = uuid4()
    application = SimpleNamespace(
        id=application_id,
        account_id=account_id,
        display_name="Creator <One>",
    )
    account = SimpleNamespace(email="creator@example.com")
    db = Mock()
    db.get.side_effect = lambda model, record_id: (
        application if model is CreatorApplication else account
    )
    sent = {}

    def fake_reject(**kwargs):
        assert kwargs["application_id"] == application_id

    def fake_send_email(**kwargs):
        sent.update(kwargs)
        return True

    monkeypatch.setattr(administration_creators, "reject_creator_application", fake_reject)
    monkeypatch.setattr(administration_creators, "send_email", fake_send_email)

    administration_creators.reject_admin_creator_application(
        db=db,
        application_id=application_id,
        review_notes="Not eligible <yet>.",
        admin_account_id=uuid4(),
    )

    db.commit.assert_called_once()
    assert sent["recipient"] == "creator@example.com"
    assert "Lumina Creator Programme" in sent["subject"]
    assert "&lt;One&gt;" in sent["html_body"]
    assert "Not eligible &lt;yet&gt;." in sent["html_body"]
    assert "Not eligible <yet>." in sent["text_body"]


def test_rejection_email_failure_does_not_reverse_admin_decision(monkeypatch):
    application_id = uuid4()
    application = SimpleNamespace(
        id=application_id,
        account_id=uuid4(),
        display_name="Creator",
    )
    account = SimpleNamespace(email="creator@example.com")
    db = Mock()
    db.get.side_effect = lambda model, record_id: (
        application if model is CreatorApplication else account
    )

    monkeypatch.setattr(
        administration_creators,
        "reject_creator_application",
        lambda **kwargs: None,
    )

    def fail_email(**kwargs):
        raise RuntimeError("mail provider unavailable")

    monkeypatch.setattr(administration_creators, "send_email", fail_email)

    administration_creators.reject_admin_creator_application(
        db=db,
        application_id=application_id,
        review_notes="Application requirements were not met.",
        admin_account_id=uuid4(),
    )

    db.commit.assert_called_once()
