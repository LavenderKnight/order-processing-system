# API workflows

[Quick start](../README.md) · [Swagger UI](http://localhost:8000/docs) · [OpenAPI](http://localhost:8000/openapi.json)

## Authenticate

Open Swagger, select **Authorize**, enter a username and the matching password from `.env`, leave the client fields blank and select **Authorize** again. Use **Logout** before switching accounts. Access tokens expire after 30 minutes. Outside Swagger, post form-encoded credentials to `/api/v1/token` and send the returned token as a bearer token.

| Operation | Customer (alice, bob) | Admin (admin) |
|---|---|---|
| Read active catalogue | Yes | Yes |
| Place an order | For self | For self |
| Retrieve, list and inspect history | Own orders | All orders |
| Cancel a pending order | Own orders | All orders |
| Advance fulfillment | No | Yes |

Accounts have stable UUIDs. The response field `customer_id` records the username at purchase time. A renamed user retains access, and a new account with the old name cannot access the original orders.

## Manual walkthrough

Use **Try it out** and **Execute** for each operation. The path parameter in Swagger is `oid`. Copy the order UUID from the creation response. Use a unique key per new operation, including each individual status change. The example keys below assume a first run.

### 1. Place and cancel an order

1. In an isolated development stack, run `docker compose stop worker` to keep the order pending while you explore. This pauses processing for all customers on that stack.
2. Sign in as Alice. Call `GET /products` and check the prices of PROD-001 and PROD-002.
3. Call `POST /orders` with key `walk-01` and this JSON body.

```json
{
  "items": [
    {"product_id": "PROD-001", "quantity": 2},
    {"product_id": "PROD-002", "quantity": 1}
  ]
}
```

4. Expect 201, PENDING and a total of `"2298.98"` INR. Save the ID as A. Call `GET /orders/{id}` with A and check the price snapshots.
5. Call `POST /orders/{id}/cancel` with A and key `cancel-01`. Leave the body empty. Expect 200 and CANCELLED. Repeat with a fresh key. The history must still contain exactly two events, PENDING and CANCELLED.
6. Resubmit the original creation body with `walk-01`. Expect 201 and the original PENDING receipt with the same ID. A fresh GET still returns CANCELLED. Change the quantity with the same key and expect 409.
7. Run `docker compose start worker` even if you stop the walkthrough here.

### 2. Process, ship and deliver

1. Submit the same creation body with a **new** key, `walk-02`. Save the returned ID as B.
2. Repeat GET for B after the next tick. Expect PROCESSING. Inspect `GET /orders/{id}/history` for actor SYSTEM and source SCHEDULER. If stalled, see [worker diagnostics](operations.md).
3. Try to cancel B with `cancel-02`. Expect 409. Try PATCH as Alice with `ship-01` and the body below. Expect 403.
4. Switch to admin. Call `PATCH /orders/{id}/status` for B with `ship-02` and the following body.

```json
{"status":"SHIPPED"}
```

5. Repeat PATCH with `deliver-02` and `{"status":"DELIVERED"}`. History should show PENDING, PROCESSING, SHIPPED and DELIVERED. Skipping shipment or reopening the order returns 409.
6. Switch to Bob. Reading Alice’s order or history returns 404. Switch back to Alice and verify the same ID returns 200.

### 3. Filter and paginate

Call `GET /orders?limit=1` as Alice. When `has_next` is true, paste the full `next_cursor` into the cursor field and execute again. Start a new query without a cursor and set status to CANCELLED. A should appear among the results. Changing the filter or account while reusing a cursor returns 400.

## HTTP contract

Paths below are relative to `/api/v1`. Pass the login result as `Authorization: Bearer <access_token>`. A fresh **Idempotency-Key** header is required for each distinct order mutation. Reuse the same key and body for retries. A UUID is a convenient choice.

| Method and path | Purpose | Success |
|---|---|---|
| POST /token | Form fields username and password | 200 |
| GET /products | Active catalogue and INR prices | 200 |
| POST /orders | Create a pending order | 201 + Location |
| GET /orders/{id} | Current order with price snapshots | 200 |
| GET /orders?status=PENDING&limit=20 | Newest first, optional filter and cursor | 200 |
| PATCH /orders/{id}/status | Admin fulfillment change | 200 |
| POST /orders/{id}/cancel | Cancel while pending, no body | 200 |
| GET /orders/{id}/history | Chronological audit trail | 200 |

## Validation and retry semantics

Send 1–100 distinct active products, each with an integer quantity of 1–1000. Unknown fields, including caller-supplied prices, are rejected. Decimal amounts are returned as strings. For a manual status update use `{"status":"PROCESSING"}`, then SHIPPED, then DELIVERED. Only the cancel endpoint can set CANCELLED. Repeating the current state leaves timestamps and history unchanged.

- Missing or malformed keys and invalid cursors return 400. Authentication failures return 401, and customer fulfillment attempts return 403. Missing and inaccessible orders both return 404.
- Illegal transitions and key reuse with a different payload return 409. Invalid items or request schemas return 422. Database errors return 503. Use X-Correlation-ID to investigate.
- Keys accept 1–128 ASCII letters, digits or `._:-`. Scope is caller, operation and resource. Successful retries replay the original order body and status with `Idempotency-Replayed: true`, even after subsequent transitions. GET returns current state. Array order matters. Failed writes roll back the claim. A new key or an expired key may create another order.
- Pass next_cursor unchanged with the same filter and identity. Cursors are signed, expire after one hour and are not encrypted. Limit is 1–100. Pages are not a point-in-time snapshot.

If a connection fails after submission, retry with the original key and body. A key expires after 24 hours by default. After expiry, reconcile against order history before retrying. Keep the response correlation ID for [log investigation](observability.md).
