# Architecture decisions

## 1. Keep the consistency boundary local

The system manages one lifecycle. Splitting creation, cancellation and shipping across databases would require coordination to keep a single order consistent. Instead the API and worker share a schema and pure transition rules. They run in separate processes and can have different replica counts. The scheduler never starts inside a web process.

SQLAlchemy Core expresses locking, upserts and batch updates. The catalogue uses a declarative model. Both share metadata for Alembic. The service explicitly uses SQLAlchemy transactions. This deliberately limits abstraction and ties persistence to PostgreSQL. The domain stays portable. The CLI migration runs synchronously before traffic starts.

## 2. Model transitions as data

| Current | Permitted business change |
|---|---|
| PENDING | PROCESSING or cancellation |
| PROCESSING | SHIPPED |
| SHIPPED | DELIVERED |
| DELIVERED, CANCELLED | None |

The worker and API use the same domain policy. A table and a separate cancellation function suffice while states only govern transitions. Introduce state objects if states gain substantially different behavior. The unique history constraint on (order_id, status) relies on the no-return rule. Reopening orders would require a new event sequence design.

Manual changes lock the visible order before validation. The update also checks its old status. Cancellation wins if it locks and commits first. If processing wins, cancellation observes PROCESSING and returns 409. An identical state request skips writes to orders and history. The audit write and business mutation commit together. A trigger rejects ordinary history updates, deletes and truncation. A privileged database administrator still controls the schema.

## 3. Recover from response loss

A PostgreSQL unique key arbitrates concurrent claims. A competing insert waits for the winner. Under READ COMMITTED a subsequent statement can see its committed response. Rollback allows another claimant to proceed. Requests are hashed after schema validation with sorted object keys. The persisted result contains the receipt, not credentials. Historical replay can intentionally differ from current state.

This is bounded deduplication. It cannot protect against a client changing keys, requesting again after expiry, or an external side effect outside the transaction. Introduce a transactional outbox and idempotent consumers if the service publishes integration events.

## 4. Sweep by schedule, not age

The stated five minutes is execution frequency. An order created just before a tick may process immediately. There is no guaranteed cancellation window. The aligned boundary uses UTC epoch multiples. Synchronize clocks across deployments. Each run captures a fixed cutoff. Later orders wait until a future sweep.

Each batch selects eligible rows in (created_at, id) order with FOR UPDATE SKIP LOCKED. A data-modifying CTE changes the state and appends history in one statement. Other workers skip locked candidates. Rows locked by unrelated transactions may wait for the next tick. A crash rolls back only the current batch. Previously committed rows are no longer eligible. Empty sweeps also clean up expired response records. Overlapping runs are suppressed per process. Monitor last successful sweep, duration and backlog to detect starvation.

## 5. Scale from measurements

Keyset pagination uses (created_at, id) to break ties. Composite indexes support admin and customer listing with or without status. A partial index covers pending work. The additional indexes cost storage and writes. Check actual plans and remove unused indexes as workload data arrives. Two bounded reads hydrate orders and their immutable line items without one query per order.

Budget up to ten connections per process (eight pooled plus two overflow), with extra headroom for migrations and operations. Adding replicas can exhaust the database. Track pool pressure, query plans and tail latency before adding replicas or a pooler. Reads after writes use the primary. Large historical data volumes could justify archival. Read replicas would require a consistency policy.

## 6. Deployment and trust

Customer identity comes from a verified bearer token. Roles are loaded per request. Ownership is part of the lookup itself. The demo bootstrap grants the application only the table rights needed for operation. API and worker share this role for simplicity. A production deployment should further separate their permissions. Row-level security could provide an additional isolation boundary.

Trace IDs connect HTTP spans and SQL calls. Business correlation IDs connect an action to its audit rows. Scheduled sweeps are independent traces because a single batch can cover many original requests. Metrics use stable labels. They are operational estimates, not accounting records.

## 7. Separate identity from the receipt label

Accounts have generated UUIDs. The username remains a unique login and the v1 customer_id remains the username at purchase time. Never authorize by that historical label. Account UUIDs scope order access, pagination, JWT subjects and replay keys. New API history rows store the actor UUID alongside the name at the time. Scheduler events and legacy history have no actor UUID.

For an existing installation, back up the database and stop the API and worker before upgrading. The migration backfills ownership and replay keys and rebuilds indexes under table locks. Restart with the matching code and sign in again. Old tokens and cursors are invalid. Rollback restores username-based ownership using current names and drops the new IDs. It cannot recover those IDs on a subsequent upgrade. A rollback after account renames requires rotating the token secret and invalidating old replay entries before reopening traffic.

## 8. Relational model

```mermaid
erDiagram
    ACCOUNTS ||--o{ ORDERS : owns
    ACCOUNTS ||--o{ IDEMPOTENCY : scopes
    ACCOUNTS o|--o{ ORDER_HISTORY : acts
    ORDERS ||--|{ ORDER_ITEMS : contains
    PRODUCTS ||--o{ ORDER_ITEMS : supplies
    ORDERS ||--|{ ORDER_HISTORY : records
```

| Table | Keys and invariants |
|---|---|
| accounts | UUID primary key, unique username. Renames preserve ownership. |
| products | Product ID and active catalogue price. |
| orders | UUID primary key, owner_id references accounts.id. customer_id preserves the original display label. |
| order_items | Composite key (order_id, product_id) prevents duplicate lines. unit_price snapshots the purchase price. |
| order_history | Unique (order_id, status) enforces one event per state. actor_id is optional for scheduler and legacy events. |
| idempotency | Composite key (caller, operation, key). The caller UUID scopes the saved receipt independently of the username. |

The application creates the initial history event and all lines in the same transaction as the order. See the [schema definitions](../../src/order_processing/infrastructure/tables.py) and [operational queries](../operations.md).
