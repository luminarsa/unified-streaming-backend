from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.creator_program import (
    calculate_creator_commission,
    normalize_code,
)
from app.services.pricing import minor_units_to_major
from app.services.payment_creation import get_plan_paypal_price, PaymentCreationError



def test_checkout_uses_usd_paypal_price_not_zar_display_price():
    plan = SimpleNamespace(
        paypal_price=Decimal("12.50"),
        paypal_currency="USD",
        price_minor=Decimal("25000"),
    )
    assert get_plan_paypal_price(plan) == Decimal("12.50")


def test_checkout_rejects_missing_usd_price_instead_of_falling_back_to_zar():
    plan = SimpleNamespace(
        paypal_price=None,
        paypal_currency=None,
        price_minor=Decimal("25000"),
    )
    with pytest.raises(PaymentCreationError):
        get_plan_paypal_price(plan)


def test_checkout_rejects_non_usd_paypal_price():
    plan = SimpleNamespace(
        paypal_price=Decimal("250.00"),
        paypal_currency="ZAR",
        price_minor=Decimal("25000"),
    )
    with pytest.raises(PaymentCreationError):
        get_plan_paypal_price(plan)


def test_referral_code_normalization():
    assert normalize_code("  Thabo-10 ") == "THABO10"


@pytest.mark.parametrize(
    ("cycle", "expected_rate", "expected_commission"),
    [
        (1, Decimal("0.20"), Decimal("20.00")),
        (2, Decimal("0.15"), Decimal("15.00")),
        (3, Decimal("0.10"), Decimal("10.00")),
    ],
)
def test_creator_commission_cycles(cycle, expected_rate, expected_commission):
    assert calculate_creator_commission(Decimal("100.00"), cycle) == (
        expected_rate,
        expected_commission,
    )


def test_first_cycle_commission_uses_discounted_usd_capture():
    # $10.00 plan with a 10% first-invoice discount captures $9.00.
    assert calculate_creator_commission(Decimal("9.00"), 1) == (
        Decimal("0.20"),
        Decimal("1.80"),
    )


def test_creator_commission_stops_after_third_cycle():
    assert calculate_creator_commission(Decimal("100.00"), 4) is None


def test_creator_commission_uses_decimal_half_up_rounding():
    assert calculate_creator_commission(Decimal("99.99"), 1) == (
        Decimal("0.20"),
        Decimal("20.00"),
    )


@pytest.mark.parametrize(
    ("minor_units", "expected_zar"),
    [
        (100000, Decimal("100.00")),
        (99000, Decimal("99.00")),
        (149990, Decimal("149.99")),
    ],
)
def test_plan_minor_units_convert_to_rand(minor_units, expected_zar):
    assert minor_units_to_major(minor_units) == expected_zar


def test_plan_minor_units_reject_invalid_values():
    with pytest.raises(ValueError):
        minor_units_to_major("not-a-price")


# Frontend-facing Creator Programme API contract tests.
from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import creators as creators_api
from app.api.v1.dependencies import get_current_account_id
from app.db.session import get_db
from app.services.creator_program import (
    accrue_creator_commission,
    create_referral_attribution,
    get_first_invoice_discount,
)


def _creator_api_client():
    app = FastAPI()
    app.include_router(creators_api.router, prefix="/api/v1")
    account_id = str(uuid4())
    app.dependency_overrides[get_current_account_id] = lambda: account_id
    app.dependency_overrides[get_db] = lambda: object()
    return TestClient(app), account_id


def test_creator_application_endpoint_returns_frontend_contract(monkeypatch):
    client, account_id = _creator_api_client()
    application_id = uuid4()
    created_at = datetime(2026, 12, 5, tzinfo=timezone.utc)
    captured = {}

    def fake_apply_for_creator(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            id=application_id,
            status="pending",
            created_at=created_at,
        )

    monkeypatch.setattr(creators_api, "apply_for_creator", fake_apply_for_creator)

    response = client.post(
        "/api/v1/creators/apply",
        json={
            "display_name": "Lumina Reviewer",
            "promotion_description": "I create streaming reviews.",
            "marketing_channels": [
                {"platform": "tiktok", "platform_username": "@lumina_reviews", "followers": 12500},
                {"platform": "instagram", "platform_username": "@lumina.reviews", "followers": 8300},
            ],
        },
    )

    assert response.status_code == 201
    assert response.json()["success"] is True
    assert response.json()["data"]["id"] == str(application_id)
    assert response.json()["data"]["status"] == "pending"
    assert captured["account_id"] == account_id
    assert captured["display_name"] == "Lumina Reviewer"
    assert captured["marketing_channels"] == [
        {"platform": "tiktok", "platform_username": "@lumina_reviews", "followers": 12500},
        {"platform": "instagram", "platform_username": "@lumina.reviews", "followers": 8300},
    ]


