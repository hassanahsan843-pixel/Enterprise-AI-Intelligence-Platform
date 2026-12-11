import dramatiq
from dramatiq.brokers.rabbitmq import RabbitmqBroker
from dramatiq.middleware.asyncio import AsyncIO

from app.core.config import get_settings
from app.core.logging import configure_logging

settings = get_settings()
configure_logging(settings.log_level)

# Confirmed publishing: the outbox only marks an event once RabbitMQ has accepted it.
broker = RabbitmqBroker(url=settings.rabbitmq_url.get_secret_value(), confirm_delivery=True)
broker.add_middleware(AsyncIO())
dramatiq.set_broker(broker)
