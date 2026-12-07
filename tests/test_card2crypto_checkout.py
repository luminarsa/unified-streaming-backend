from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.services.card2crypto import client as card2crypto_client
from app.services.card2crypto.checkout import build_hosted_checkout_url
from app.services.card2crypto.client import Card2CryptoError


def test_hosted_checkout_url_preserves_encrypted_address_exactly():
    # Card2Crypto returns this value already URL-encoded. It must not be
    # encoded a second time when it is placed in the hosted payment link.
    address_in = "encrypted%2Fwallet%2Btoken%3D%3D"

    checkout_url = build_hosted_checkout_url(
        address_in=address_in,
        amount=Decimal("19.99"),
        email="customer+lumina@example.com",
        currency="USD",
    )

    assert checkout_url.startswith("https://pay.card2crypto.org/pay.php?")
    assert f"address={address_in}&" in checkout_url
    assert "%252F" not in checkout_url
    assert "%252B" not in checkout_url
    assert "%253D" not in checkout_url

    query = parse_qs(urlsplit(checkout_url).query)
    assert query["address"] == ["encrypted/wallet+token=="]
    assert query["amount"] == ["19.99"]
    assert query["provider"] == ["hosted"]
    assert query["email"] == ["customer+lumina@example.com"]
    assert query["currency"] == ["USD"]


@pytest.mark.parametrize(
    ("address_in", "email", "currency"),
    [
        ("", "customer@example.com", "USD"),
        ("encrypted&provider=stripe", "customer@example.com", "USD"),
        ("encrypted#fragment", "customer@example.com", "USD"),
        ("encrypted", "", "USD"),
        ("encrypted", "customer@example.com", "US"),
    ],
)
def test_hosted_checkout_url_rejects_invalid_values(address_in, email, currency):
    with pytest.raises(ValueError):
        build_hosted_checkout_url(
            address_in=address_in,
            amount=Decimal("19.99"),
            email=email,
            currency=currency,
        )


@pytest.mark.asyncio
async def test_wallet_creation_passes_raw_callback_for_one_http_encoding(monkeypatch):
    captured = {}

    wallet_response = {
        "address_in": "encrypted%2Fwallet%3D%3D",
        "polygon_address_in": "0x" + "1" * 40,
        "callback_url": (
            "https://api.luminatv.xyz/api/v1/card2crypto/callback"
            "?number=transaction-123&callback_token=raw-token"
        ),
        "ipn_token": "support-tracking-token",
    }

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return wallet_response

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            captured["timeout"] = kwargs.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def get(self, url, params):
            captured["url"] = url
            captured["params"] = params
            return FakeResponse()

    monkeypatch.setattr(
        card2crypto_client.httpx,
        "AsyncClient",
        FakeAsyncClient,
    )

    callback_url = (
        "https://api.luminatv.xyz/api/v1/card2crypto/callback"
        "?number=transaction-123&callback_token=raw%2Ftoken%3D"
    )

    result = await card2crypto_client.create_payment_wallet(
        merchant_wallet="0x" + "2" * 40,
        callback_url=callback_url,
    )

    assert captured["url"] == card2crypto_client.CARD2CRYPTO_WALLET_URL
    assert captured["params"]["callback"] == callback_url

    # httpx applies the query-string encoding when it serializes params.
    serialized_query = httpx.QueryParams(captured["params"])
    assert serialized_query.get("callback") == callback_url

    assert result["address_in"] == wallet_response["address_in"]
    assert result["polygon_address_in"] == wallet_response["polygon_address_in"]
    assert result["ipn_token"] == wallet_response["ipn_token"]


@pytest.mark.asyncio
async def test_wallet_creation_rejects_non_https_callback():
    with pytest.raises(Card2CryptoError, match="must use HTTPS"):
        await card2crypto_client.create_payment_wallet(
            merchant_wallet="0x" + "2" * 40,
            callback_url="http://api.luminatv.xyz/callback",
        )
