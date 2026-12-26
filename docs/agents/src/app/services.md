# Services

- `src/app/services/` holds alert types, rendering, delivery and button rules, readiness, heartbeat, errors and ports. It never imports Aiogram, aiohttp, httpx, Pydantic or settings.
- A port is a `Protocol` next to the service that needs it (`MessageGateway` and `DeliveryStore` in `notifier.py`, `Monitor` in `heartbeat.py`); infrastructure implements it.
- Expected failures raise a subclass of `ServiceError` in `errors.py`.
- Rendering must be deterministic for a given group and its marks: the notifier compares texts to skip repeats. Never render the current time; the notifier drops expired mutes before rendering.
- `marks.py` holds what people decided with the buttons, `presses.py` the actions and their times. Marks change only through `AlertNotifier.mark`, under the lock that serialises deliveries.
- The notifier uses wall-clock time, injected as `clock`, because the time of the last sound and the end of a mute must stay meaningful after a restart.