def test_creator_application_requires_at_least_one_marketing_platform():
    client, _ = _creator_api_client()
    response = client.post(
        "/api/v1/creators/apply",
        json={"display_name": "Lumina Reviewer", "marketing_channels": []},
    )
    assert response.status_code == 422


def test_creator_application_accepts_all_five_marketing_platforms(monkeypatch):
    client, _ = _creator_api_client()
    captured = {}

    def fake_apply_for_creator(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(id=uuid4(), status="pending", created_at=datetime.now(timezone.utc))

    monkeypatch.setattr(creators_api, "apply_for_creator", fake_apply_for_creator)
    channels = [
        {"platform": "tiktok", "platform_username": "@one", "followers": 100},
        {"platform": "facebook", "platform_username": "one.page", "followers": 200},
        {"platform": "instagram", "platform_username": "@one.ig", "followers": 300},
        {"platform": "twitch", "platform_username": "one_live", "followers": 400},
        {"platform": "kick", "platform_username": "onekick", "followers": 500},
    ]

    response = client.post(
        "/api/v1/creators/apply",
        json={"display_name": "Lumina Reviewer", "marketing_channels": channels},
    )

    assert response.status_code == 201
    assert captured["marketing_channels"] == channels


def test_creator_dashboard_endpoint_returns_service_data(monkeypatch):
    client, account_id = _creator_api_client()
    dashboard = {
        "creator_status": "approved",
        "referral_code": "LUMINA10",
        "referral_count": 3,
        "commission_currency": "USD",
        "available_commission_usd": "18.00",
        "pending_commission_usd": "0.00",
    }
    captured = {}

    def fake_dashboard(db, requested_account_id):
        captured["account_id"] = requested_account_id
        return dashboard

    monkeypatch.setattr(creators_api, "creator_dashboard", fake_dashboard)

    response = client.get("/api/v1/creators/me")

    assert response.status_code == 200
    assert response.json() == {"success": True, "data": dashboard}
    assert captured["account_id"] == account_id


def test_creator_payout_details_endpoint_returns_frontend_contract(monkeypatch):
    client, account_id = _creator_api_client()
    captured = {}

    def fake_save_creator_payout_details(**kwargs):
        captured.update(kwargs)
        return {"saved": True, "payout_method": "payshap"}

    monkeypatch.setattr(
        creators_api,
        "save_creator_payout_details",
        fake_save_creator_payout_details,
    )

    response = client.put(
        "/api/v1/creators/payout-details",
        json={
            "payout_method": "payshap",
            "account_holder_name": "Lumina Creator",
            "payshap_phone": "+27821234567",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "data": {"saved": True, "payout_method": "payshap"},
    }
    assert captured["account_id"] == account_id
    assert captured["payout_method"] == "payshap"


def _mock_query(first=None, scalar=None, all=None):
    query = MagicMock()
    query.filter.return_value = query
    query.join.return_value = query
    query.with_for_update.return_value = query
    query.order_by.return_value = query
    query.first.return_value = first
    query.scalar.return_value = scalar
    query.all.return_value = all if all is not None else []
    return query


@pytest.mark.parametrize(
    ("paid_cycle_count", "expected_rate", "expected_commission"),
    [
        (1, Decimal("0.20"), Decimal("18.00")),
        (2, Decimal("0.15"), Decimal("13.50")),
        (3, Decimal("0.10"), Decimal("9.00")),
    ],
)
def test_verified_payment_commission_is_linked_to_registration_attribution(
    paid_cycle_count,
    expected_rate,
    expected_commission,
    monkeypatch,
):
    monkeypatch.setattr(
        "app.services.creator_program.award_creator_milestone_bonuses",
        lambda *args, **kwargs: [],
    )
    account_id = uuid4()
    creator_id = uuid4()
    attribution_id = uuid4()
    transaction_id = uuid4()
    referral_code_id = uuid4()

    attribution = SimpleNamespace(
        id=attribution_id,
        creator_id=creator_id,
        referral_code_id=referral_code_id,
        risk_flag=False,
    )
    creator = SimpleNamespace(id=creator_id, status="approved")
    transaction = SimpleNamespace(
        id=transaction_id,
        account_id=account_id,
        subscription_id=uuid4(),
        transaction_type="initial",
        status="completed",
        currency="USD",
        amount=Decimal("90.00"),
    )

    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=attribution),
        _mock_query(first=creator),
        _mock_query(first=None),
        _mock_query(scalar=paid_cycle_count),
        _mock_query(first=None),
    ]

    result = accrue_creator_commission(db, transaction)

    assert result is not None
    assert result.creator_id == creator_id
    assert result.referral_attribution_id == attribution_id
    assert result.referred_account_id == account_id
    assert result.payment_transaction_id == transaction_id
    assert result.cycle_number == paid_cycle_count
    assert result.commission_rate == expected_rate
    assert result.captured_amount == Decimal("90.00")
    assert result.commission_amount == expected_commission
    assert result.currency == "USD"
    db.add.assert_called_once_with(result)


