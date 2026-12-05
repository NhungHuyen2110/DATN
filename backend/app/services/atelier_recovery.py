"""Business lifespan recovery: bounded DB work only; never provider I/O."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import logging
import os

from app.core.database import SessionLocal
from app.services.atelier_usage import recover

logger = logging.getLogger('uvicorn.error')


def enabled():
    return (os.getenv('LUMIERE_ATELIER_PERSISTENCE_ENABLED') == 'true' and
            os.getenv('LUMIERE_ATELIER_RECOVERY_ENABLED') == 'true')


@dataclass(frozen=True)
class Settings:
    interval_seconds: int
    batch_limit: int
    time_budget_seconds: int

    @classmethod
    def load(cls):
        values = []
        for name, default, low, high in (
            ('INTERVAL_SECONDS', '30', 1, 3600),
            ('BATCH_LIMIT', '25', 1, 100),
            ('TIME_BUDGET_SECONDS', '5', 1, 30),
        ):
            raw = os.getenv('LUMIERE_ATELIER_RECOVERY_' + name, default)
            if not raw.isascii() or not raw.isdecimal() or not low <= int(raw) <= high:
                raise ValueError('Invalid Atelier recovery ' + name)
            values.append(int(raw))
        return cls(*values)


async def worker(app, factory, settings, stop):
    # Await each thread before starting another. Shutdown signals stop and drains
    # the bounded DB batch; cancelling to_thread would leave its thread running.
    try:
        while not stop.is_set():
            if enabled():
                try:
                    count = await asyncio.to_thread(recover, factory, settings.batch_limit,
                        time_budget_seconds=settings.time_budget_seconds,
                        allowed=lambda: enabled() and not stop.is_set())
                except Exception as exc:
                    app.state.atelier_recovery = {'status': 'error', 'error_type': type(exc).__name__}
                    logger.error('ATELIER_RECOVERY_FAILED: type=%s', type(exc).__name__)
                else:
                    app.state.atelier_recovery = {'status': 'ok', 'recovered': count}
            else:
                app.state.atelier_recovery = {'status': 'disabled'}
            try:
                await asyncio.wait_for(stop.wait(), timeout=settings.interval_seconds)
            except asyncio.TimeoutError:
                pass
    finally:
        logger.info('ATELIER_RECOVERY_STOPPED')


@asynccontextmanager
async def lifespan(app, *, factory=None):
    app.state.atelier_recovery = {'status': 'disabled'}
    if not enabled():
        yield
        return
    settings = Settings.load()  # Invalid enabled configuration fails startup.
    stop = asyncio.Event()
    app.state.atelier_recovery = {'status': 'starting'}
    task = asyncio.create_task(worker(app, factory or SessionLocal, settings, stop), name='atelier-recovery')
    try:
        yield  # No DB/provider/network await delays Business startup.
    finally:
        stop.set()
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await task  # Drain DB work before Business disposes its engine.
            raise
