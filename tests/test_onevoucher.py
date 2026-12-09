import unittest
from decimal import Decimal
from types import SimpleNamespace

from cryptography.fernet import Fernet

from app.services.onevoucher import (
    OneVoucherError,
    _plan_amount_zar,
    _fingerprint_voucher_pin,
    _encrypt_voucher_pin,
    _decrypt_voucher_pin,
)


class OneVoucherFoundationTests(unittest.TestCase):
    def setUp(self):
        from app.core.config import settings
        self.settings = settings
        self.old_fingerprint_key = settings.onevoucher_pin_fingerprint_key
        self.old_encryption_key = settings.onevoucher_pin_encryption_key
        self.old_payment_encryption_key = settings.payment_encryption_key
        settings.onevoucher_pin_fingerprint_key = "unit-test-fingerprint-secret"
        settings.onevoucher_pin_encryption_key = Fernet.generate_key().decode("ascii")

    def tearDown(self):
        self.settings.onevoucher_pin_fingerprint_key = self.old_fingerprint_key
        self.settings.onevoucher_pin_encryption_key = self.old_encryption_key
        self.settings.payment_encryption_key = self.old_payment_encryption_key

    def test_plan_price_converts_minor_units_to_zar(self):
        plan = SimpleNamespace(price_minor=Decimal("6999"), currency="ZAR", billing_interval="Monthly")
        self.assertEqual(_plan_amount_zar(plan), Decimal("69.99"))

    def test_pin_is_encrypted_at_rest_and_decryptable(self):
        pin = "0011223344556677"
        encrypted = _encrypt_voucher_pin(pin)
        self.assertNotEqual(encrypted, pin)
        self.assertNotIn(pin, encrypted)
        self.assertEqual(_decrypt_voucher_pin(encrypted), pin)

    def test_fingerprint_is_keyed_and_deterministic(self):
        pin = "0011223344556677"
        first = _fingerprint_voucher_pin(pin)
        self.assertEqual(first, _fingerprint_voucher_pin(pin))
        self.assertNotEqual(first, _fingerprint_voucher_pin("0011223344556678"))
        self.assertNotEqual(first, pin)

    def test_encryption_fails_closed_without_key(self):
        self.settings.onevoucher_pin_encryption_key = ""
        with self.assertRaises(OneVoucherError):
            _encrypt_voucher_pin("0011223344556677")

    def test_fingerprint_fails_closed_without_key(self):
        self.settings.onevoucher_pin_fingerprint_key = ""
        self.settings.payment_encryption_key = ""
        with self.assertRaises(OneVoucherError):
            _fingerprint_voucher_pin("0011223344556677")


if __name__ == "__main__":
    unittest.main()