def test_creator_commission_is_not_created_after_third_paid_subscription_cycle(monkeypatch):
    monkeypatch.setattr(
        "app.services.creator_program.award_creator_milestone_bonuses",
        lambda *args, **kwargs: [],
    )
    attribution = SimpleNamespace(
        id=uuid4(),
        creator_id=uuid4(),
        risk_flag=False,
    )
    creator = SimpleNamespace(id=attribution.creator_id, status="approved")
    transaction = SimpleNamespace(
        id=uuid4(),
        account_id=uuid4(),
        subscription_id=uuid4(),
        transaction_type="renewal",
        status="completed",
        currency="USD",
        amount=Decimal("90.00"),
    )

    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=attribution),
        _mock_query(first=creator),
        _mock_query(first=None),
        _mock_query(scalar=4),
    ]

    assert accrue_creator_commission(db, transaction) is None
    db.add.assert_not_called()


def test_creator_commission_is_not_created_for_unpaid_or_addon_transactions():
    db = MagicMock()
    unpaid = SimpleNamespace(
        status="pending",
        subscription_id=uuid4(),
        transaction_type="initial",
    )
    addon = SimpleNamespace(
        status="completed",
        subscription_id=uuid4(),
        transaction_type="addon",
    )

    assert accrue_creator_commission(db, unpaid) is None
    assert accrue_creator_commission(db, addon) is None
    db.query.assert_not_called()



def test_card2crypto_commission_uses_actual_received_stablecoin_amount(monkeypatch):
    monkeypatch.setattr(
        "app.services.creator_program.award_creator_milestone_bonuses",
        lambda *args, **kwargs: [],
    )
    attribution = SimpleNamespace(
        id=uuid4(),
        creator_id=uuid4(),
        risk_flag=False,
    )
    creator = SimpleNamespace(id=attribution.creator_id, status="approved")
    transaction = SimpleNamespace(
        id=uuid4(),
        account_id=uuid4(),
        subscription_id=uuid4(),
        transaction_type="initial",
        status="completed",
        currency="USD",
        amount=Decimal("10.00"),
    )
    card_payment = SimpleNamespace(value_coin=Decimal("9.00"))

    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=attribution),
        _mock_query(first=creator),
        _mock_query(first=None),
        _mock_query(scalar=1),
        _mock_query(first=card_payment),
    ]

    result = accrue_creator_commission(db, transaction)

    assert result.captured_amount == Decimal("9.00")
    assert result.commission_amount == Decimal("1.80")
    assert result.commission_rate == Decimal("0.20")



