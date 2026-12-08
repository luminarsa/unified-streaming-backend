# Card2Crypto integration

Lumina uses Card2Crypto's **Smart Hosted** flow. This is the optional hosted selector documented at `https://pay.card2crypto.org/pay.php`. It is intentionally different from the direct-provider `process-payment.php` flow, which requires a specific provider ID such as `moonpay`, `stripe`, or `creditcard`.

## Lumina checkout sequence

1. The authenticated customer calls `POST /api/v1/card2crypto/checkout` with `plan_id` and an idempotency key.
2. Lumina validates the account/plan and creates pending subscription and transaction records.
3. Lumina requests a temporary receiving wallet from `GET https://api.card2crypto.org/control/wallet.php`, passing the configured Polygon merchant address and the HTTPS callback URL.
4. Lumina builds the optional Smart Hosted URL using `GET https://pay.card2crypto.org/pay.php` with:
   - `address`: Card2Crypto's returned encrypted `address_in`
   - `amount`: USD amount, formatted to two decimals
   - `email`: URL-encoded email
   - `currency=USD`
   - `domain=pay.card2crypto.org`
5. The customer completes payment on Card2Crypto's hosted page.
6. Card2Crypto calls Lumina's `GET /api/v1/card2crypto/callback`. Lumina authenticates the callback token, validates the reference, validates the receiving address when the provider supplies it, validates coin/transaction hashes and amount, then atomically completes the transaction and activates the subscription.

## Provider APIs used

| Purpose | Documented endpoint |
|---|---|
| Create temporary wallet | `https://api.card2crypto.org/control/wallet.php` |
| Smart Hosted selector | `https://pay.card2crypto.org/pay.php` |
| Direct selected provider (not Lumina's current hosted-selector mode) | `https://pay.card2crypto.org/process-payment.php` |
| Currency conversion | `https://api.card2crypto.org/control/convert.php?from=EUR&value=1258.31` |
| Provider availability | `https://api.card2crypto.org/control/provider-status` |
| Payment status | `https://card2crypto.org/control/payment-status.php?ipn_token=...` |

Lumina exposes the provider availability response at `GET /api/v1/card2crypto/providers`. The payment-status endpoint is available in the provider client for exceptional reconciliation; the supplied documentation notes that it may return no response body, so it is not used as the normal payment confirmation mechanism. The callback remains the normal activation path.

## Callback and trust boundaries

Lumina adds a random `callback_token` to the callback URL and stores only its SHA-256 fingerprint. The provider callback must preserve the callback URL's original query parameters (including Lumina's `number` and `callback_token`). The callback event fields documented by Card2Crypto include `number`, `value_coin`, `coin`, `txid_in`, and `txid_out`; some callback variants may also include `address_in` and `value_forwarded_coin`. Lumina verifies `address_in` whenever present.

The supported payment coins are `polygon_usdc` and `polygon_usdt`. A successful callback is checked against the expected USD amount with a two-cent tolerance before the subscription is activated.

## Required environment

- `CARD2CRYPTO_MERCHANT_WALLET`: Polygon merchant wallet address.
- `PUBLIC_BACKEND_URL`: public HTTPS base URL for the Lumina API.
- `PAYMENT_ENCRYPTION_KEY`: current 32-byte AES-256 key encoded as Base64.

For rotation, set `PAYMENT_ENCRYPTION_KEY_PREVIOUS` to the old Base64 key temporarily. New values are encrypted only with `PAYMENT_ENCRYPTION_KEY`; decryption tries the current key and then the previous key. After all old encrypted records have been re-encrypted, remove the previous key. Do not commit either key to source control.

## Important distinction: Smart Hosted vs direct provider

The documented `pay.php` Smart Hosted page uses `domain=pay.card2crypto.org`; it does **not** use `provider=hosted`. The documented `process-payment.php` flow instead requires a real provider ID. Lumina currently chooses Smart Hosted so Card2Crypto can present the available payment providers to the customer. The direct-provider endpoint should only be used if Lumina later adds an explicit provider-selection step.
