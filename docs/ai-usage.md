# AI collaboration log

## Lifecycle

ChatGPT helped analyze scheduling, retry semantics and cancellation races. Codex implemented the domain rules and pytest matrix.

An early transition table included cancellation alongside fulfillment. Reusing that table directly for the generic status endpoint could bypass the separate cancellation operation. The implementation splits the commands. The tests exercise all 25 status pairs and five cancellation inputs, including retries.

These tests verify pure decisions only. Database races, authorization and replay after subsequent transitions require separate integration tests.

Ruff caught mixed line endings in the generated Python files on Windows. Running the formatter and repeating the checks resolved the issue.

## PostgreSQL catalogue

The generated insert test passed at runtime but failed strict mypy because the inferred table type lacked an insert method. Switched to SQLAlchemy insert(Product). Tested the migration in both directions on disposable PostgreSQL 17.12 outside Docker.
