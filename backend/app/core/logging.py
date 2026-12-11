import logging
import sys

import structlog


def configure_logging(level: str) -> None:
    """JSON logs to stdout. Request-scoped fields are bound through contextvars."""
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=level.upper())
    # The AMQP client logs every socket step at INFO.
    logging.getLogger("pika").setLevel(logging.WARNING)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level.upper())),
        cache_logger_on_first_use=True,
    )
