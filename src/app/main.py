import asyncio
import signal
from typing import final

import structlog
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiohttp import web
from opentelemetry import trace

from app.api.routes import create_http_app
from app.config import Settings, load_settings
from app.container import AppContainer
from app.core.logging import configure_logging
from app.core.telemetry import configure_tracing
from app.infra.storage import SqliteDeliveryStore
from app.infra.telegram import TelegramGateway
from app.services.notifier import AlertNotifier
from app.services.readiness import Readiness


def create_bot(settings: Settings) -> Bot:
    """Build the Bot API client, optionally pointed at another API server."""
    session = None
    if settings.telegram_api_url is not None:
        session = AiohttpSession(api=TelegramAPIServer.from_base(settings.telegram_api_url))
    return Bot(settings.bot_token.get_secret_value(), session=session)


@final
class AlerterApplication:
    """Own one bot client, delivery store and HTTP server."""

    def __init__(self, settings: Settings, bot: Bot | None = None) -> None:
        self.settings = settings
        self.bot = bot or create_bot(settings)
        self._provider = configure_tracing(settings.otlp_endpoint, settings.name)

        gateway = TelegramGateway(
            self.bot,
            chat_id=settings.chat_id,
            message_thread_id=settings.message_thread_id,
            request_timeout=settings.telegram_timeout,
            max_retry_wait=settings.max_retry_wait,
        )
        self._store = None
        if settings.state_path is not None:
            self._store = SqliteDeliveryStore(settings.state_path)
        self.container = AppContainer(
            settings=settings,
            notifier=AlertNotifier(gateway, settings.remind_interval, store=self._store),
            readiness=Readiness(gateway, settings.readiness_timeout, settings.readiness_cache_ttl),
            tracer=(self._provider or trace.NoOpTracerProvider()).get_tracer("app.api"),
        )
        self.http = create_http_app(self.container)
        self._runner: web.AppRunner | None = None

    async def start(self) -> None:
        """Configure logging, restore delivery state and start serving HTTP."""
        configure_logging(self.settings.log_level, self.settings.resolved_log_format)
        try:
            self.container.notifier.restore()
            self._runner = web.AppRunner(
                self.http,
                shutdown_timeout=self.settings.shutdown_grace_seconds,
            )
            await self._runner.setup()
            await web.TCPSite(
                self._runner, self.settings.http_host, self.settings.http_port
            ).start()
        except Exception:
            await self.stop()
            raise
        structlog.get_logger().info("application_started", port=self.settings.http_port)

    async def stop(self) -> None:
        """Finish active requests and close owned resources."""
        try:
            if self._runner is not None:
                await self._runner.cleanup()
                self._runner = None
        finally:
            if self._store is not None:
                self._store.close()
            await self.bot.session.close()
            if self._provider is not None:
                self._provider.shutdown()
            structlog.get_logger().info("application_stopped")


def create_app(settings: Settings | None = None, bot: Bot | None = None) -> AlerterApplication:
    """Build an isolated application from explicit or environment settings."""
    return AlerterApplication(settings or load_settings(), bot)


async def run() -> None:
    """Serve until the process receives a shutdown signal."""
    application = create_app()
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(name, stopped.set)

    await application.start()
    try:
        await stopped.wait()
    finally:
        await application.stop()


if __name__ == "__main__":
    asyncio.run(run())
