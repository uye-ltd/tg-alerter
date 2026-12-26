# Tests

- `tests/` mirrors the layers (`api/`, `services/`, `infra/`, `core/`, `config/`). Shared fakes live in `tests/fakes.py` and shared fixtures in `tests/conftest.py`.
- Tests run in parallel and in random order, with sockets blocked except Unix sockets and loopback. `poe test` enforces 95% coverage. Reproduce an order-dependent failure with `uv run pytest -n 0 -p randomly --randomly-seed=<seed>`.
- Telegram is the loopback fake in `tests/fakes.py`; service tests use in-memory gateways. The fake holds `getUpdates` open until `push()` and records it in `polls`, apart from `calls`; wait with `wait_calls()` and `wait_polls()`. `fake_monitor()` is the loopback heartbeat monitor.
- Test functions and fixtures need type annotations but no docstrings.
- Run a focused file or `-k` selection before the full suite.
- `tests/test_package.py` asserts that importing the package reads no `.env`, creates no `Settings()` and configures no logging. Fix the import, not the test.
- Every `Settings` field needs a `description` and a line in `.env.example`.
- Wait on events or fake clocks instead of fixed `sleep` calls.
