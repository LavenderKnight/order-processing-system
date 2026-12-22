# AI-assisted engineering record

ChatGPT supported requirements analysis, design trade-offs and test planning. Codex generated and edited implementation files, ran checks and investigated failures. The developer selected the stack, clarified the schedule and required mandatory idempotency for every order mutation. No customer data or recruiter correspondence belongs in the repository.

| Area | Finding | Change and evidence |
|---|---|---|
| Requirements | A five-minute sweep could be confused with a guaranteed wait. | Chose an aligned sweep and tested a cutoff before order creation, then a live scheduled transition. |
| Lifecycle | A general status endpoint accepting CANCELLED could bypass the dedicated command. | Separated cancellation from fulfillment. The domain matrix covers all 25 status pairs and five cancellation inputs. |
| Retry policy | An initial optional-key proposal left callers able to omit retry protection. Current-state comparison alone loses the original result after subsequent updates. | Required scoped keys. Six concurrent identical requests yielded one creation and five replays. A delayed retry returned the processing receipt after shipping. |
| SQLAlchemy | The first catalogue insert test ran, but strict mypy rejected the inferred table type. | Used insert(Product) and repeated runtime and static checks. |
| Scheduling | A scheduler per web process duplicates jobs. A single cleanup batch also limits reclamation under sustained traffic. | Separate worker, PostgreSQL lock skipping and repeated bounded cleanup. Two concurrent sweeps and cancellation were tested together. |
| Windows runtime | The HTTP test transport passed but the first live Uvicorn login returned 503 with a Psycopg InterfaceError. | Added a selector-loop launcher. Repeated a real HTTP demo with separate API and scheduler processes. |
| OpenAPI | The initial header default made Swagger show an optional key despite runtime rejection. | Required the header in the signature and mapped missing keys to 400. |
| Privileges | The first Compose draft reused the migrator login. | Added restricted runtime grants and reran the live demo under that role. |
| Monitoring | Static configuration alone did not establish trace delivery. | Read Prometheus metrics and decoded OTLP exports from both running processes with a local receiver. |

## Verification limits

The development sandbox could validate Compose configuration but could not access the Docker engine. PostgreSQL tests and live HTTP checks ran against a temporary PostgreSQL 17.12 instance. The repository includes CI for independent container verification. Check its latest run before relying on container results. No production traffic or performance guarantees are inferred from the demo.
