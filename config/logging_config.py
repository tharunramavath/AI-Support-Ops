"""
Logging setup using structlog.
Call configure_logging() once at application startup.
"""
from __future__ import annotations

import logging
import sys

import structlog

from config.settings import get_settings


def configure_logging() -> None:
    settings = get_settings()
    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    # Processors shared by our structlog loggers and foreign stdlib loggers
    # (uvicorn, httpx, ...). Uses the stdlib integration so that
    # add_logger_name / add_log_level can resolve the real stdlib logger.
    timestamper = structlog.processors.TimeStamper(fmt="iso")
    shared_processors = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        timestamper,
        structlog.processors.StackInfoRenderer(),
    ]

    if settings.log_format == "json":
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.dev.set_exc_info,
            structlog.processors.format_exc_info,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared_processors,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                renderer,
            ],
        )
    )

    # Route our structlog output AND third-party stdlib logs through one handler.
    logging.basicConfig(
        handlers=[handler],
        level=level,
    )
    for lib in ("uvicorn", "httpx", "httpcore", "sqlalchemy.engine"):
        logging.getLogger(lib).setLevel(logging.WARNING)