def test_onevoucher_zar_payment_creates_commission_in_zar(monkeypatch):
    monkeypatch.setattr(
        "app.services.creator_program.award_creator_milestone_bonuses",
        lambda *args, **kwargs: [],
    )
    attribution = SimpleNamespace(
        id=uuid4(),
        creator_id=uuid4(),
        risk_flag=False,
    )
    creator = SimpleNamespace(id=attribution.creator_id, status="approved")
    transaction = SimpleNamespace(
        id=uuid4(),
        account_id=uuid4(),
        subscription_id=uuid4(),
        transaction_type="initial",
        status="completed",
        currency="ZAR",
        amount=Decimal("99.00"),
    )

    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=attribution),
        _mock_query(first=creator),
        _mock_query(first=None),
        _mock_query(scalar=1),
        _mock_query(first=None),
    ]

    result = accrue_creator_commission(db, transaction)

    assert result is not None
    assert result.currency == "ZAR"
    assert result.captured_amount == Decimal("99.00")
    assert result.commission_rate == Decimal("0.20")
    assert result.commission_amount == Decimal("19.80")
    assert result.commission_amount_zar == Decimal("19.80")



def test_creator_dashboard_returns_application_details_before_approval():
    from app.services.creator_program import creator_dashboard

    application = SimpleNamespace(
        id=uuid4(),
        status="pending",
        display_name="Lumina Reviewer",
        promotion_description="Streaming reviews",
        created_at=datetime(2026, 12, 5, tzinfo=timezone.utc),
        reviewed_at=None,
    )
    marketing_channel = SimpleNamespace(
        platform="instagram",
        platform_username="@lumina.reviews",
        followers=8300,
    )
    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=None),
        _mock_query(first=application),
        _mock_query(all=[marketing_channel]),
    ]

    result = creator_dashboard(db, uuid4())

    assert result["creator_status"] == "pending"
    assert result["application"]["id"] == str(application.id)
    assert result["application"]["display_name"] == "Lumina Reviewer"
    assert result["application"]["marketing_channels"] == [
        {"platform": "instagram", "platform_username": "@lumina.reviews", "followers": 8300}
    ]
    assert result["application"]["submitted_at"] == application.created_at.isoformat()
    assert result["application"]["reviewed_at"] is None



def test_registration_referral_code_creates_permanent_creator_attribution():
    account_id = uuid4()
    creator_id = uuid4()
    referral_code_id = uuid4()

    code_record = SimpleNamespace(id=referral_code_id, creator_id=creator_id)
    creator = SimpleNamespace(id=creator_id, account_id=uuid4())
    creator_account = SimpleNamespace(
        email="creator@example.com",
        phone_number="+27821111111",
    )
    referred_account = SimpleNamespace(
        id=account_id,
        email="customer@example.com",
        phone_number="+27822222222",
    )

    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=code_record),
        _mock_query(first=creator),
        _mock_query(first=creator_account),
        _mock_query(first=None),
    ]

    attribution = create_referral_attribution(
        db=db,
        referred_account=referred_account,
        referral_code="LUMINA10",
    )

    assert attribution.referred_account_id == account_id
    assert attribution.creator_id == creator_id
    assert attribution.referral_code_id == referral_code_id
    db.add.assert_called_once_with(attribution)
    db.flush.assert_called_once()


def test_referral_discount_is_ten_percent_of_first_usd_invoice():
    account_id = uuid4()
    attribution = SimpleNamespace(id=uuid4())

    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=attribution),
        _mock_query(first=SimpleNamespace(id=account_id)),
        _mock_query(first=None),
    ]

    amount, discount, returned_attribution = get_first_invoice_discount(
        db=db,
        account_id=account_id,
        gross_amount=Decimal("13.27"),
        currency="USD",
    )

    assert discount == Decimal("1.33")
    assert amount == Decimal("11.94")
    assert returned_attribution is attribution


def test_referral_discount_is_not_repeated_after_first_successful_payment():
    account_id = uuid4()
    attribution = SimpleNamespace(id=uuid4())

    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=attribution),
        _mock_query(first=SimpleNamespace(id=account_id)),
        _mock_query(first=SimpleNamespace(id=uuid4())),
    ]

    amount, discount, returned_attribution = get_first_invoice_discount(
        db=db,
        account_id=account_id,
        gross_amount=Decimal("13.27"),
        currency="USD",
    )

    assert amount == Decimal("13.27")
    assert discount == Decimal("0.00")
    assert returned_attribution is attribution


