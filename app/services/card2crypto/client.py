import logging
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

CARD2CRYPTO_API_BASE_URL = "https://api.card2crypto.org/control"
CARD2CRYPTO_CONVERSION_URL = f"{CARD2CRYPTO_API_BASE_URL}/convert.php"
CARD2CRYPTO_WALLET_URL = f"{CARD2CRYPTO_API_BASE_URL}/wallet.php"
CARD2CRYPTO_PROVIDER_STATUS_URL = f"{CARD2CRYPTO_API_BASE_URL}/provider-status"
CARD2CRYPTO_PAYMENT_STATUS_URL = "https://card2crypto.org/control/payment-status.php"
CARD2CRYPTO_TIMEOUT = 40.0
POLYGON_ADDRESS_PATTERN = re.compile(r"^0x[a-fA-F0-9]{40}$")


class Card2CryptoError(Exception):
    """Raised when a Card2Crypto API request or response is invalid."""


def _positive_decimal(value, label="amount") -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise Card2CryptoError(f"Invalid Card2Crypto {label}.") from exc
    if not result.is_finite() or result <= 0:
        raise Card2CryptoError(f"Card2Crypto {label} must be greater than zero.")
    return result


def _response_json(response: httpx.Response, operation: str):
    try:
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPStatusError as exc:
        logger.warning("Card2Crypto %s returned HTTP %s", operation, exc.response.status_code)
        raise Card2CryptoError(f"Card2Crypto {operation} request failed (HTTP {exc.response.status_code}).") from exc
    except (httpx.HTTPError, ValueError) as exc:
        logger.exception("Card2Crypto %s request/response failed.", operation)
        raise Card2CryptoError(f"Unable to complete Card2Crypto {operation} request.") from exc
    if not isinstance(data, dict):
        raise Card2CryptoError(f"Card2Crypto returned an invalid {operation} response.")
    return data


async def convert_currency(amount: Decimal, from_currency: str) -> dict:
    """Call the documented convert.php endpoint for a source currency and amount."""
    amount = _positive_decimal(amount)
    currency = (from_currency or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise Card2CryptoError("A valid three-letter source currency is required.")
    try:
        async with httpx.AsyncClient(timeout=CARD2CRYPTO_TIMEOUT) as client:
            response = await client.get(
                CARD2CRYPTO_CONVERSION_URL,
                params={"from": currency, "value": format(amount, "f")},
            )
        data = _response_json(response, "currency conversion")
    except httpx.HTTPError as exc:
        raise Card2CryptoError("Unable to contact Card2Crypto currency conversion service.") from exc
    if data.get("status") != "success":
        raise Card2CryptoError("Card2Crypto could not convert the supplied amount.")
    try:
        converted = _positive_decimal(data["value_coin"], "converted amount")
        rate = _positive_decimal(data["exchange_rate"], "exchange rate")
    except KeyError as exc:
        raise Card2CryptoError("Card2Crypto conversion response is missing required values.") from exc
    return {"source_amount": amount, "source_currency": currency,
            "value_coin": converted, "exchange_rate": rate}


async def convert_zar_to_usd(zar_amount: Decimal) -> dict:
    """Backward-compatible wrapper around the documented generic conversion endpoint."""
    result = await convert_currency(zar_amount, "ZAR")
    return {"zar_amount": result["source_amount"], "usd_amount": result["value_coin"],
            "exchange_rate": result["exchange_rate"]}


async def create_payment_wallet(merchant_wallet: str, callback_url: str) -> dict:
    """Create a temporary receiving wallet using the documented wallet.php GET API.

    Card2Crypto's sample callback is triple URL encoded. quote() is applied twice
    here and httpx encodes the query value once more when building the request.
    """
    merchant_wallet = (merchant_wallet or "").strip()
    if not POLYGON_ADDRESS_PATTERN.fullmatch(merchant_wallet):
        raise Card2CryptoError("A valid 0x-prefixed 40-hex-character Polygon merchant wallet is required.")
    if not callback_url or not callback_url.startswith("https://"):
        raise Card2CryptoError("The Card2Crypto callback URL must use HTTPS.")
    callback_encoded_twice = quote(quote(callback_url, safe=""), safe="")
    try:
        async with httpx.AsyncClient(timeout=CARD2CRYPTO_TIMEOUT) as client:
            response = await client.get(
                CARD2CRYPTO_WALLET_URL,
                params={"address": merchant_wallet, "callback": callback_encoded_twice},
            )
        data = _response_json(response, "wallet creation")
    except httpx.HTTPError as exc:
        raise Card2CryptoError("Unable to create a Card2Crypto payment wallet.") from exc
    required = ("address_in", "polygon_address_in", "callback_url", "ipn_token")
    missing = [key for key in required if not isinstance(data.get(key), str) or not data[key].strip()]
    if missing:
        logger.error("Card2Crypto wallet response missing fields: %s", ", ".join(missing))
        raise Card2CryptoError("Card2Crypto wallet response is incomplete.")
    if not POLYGON_ADDRESS_PATTERN.fullmatch(data["polygon_address_in"]):
        raise Card2CryptoError("Card2Crypto returned an invalid Polygon receiving address.")
    return {key: data[key] for key in required}


async def list_payment_providers() -> list[dict]:
    """Return the provider availability/minimums from /control/provider-status."""
    try:
        async with httpx.AsyncClient(timeout=CARD2CRYPTO_TIMEOUT) as client:
            response = await client.get(CARD2CRYPTO_PROVIDER_STATUS_URL)
        data = _response_json(response, "provider status")
    except httpx.HTTPError as exc:
        raise Card2CryptoError("Unable to retrieve Card2Crypto provider availability.") from exc
    providers = data.get("providers")
    if not isinstance(providers, list):
        raise Card2CryptoError("Card2Crypto provider-status response has no providers list.")
    normalized = []
    for item in providers:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        try:
            minimum = _positive_decimal(item["minimum_amount"], "provider minimum")
        except (KeyError, Card2CryptoError):
            minimum = None
        normalized.append({
            "id": str(item["id"]),
            "name": item.get("provider_name") or str(item["id"]),
            "status": str(item.get("status") or "unknown").lower(),
            "minimum_currency": (item.get("minimum_currency") or "").upper() or None,
            "minimum_amount": str(minimum) if minimum is not None else None,
        })
    return normalized


async def check_payment_status(ipn_token: str) -> dict:
    """Call the documented payment-status.php endpoint for manual reconciliation."""
    if not ipn_token:
        raise Card2CryptoError("A Card2Crypto IPN token is required.")
    try:
        async with httpx.AsyncClient(timeout=CARD2CRYPTO_TIMEOUT) as client:
            response = await client.get(CARD2CRYPTO_PAYMENT_STATUS_URL, params={"ipn_token": ipn_token})
        # The supplied documentation says this request may return no response body.
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise Card2CryptoError(f"Card2Crypto payment-status request failed (HTTP {exc.response.status_code}).") from exc
        if not response.content:
            return {"http_status": response.status_code, "body_available": False}
        try:
            data = response.json()
        except ValueError:
            return {"http_status": response.status_code, "body_available": True, "raw_response": response.text[:1000]}
        return data if isinstance(data, dict) else {"http_status": response.status_code, "body_available": True}
    except httpx.HTTPError as exc:
        raise Card2CryptoError("Unable to check Card2Crypto payment status.") from exc
