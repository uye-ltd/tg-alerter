# Services

- `src/app/services/` holds alert types, rendering, delivery rules, readiness, errors and ports. It never imports Aiogram, aiohttp, Pydantic or settings.
- A port is a `Protocol` next to the service that needs it (`MessageGateway` and `DeliveryStore` in `notifier.py`); infrastructure implements it.
- Expected failures raise a subclass of `ServiceError` in `errors.py`.
- Rendering must be deterministic for a given group: the notifier compares texts to skip repeats. Never render the current time.
- The notifier uses wall-clock time, injected as `clock`, because the time of the last sound must stay meaningful after a restart.
