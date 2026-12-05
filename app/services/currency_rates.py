import logging
from decimal import Decimal, InvalidOperation

import httpx


logger = logging.getLogger(__name__)

USD_ZAR_RATE_URL = "https://open.er-api.com/v6/latest/USD"


async def get_usd_to_zar_rate() -> Decimal:
    """Fetch a current USD/ZAR reference rate for local creator payouts."""
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(USD_ZAR_RATE_URL)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.exception("Unable to retrieve USD/ZAR payout rate.")
        raise RuntimeError("Unable to retrieve the USD/ZAR payout exchange rate.") from exc

    if not isinstance(payload, dict) or payload.get("result") != "success":
        raise RuntimeError("The currency-rate provider returned an unsuccessful response.")

    try:
        rate = Decimal(str(payload["rates"]["ZAR"]))
    except (KeyError, InvalidOperation, TypeError, ValueError) as exc:
        raise RuntimeError("The currency-rate provider returned an invalid USD/ZAR rate.") from exc

    if not rate.is_finite() or rate <= 0:
        raise RuntimeError("The currency-rate provider returned a non-positive USD/ZAR rate.")

    return rate
