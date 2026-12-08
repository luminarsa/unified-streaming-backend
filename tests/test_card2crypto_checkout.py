import unittest
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

from app.services.card2crypto.checkout import build_smart_hosted_checkout_url


class SmartHostedCheckoutUrlTests(unittest.TestCase):
    def test_matches_documented_smart_hosted_endpoint_and_parameters(self):
        url = build_smart_hosted_checkout_url(
            address_in="encrypted%2Baddress%3D%3D",
            amount=Decimal("103.78"),
            email="john@example.com",
        )
        parsed = urlparse(url)
        params = parse_qs(parsed.query)

        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.netloc, "pay.card2crypto.org")
        self.assertEqual(parsed.path, "/pay.php")
        self.assertEqual(params["address"], ["encrypted%2Baddress%3D%3D"])
        self.assertEqual(params["amount"], ["103.78"])
        self.assertEqual(params["email"], ["john%40example.com"])
        self.assertEqual(params["currency"], ["USD"])
        self.assertEqual(params["domain"], ["pay.card2crypto.org"])
        self.assertNotIn("provider", params)

    def test_amount_is_rounded_to_two_decimal_places(self):
        url = build_smart_hosted_checkout_url(
            address_in="encoded-address",
            amount=Decimal("10.999"),
            email="test@example.com",
        )
        self.assertEqual(parse_qs(urlparse(url).query)["amount"], ["11.00"])


if __name__ == "__main__":
    unittest.main()
