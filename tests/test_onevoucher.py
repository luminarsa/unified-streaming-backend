import unittest
from decimal import Decimal
from types import SimpleNamespace

from app.services.onevoucher import (
    MOCK_TEST_PIN,
    OneVoucherError,
    _plan_amount_zar,
    _redeem_with_configured_provider,
    _fingerprint_voucher_pin,
)


class OneVoucherFoundationTests(unittest.TestCase):
    def setUp(self):
        from app.core.config import settings
        self.settings = settings
        self.old_mode = settings.onevoucher_mode
        self.old_environment = settings.environment
        self.old_fingerprint_key = settings.onevoucher_pin_fingerprint_key
        settings.onevoucher_pin_fingerprint_key = "unit-test-fingerprint-secret"

    def tearDown(self):
        self.settings.onevoucher_mode = self.old_mode
        self.settings.environment = self.old_environment
        self.settings.onevoucher_pin_fingerprint_key = self.old_fingerprint_key

    def test_plan_price_converts_minor_units_to_zar(self):
        plan = SimpleNamespace(price_minor=Decimal("6999"), currency="ZAR", billing_interval="Monthly")
        self.assertEqual(_plan_amount_zar(plan), Decimal("69.99"))

    def test_mock_provider_accepts_only_documented_test_pin(self):
        self.settings.onevoucher_mode = "mock"
        self.settings.environment = "development"
        result = _redeem_with_configured_provider(MOCK_TEST_PIN, Decimal("69.99"))
        self.assertTrue(result["successful"])
        self.assertEqual(result["amount"], Decimal("69.99"))
        self.assertTrue(result["provider_transaction_id"].startswith("MOCK-"))

    def test_mock_provider_rejects_other_pin_without_activating(self):
        self.settings.onevoucher_mode = "mock"
        self.settings.environment = "development"
        result = _redeem_with_configured_provider("9999888877776666", Decimal("69.99"))
        self.assertFalse(result["successful"])
        self.assertEqual(result["failure_code"], "MOCK_VOUCHER_REJECTED")

    def test_mock_provider_is_blocked_in_production(self):
        self.settings.onevoucher_mode = "mock"
        self.settings.environment = "production"
        with self.assertRaises(OneVoucherError):
            _redeem_with_configured_provider(MOCK_TEST_PIN, Decimal("69.99"))

    def test_pin_fingerprint_uses_a_keyed_one_way_digest(self):
        self.settings.onevoucher_pin_fingerprint_key = "test-only-secret-key"
        first = _fingerprint_voucher_pin(MOCK_TEST_PIN)
        second = _fingerprint_voucher_pin(MOCK_TEST_PIN)
        other = _fingerprint_voucher_pin("1111222233334445")
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertNotEqual(first, MOCK_TEST_PIN)

    def test_disabled_provider_fails_closed(self):
        self.settings.onevoucher_mode = "disabled"
        with self.assertRaises(OneVoucherError):
            _redeem_with_configured_provider(MOCK_TEST_PIN, Decimal("69.99"))


if __name__ == "__main__":
    unittest.main()
