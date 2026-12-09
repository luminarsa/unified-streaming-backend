# Lumina 1Voucher checkout

## Current implementation state

The 1Voucher checkout foundation is registered under `/api/v1/onevoucher`.
It creates a pending Lumina subscription and ZAR payment transaction, accepts
16-digit PIN submissions, records one row per attempt, prevents duplicate PIN
submissions using a SHA-256 fingerprint, and activates the subscription only
after a successful provider result matching the checkout amount.

**The live Flash API is not connected yet.** Flash requires a merchant account,
account-specific API credentials, and its current integration documentation.
Until those are supplied, `ONEVOUCHER_MODE=flash` fails closed and never
pretends a PIN was redeemed.

## Database

Run `database/sql/onevoucher_payments.sql` once against the same PostgreSQL
database as the backend. It is safe to rerun.

## Non-production end-to-end simulation

Set these environment variables only in a local/test deployment. The fingerprint secret must be a long random secret; alternatively, the existing PAYMENT_ENCRYPTION_KEY is used as a fallback:

```env
ONEVOUCHER_MODE=mock
ONEVOUCHER_PIN_FINGERPRINT_KEY=replace-with-a-long-random-secret
ENVIRONMENT=development
```

Restart the backend after changing environment variables.

The mock provider accepts only this reserved test PIN:

```text
1111222233334444
```

Any other valid 16-digit PIN is recorded as a failed, unredeemed attempt.
The mock provider is explicitly blocked when `ENVIRONMENT` is `production`
or `prod`. Never use the mock setting in production.

## API flow

All endpoints require the customer's normal Lumina Bearer access token.

### 1. Create checkout

`POST /api/v1/onevoucher/checkout`

```json
{
  "plan_id": "YOUR-PLAN-UUID",
  "idempotency_key": "onevoucher-checkout-unique-attempt-001"
}
```

The amount is read from the plan's existing `price_minor` field and converted
from cents to ZAR. For example, 6999 becomes R69.99. The API returns
`subscription_id` and `transaction_id`. The subscription remains pending.

### 2. Submit voucher PIN

`POST /api/v1/onevoucher/redeem`

```json
{
  "transaction_id": "TRANSACTION-UUID-FROM-CHECKOUT",
  "pin": "1111222233334444"
}
```

A successful mock result marks the payment transaction completed, marks the
voucher attempt redeemed/successful, and activates the subscription for one
calendar month. A rejected mock PIN is recorded as failed/unredeemed; the
checkout remains pending so the customer can submit another voucher.

### 3. Check payment status

`GET /api/v1/onevoucher/transactions/{transaction_id}`

Returns the payment state and safe voucher-attempt metadata. It never returns
the submitted PIN or its fingerprint.

## Flash onboarding required before live use

Contact Flash via the official 1Voucher business support channel and request:
- Merchant onboarding and written approval to accept 1Voucher for Lumina subscriptions.
- Current merchant API documentation and environment/base URLs.
- The correct platform for the new merchant account (including whether it is
  Keycloak + Glu Control).
- Client ID, client secret, API key, merchant account number and any store ID
  or other required identifiers.
- Test/sandbox credentials, redemption/status operations, timeout/retry rules,
  and confirmation of the amount/partial-redemption/change-voucher behaviour.
- Settlement, fees, reconciliation and support procedures.

Do not send PINs or merchant secrets in GitHub issues, source code, or chat.
Store issued credentials as Render environment variables after the live adapter
has been implemented against Flash's supplied documentation.
