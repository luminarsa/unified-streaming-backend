import logging
import os

import httpx
from dotenv import load_dotenv


load_dotenv()

logger = logging.getLogger(__name__)

RESEND_API_URL = "https://api.resend.com/emails"
RESEND_API_KEY = os.getenv("RESEND_API_KEY")
MAIL_FROM_EMAIL = os.getenv("MAIL_FROM_EMAIL")
MAIL_FROM_NAME = os.getenv("MAIL_FROM_NAME", "Lumina")
MAIL_TIMEOUT = float(os.getenv("MAIL_TIMEOUT", "20"))


class EmailDeliveryError(Exception):
    """Raised when an email cannot be delivered."""


def send_email(
    recipient: str,
    subject: str,
    html_body: str,
    text_body: str,
) -> bool:
    """
    Send an HTML email with a plain-text fallback through Resend.

    This function is shared by registration verification, password
    resets, subscription reminders, and other transactional emails.
    The public function signature is intentionally unchanged.
    """

    if not all([RESEND_API_KEY, MAIL_FROM_EMAIL]):
        raise EmailDeliveryError(
            "Email configuration is incomplete. "
            "Set RESEND_API_KEY and MAIL_FROM_EMAIL."
        )

    if (
        not recipient
        or "\r" in recipient
        or "\n" in recipient
        or "\r" in subject
        or "\n" in subject
        or "\r" in MAIL_FROM_EMAIL
        or "\n" in MAIL_FROM_EMAIL
        or "\r" in MAIL_FROM_NAME
        or "\n" in MAIL_FROM_NAME
    ):
        raise EmailDeliveryError("Invalid email header value.")

    from_address = (
        f"{MAIL_FROM_NAME} <{MAIL_FROM_EMAIL}>"
        if MAIL_FROM_NAME
        else MAIL_FROM_EMAIL
    )

    payload = {
        "from": from_address,
        "to": [recipient],
        "subject": subject,
        "html": html_body,
        "text": text_body,
    }

    headers = {
        "Authorization": f"Bearer {RESEND_API_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    try:
        response = httpx.post(
            RESEND_API_URL,
            headers=headers,
            json=payload,
            timeout=MAIL_TIMEOUT,
        )

        if response.is_error:
            # Keep provider details in server logs, but do not expose
            # API responses or credentials to application users.
            try:
                provider_error = response.json()
            except ValueError:
                provider_error = response.text[:1000]

            logger.error(
                "Resend rejected email delivery. HTTP status: %s; "
                "provider response: %s",
                response.status_code,
                provider_error,
            )

            raise EmailDeliveryError(
                "The email provider rejected the delivery request. "
                "Check the Resend domain and sender configuration."
            )

        try:
            result = response.json()
        except ValueError as exc:
            logger.exception("Resend returned an invalid JSON response.")
            raise EmailDeliveryError(
                "The email provider returned an invalid response."
            ) from exc

        email_id = result.get("id") if isinstance(result, dict) else None

        if not email_id:
            logger.error("Resend response did not contain an email ID.")
            raise EmailDeliveryError(
                "The email provider did not confirm the email request."
            )

        logger.info(
            "Email successfully submitted to Resend. Email ID: %s",
            email_id,
        )

        return True

    except EmailDeliveryError:
        raise

    except httpx.TimeoutException as exc:
        logger.exception("Timed out while connecting to the Resend API.")
        raise EmailDeliveryError(
            "The email provider did not respond in time."
        ) from exc

    except httpx.RequestError as exc:
        logger.exception("Network error while connecting to the Resend API.")
        raise EmailDeliveryError(
            "Could not connect to the email provider."
        ) from exc

    except Exception as exc:
        logger.exception("Unexpected error during Resend email delivery.")
        raise EmailDeliveryError(
            "An unexpected error occurred during email delivery."
        ) from exc
