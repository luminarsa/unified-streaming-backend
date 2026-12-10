import unittest
from decimal import Decimal
from types import SimpleNamespace

from cryptography.fernet import Fernet

from app.services.subscriptions import _plan_display_price

from app.models.onevoucher_payment import OneVoucherVoucherRegistry

from app.services.onevoucher import (
    OneVoucherError,
    _plan_amount_zar,
    _fingerprint_voucher_pin,
    _encrypt_voucher_pin,
    _decrypt_voucher_pin,
    _is_retired_card2crypto_checkout,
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

    def test_permanent_voucher_registry_has_unique_fingerprint_without_cascading_foreign_keys(self):
        table = OneVoucherVoucherRegistry.__table__
        self.assertTrue(table.c.voucher_fingerprint.primary_key)
        self.assertEqual(len(table.foreign_keys), 0)

    def test_subscription_plan_response_uses_1000_divisor(self):
        plan = SimpleNamespace(price_minor=Decimal("69990"))
        self.assertEqual(_plan_display_price(plan), Decimal("69.99"))

    def test_usd_plan_price_is_not_part_of_zar_display_conversion(self):
        plan = SimpleNamespace(price_minor=Decimal("69990"), paypal_price=Decimal("8.50"))
        self.assertEqual(_plan_display_price(plan), Decimal("69.99"))
        self.assertEqual(plan.paypal_price, Decimal("8.50"))

    def test_onevoucher_checkout_amount_uses_1000_divisor(self):
        plan = SimpleNamespace(price_minor=Decimal("69990"), currency="ZAR", billing_interval="Monthly")
        self.assertEqual(_plan_amount_zar(plan), Decimal("69.99"))


    def test_unpaid_legacy_card2crypto_checkout_can_be_retired(self):
        transaction = SimpleNamespace(id="tx-1", provider="card2crypto", status="pending")
        payment = SimpleNamespace(status="pending")
        self.assertTrue(_is_retired_card2crypto_checkout(
            [transaction], [], [transaction], {"tx-1": payment}
        ))

    def test_card2crypto_checkout_with_paid_provider_record_is_not_retired(self):
        transaction = SimpleNamespace(id="tx-1", provider="card2crypto", status="pending")
        payment = SimpleNamespace(status="paid")
        self.assertFalse(_is_retired_card2crypto_checkout(
            [transaction], [], [transaction], {"tx-1": payment}
        ))

    def test_processing_card2crypto_transaction_is_not_retired(self):
        transaction = SimpleNamespace(id="tx-1", provider="card2crypto", status="processing")
        self.assertFalse(_is_retired_card2crypto_checkout(
            [], [transaction], [transaction], {"tx-1": None}
        ))

    def test_non_card2crypto_pending_checkout_is_not_retired(self):
        transaction = SimpleNamespace(id="tx-1", provider="paypal", status="pending")
        self.assertFalse(_is_retired_card2crypto_checkout(
            [transaction], [], [transaction], {}
        ))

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
