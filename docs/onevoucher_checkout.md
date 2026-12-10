# Lumina 1Voucher checkout and administrator verification

## Workflow

Flash's merchant API is not available to Lumina yet. The current workflow is
therefore a customer-submitted voucher followed by manual administrator
verification. Lumina does not claim to have independently validated a voucher.

1. The customer creates a ZAR subscription checkout.
2. The customer submits a 16-digit voucher PIN.
3. Lumina encrypts the PIN immediately using Fernet and stores only ciphertext.
   A keyed HMAC fingerprint is stored separately for duplicate-PIN detection.
4. Lumina marks the payment transaction as processing and activates
   the subscription for one calendar month. The voucher is flagged pending
   administrator verification.
5. An authorised administrator retrieves the decrypted PIN through the
   protected admin endpoint and checks/redeems it externally.
6. The administrator approves or invalidates the voucher.
7. An invalid voucher cancels the subscription and adds one strike to the
   paying account. At three active strikes the account is terminated and all
   customer sessions are revoked.
8. Administrators can reverse an individual strike with a reason, or reinstate
   a terminated account. Reinstatement preserves strikes unless the admin
   explicitly sets `reset_strikes: true`.

Every submitted voucher PIN is recorded in `onevoucher_voucher_registry` by its
HMAC fingerprint. This is a permanent, global one-time-use ledger: it blocks the
same PIN across different accounts and subscriptions, including after a voucher
is invalidated or its original account/subscription/payment records are deleted.
The migration backfills this registry from all existing `onevoucher_payments`
rows. The registry stores fingerprints and non-FK reference IDs, never raw PINs.

Strikes apply across the customer's entire account, not to a single checkout.
A reversed strike is removed from the account-wide active strike count. Reversing a strike does not automatically reactivate a cancelled subscription; the customer must submit a corrected voucher through a new checkout.
Customer login and existing API sessions are blocked while account status is
`terminated`.

## Encryption keys

Set these as environment variables in local development and Render:

```env
ONEVOUCHER_PIN_ENCRYPTION_KEY=YOUR_FERNET_KEY
ONEVOUCHER_PIN_FINGERPRINT_KEY=YOUR_LONG_RANDOM_HMAC_SECRET
```

Generate the Fernet key once:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Generate the fingerprint secret:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Keep both keys private, stable, backed up securely, and identical across
deployments that need to decrypt existing voucher records. Losing or changing
the encryption key makes existing stored voucher PINs unrecoverable. Never
commit either key. Do not log decrypted PINs.

## Database migration

Run `database/sql/onevoucher_payments.sql` against the same PostgreSQL
database as the backend. It is safe to rerun. It upgrades the existing
fingerprint-only table, adds encrypted PIN and admin review fields, and adds
account-wide strike/termination fields.

Older voucher rows created before this upgrade have no encrypted PIN and
cannot be recovered from their HMAC fingerprints. They remain in history but
their PIN cannot be revealed.

## Customer API

All customer endpoints require a normal Lumina Bearer token.

### 1. Create checkout

`POST /api/v1/onevoucher/checkout`

```json
{
  "plan_id": "YOUR-PLAN-UUID",
  "idempotency_key": "onevoucher-checkout-unique-attempt-001"
}
```

The amount comes from the plan's existing `price_minor` field; 6999 is R69.99.

### 2. Submit PIN and activate subscription

`POST /api/v1/onevoucher/redeem`

```json
{
  "transaction_id": "TRANSACTION-UUID-FROM-CHECKOUT",
  "pin": "1234567890123456"
}
```

A validly formatted PIN is accepted and encrypted; this is not an automatic
voucher validity check. The subscription activates immediately while the payment transaction remains in processing pending admin review. The API
returns `voucher_entry_id` for traceability.

### 3. Check status

`GET /api/v1/onevoucher/transactions/{transaction_id}`

Returns the account ID, account strike count/status, subscription and safe
voucher review metadata. It never returns the PIN or fingerprint.

## Administrator API

All routes require an administrator Bearer token. The PIN reveal, review,
strike reversal and reinstatement actions are limited to `admin` and
`super_admin` roles; `support` cannot retrieve PINs or change account status.
PIN retrieval and administrative decisions are recorded in `admin_audit_logs`.

- `GET /api/v1/admin/onevoucher/queue` — list voucher submissions awaiting review.
- `GET /api/v1/admin/onevoucher/vouchers/{entry_uuid}/pin` — decrypt and return the PIN.
- `POST /api/v1/admin/onevoucher/vouchers/{entry_uuid}/review` — approve or invalidate.
- `POST /api/v1/admin/onevoucher/vouchers/{entry_uuid}/reverse-strike` — reverse an applied strike.
- `POST /api/v1/admin/onevoucher/accounts/{account_id}/reinstate` — reinstate a terminated account.

Approve body:

```json
{"valid": true, "notes": "Checked and redeemed in the 1Voucher merchant portal."}
```

Invalidate body:

```json
{"valid": false, "notes": "Voucher was rejected by the merchant portal."}
```

Reverse strike body (the customer must create a new checkout for a corrected voucher):

```json
{"reason": "Customer provided evidence that the PIN was mistyped during submission."}
```

Reinstate body:

```json
{"reason": "Account reviewed and reinstated by support.", "reset_strikes": false}
```

When `reset_strikes` is false, previous active strikes remain. The admin must
explicitly choose true to clear the account's active strike count.

## Important operational note

Because subscriptions activate before an admin validates the voucher, this
workflow has fraud and revenue risk. Keep the review queue monitored and
consider limiting the provisional access window or restricting high-risk
account actions until review. Creator benefits/commissions are held until an
administrator approves the voucher.

## Future Flash integration

When Lumina obtains merchant onboarding, credentials and current Flash API
documentation, replace the manual verification step with a real provider
adapter. Until then, do not describe the manual workflow as live Flash
redemption. Never put merchant credentials or customer PINs in GitHub or chat.

## Stacked monthly subscriptions

Customers may purchase another subscription while a paid subscription is active. Once the new payment succeeds (or a 1Voucher PIN is submitted), Lumina schedules the new subscription immediately after the latest active paid subscription period for that account. The next subscription is recorded as active but its future `current_period_start` prevents it from granting access early.

Monthly billing duration is determined by the number of days in the month in which that individual subscription period starts. Lumina adds that exact number of days to the start timestamp and preserves the time of day. For example, a subscription starting 5 January receives 31 days and ends 5 February; one starting 5 February 2027 receives 28 days and ends 5 March; one starting 5 February 2028 receives 29 days and ends 5 March. A subscription starting 31 January receives all 31 days and ends 3 March, rather than being shortened to February's last day. A 5 April start receives 30 days and ends 5 May. Periods use an exclusive end boundary: the next subscription starts exactly when the previous period ends, avoiding overlap and an access gap. For queued purchases, the month used to determine duration is the month in which the queued subscription actually starts, not the purchase/payment date.

The queued-period calculation is used by the active subscription payment flows. Card2Crypto checkout has been retired; its old unpaid pending attempts are cancelled automatically when the customer next starts a 1Voucher checkout. Paid, processing, or otherwise non-terminal provider records are not silently discarded. New Card2Crypto checkout and provider-discovery requests return HTTP 410 Gone. A genuine pending 1Voucher checkout still blocks duplicate submissions.
