import base64
import unittest
from unittest.mock import patch

from app.core.config import settings
from app.services.payment_security import decrypt_payment_token, encrypt_payment_token


class PaymentEncryptionRotationTests(unittest.TestCase):
    def test_previous_key_can_decrypt_existing_records(self):
        old_key = base64.b64encode(b"O" * 32).decode("ascii")
        new_key = base64.b64encode(b"N" * 32).decode("ascii")

        with patch.object(settings, "payment_encryption_key", old_key), patch.object(
            settings, "payment_encryption_key_previous", ""
        ):
            old_ciphertext = encrypt_payment_token("existing-ipn-token")

        with patch.object(settings, "payment_encryption_key", new_key), patch.object(
            settings, "payment_encryption_key_previous", old_key
        ):
            self.assertEqual(decrypt_payment_token(old_ciphertext), "existing-ipn-token")
            new_ciphertext = encrypt_payment_token("new-ipn-token")
            self.assertEqual(decrypt_payment_token(new_ciphertext), "new-ipn-token")

    def test_encryption_requires_current_key(self):
        with patch.object(settings, "payment_encryption_key", ""), patch.object(
            settings, "payment_encryption_key_previous", ""
        ):
            with self.assertRaises(RuntimeError):
                encrypt_payment_token("token")


if __name__ == "__main__":
    unittest.main()
