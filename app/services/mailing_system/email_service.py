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


def _sender_registry() -> dict:
    """Return the approved sender identities configured for Lumina."""

    return {
        "verification": {
            "label": "Verification",
            "email": os.getenv("MAIL_SENDER_VERIFICATION_EMAIL") or os.getenv("MAIL_FROM_EMAIL"),
            "name": os.getenv("MAIL_SENDER_VERIFICATION_NAME") or MAIL_FROM_NAME or "Lumina",
        },
        "marketing": {
            "label": "Marketing",
            "email": os.getenv("MAIL_SENDER_MARKETING_EMAIL"),
            "name": os.getenv("MAIL_SENDER_MARKETING_NAME", "Lumina Marketing"),
        },
        "creator_partnerships": {
            "label": "Creator Partnerships",
            "email": (
                os.getenv("MAIL_SENDER_CREATOR_PARTNERSHIPS_EMAIL")
                or "cpteam.mail@luminatv.xyz"
            ),
            "name": os.getenv(
                "MAIL_SENDER_CREATOR_PARTNERSHIPS_NAME",
                "Lumina Creator Partnerships",
            ),
        },
        "finance": {
            "label": "Finance",
            "email": (
                os.getenv("MAIL_SENDER_FINANCE_EMAIL")
                or "finance.mail@luminatv.xyz"
            ),
            "name": os.getenv("MAIL_SENDER_FINANCE_NAME", "Lumina Finance"),
        },
    }


def list_email_senders() -> list[dict]:
    """Return safe sender metadata; never expose Resend credentials."""

    return [
        {
            "handle": handle,
            "label": sender["label"],
            "email": sender["email"],
            "name": sender["name"],
            "configured": bool(sender["email"]),
        }
        for handle, sender in _sender_registry().items()
    ]


def _resolve_sender(sender_handle: str | None) -> tuple[str, str]:
    handle = sender_handle or "verification"
    sender = _sender_registry().get(handle)

    if sender is None:
        raise EmailDeliveryError("The selected sender identity is not allowed.")

    email = sender["email"]
    if not email:
        raise EmailDeliveryError(
            f"The {sender['label']} sender is not configured. "
            "Set its sender email environment variable."
        )

    return email, sender["name"] or "Lumina"


def send_email(
    recipient: str,
    subject: str,
    html_body: str,
    text_body: str,
    sender_handle: str | None = None,
) -> bool:
    """
    Send an HTML email with a plain-text fallback through Resend.

    Existing transactional callers continue to use the verification sender
    by default. Administrative callers may select an approved sender handle.
    """

    if not RESEND_API_KEY:
        raise EmailDeliveryError("RESEND_API_KEY is not configured.")

    sender_email, sender_name = _resolve_sender(sender_handle)

    if (
        not recipient
        or "\\r" in recipient
        or "\\n" in recipient
        or not subject
        or "\\r" in subject
        or "\\n" in subject
        or "\\r" in sender_email
        or "\\n" in sender_email
        or "\\r" in sender_name
        or "\\n" in sender_name
    ):
        raise EmailDeliveryError("Invalid email header value.")

    from_address = f"{sender_name} <{sender_email}>"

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
                "Check that the sender domain is verified in Resend."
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
            "Email accepted by Resend. Email ID: %s; sender handle: %s",
            email_id,
            sender_handle or "verification",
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