def test_abandoned_or_pending_discounted_invoice_does_not_consume_discount():
    # A pending/abandoned invoice is not a successful payment, so the next
    # checkout must still receive the 10% referral discount.
    account_id = uuid4()
    attribution = SimpleNamespace(id=uuid4())

    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=attribution),
        _mock_query(first=SimpleNamespace(id=account_id)),
        _mock_query(first=None),
    ]

    amount, discount, returned_attribution = get_first_invoice_discount(
        db=db,
        account_id=account_id,
        gross_amount=Decimal("13.27"),
        currency="USD",
    )

    assert discount == Decimal("1.33")
    assert amount == Decimal("11.94")
    assert returned_attribution is attribution


def test_creator_dashboard_pending_application_includes_zeroed_dashboard():
    from app.services.creator_program import creator_dashboard

    application = SimpleNamespace(
        id=uuid4(),
        status="pending",
        display_name="New affiliate",
        promotion_description="Social promotion",
        created_at=datetime(2026, 12, 6, tzinfo=timezone.utc),
        reviewed_at=None,
    )
    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=None),
        _mock_query(first=application),
        _mock_query(all=[]),
    ]

    result = creator_dashboard(db, uuid4())

    assert result["creator_status"] == "pending"
    assert result["dashboard"]["performance"]["total_referrals"] == 0
    assert result["dashboard"]["earnings"]["projected_commission_usd"] == "0.00"
    assert result["dashboard"]["payout"]["details_configured"] is False


def test_projected_creator_commissions_only_include_future_cycles():
    from app.services.creator_program import _project_future_creator_commissions

    projected = _project_future_creator_commissions({
        "one_paid_cycle": [Decimal("100.00")],
        "two_paid_cycles": [Decimal("80.00"), Decimal("80.00")],
        "three_paid_cycles": [Decimal("50.00"), Decimal("50.00"), Decimal("50.00")],
        "no_paid_cycles": [],
    })

    # One paid cycle: future cycle 2 (15%) + cycle 3 (10%) = $25.
    # Two paid cycles: future cycle 3 (10%) = $8.
    # Three paid cycles: no remaining commission cycles.
    assert projected == Decimal("33.00")


def test_creator_dashboard_returns_register_for_account_without_affiliate_or_pending_application():
    from app.services.creator_program import creator_dashboard

    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=None),
        _mock_query(first=None),
    ]

    assert creator_dashboard(db, uuid4()) == "Register"


def test_creator_dashboard_returns_pending_application_instead_of_register():
    from app.services.creator_program import creator_dashboard

    application = SimpleNamespace(
        id=uuid4(),
        status="pending",
        display_name="Pending Affiliate",
        promotion_description="Social media promotion",
        created_at=datetime(2026, 12, 6, tzinfo=timezone.utc),
        reviewed_at=None,
    )
    channel = SimpleNamespace(
        platform="facebook",
        platform_username="affiliate_page",
        followers=14500,
    )
    db = MagicMock()
    db.query.side_effect = [
        _mock_query(first=None),
        _mock_query(first=application),
        _mock_query(all=[channel]),
    ]

    result = creator_dashboard(db, uuid4())

    assert result != "Register"
    assert result["creator_status"] == "pending"
    assert result["application"]["id"] == str(application.id)
    assert result["application"]["marketing_channels"][0]["platform"] == "facebook"


def test_creator_payout_details_data_decrypts_and_returns_full_account_information(monkeypatch):
    from app.services.creator_program import creator_payout_details_data

    monkeypatch.setattr(
        "app.services.payment_security.decrypt_payment_token",
        lambda value: {"encrypted-account": "1234567890", "encrypted-phone": "+27821234567"}[value],
    )
    profile = SimpleNamespace(
        payout_method="payshap",
        account_holder_name="Affiliate Media",
        bank_name="Capitec",
        account_number_encrypted="encrypted-account",
        branch_code="470010",
        payshap_phone_encrypted="encrypted-phone",
    )

    result = creator_payout_details_data(profile)

    assert result == {
        "details_configured": True,
        "method": "payshap",
        "payout_method": "payshap",
        "account_holder_name": "Affiliate Media",
        "bank_name": "Capitec",
        "account_number": "1234567890",
        "branch_code": "470010",
        "payshap_phone": "+27821234567",
    }


def test_creator_payout_details_data_returns_empty_fields_when_not_configured():
    from app.services.creator_program import creator_payout_details_data

    result = creator_payout_details_data(None)

    assert result["details_configured"] is False
    assert result["payout_method"] is None
    assert result["account_number"] is None
    assert result["payshap_phone"] is None
