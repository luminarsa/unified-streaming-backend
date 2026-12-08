import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings


def _decode_encryption_key(encoded_key: str, setting_name: str) -> bytes:
    if not encoded_key:
        raise RuntimeError(f"{setting_name} is missing from environment settings.")
    try:
        key = base64.b64decode(encoded_key, validate=True)
    except Exception as exc:
        raise RuntimeError(f"{setting_name} must be valid Base64.") from exc
    if len(key) != 32:
        raise RuntimeError(f"{setting_name} must decode to exactly 32 bytes.")
    return key


def _get_encryption_key() -> bytes:
    """Return the current key used for all new encryption."""
    return _decode_encryption_key(
        settings.payment_encryption_key,
        "PAYMENT_ENCRYPTION_KEY",
    )


def _get_decryption_keys() -> list[bytes]:
    """Current key first, then optional previous key for rotation."""
    keys = [_get_encryption_key()]
    previous = getattr(settings, "payment_encryption_key_previous", "")
    if previous:
        previous_key = _decode_encryption_key(
            previous,
            "PAYMENT_ENCRYPTION_KEY_PREVIOUS",
        )
        if previous_key not in keys:
            keys.append(previous_key)
    return keys


def encrypt_payment_token(token: str) -> str:
    """Encrypt a payment token using AES-256-GCM and the current key."""
    if not token:
        raise ValueError("Payment token cannot be empty.")
    nonce = os.urandom(12)
    encrypted = AESGCM(_get_encryption_key()).encrypt(
        nonce,
        token.encode("utf-8"),
        None,
    )
    return base64.b64encode(nonce + encrypted).decode("utf-8")


def decrypt_payment_token(encrypted_token: str) -> str:
    """Decrypt using the current key, then the optional previous rotation key."""
    try:
        combined = base64.b64decode(encrypted_token, validate=True)
        if len(combined) < 29:
            raise ValueError("Encrypted token is too short.")
        nonce, ciphertext = combined[:12], combined[12:]
        last_error = None
        for key in _get_decryption_keys():
            try:
                return AESGCM(key).decrypt(nonce, ciphertext, None).decode("utf-8")
            except Exception as exc:
                last_error = exc
        raise ValueError("No configured payment key could decrypt this value.") from last_error
    except Exception as exc:
        raise RuntimeError(
            "Unable to decrypt payment token. Check current/previous encryption keys and stored data."
        ) from exc


def fingerprint_payment_token(token: str) -> str:
    """Create a one-way SHA-256 fingerprint for duplicate detection."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
