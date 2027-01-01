"""Structured application logging configuration."""

import json
import logging
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler

from dada_api.core.config import Settings
from dada_api.core.trace import trace_id_context


class JsonFormatter(logging.Formatter):
    """Render a compact JSON log record without serializing secrets."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": trace_id_context.get(None),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, separators=(",", ":"))


def configure_logging(settings: Settings) -> None:
    """Write application logs to stderr and optionally to a file."""
    handlers: dict[str, logging.Handler] = {"dada_api.stderr": logging.StreamHandler()}
    if settings.log_file is not None:
        settings.log_file.parent.mkdir(parents=True, exist_ok=True)
        if settings.log_backup_count:
            file_handler = RotatingFileHandler(
                settings.log_file,
                maxBytes=settings.log_max_bytes,
                backupCount=settings.log_backup_count,
                encoding="utf-8",
            )
        else:
            file_handler = logging.FileHandler(settings.log_file, encoding="utf-8")
        handlers["dada_api.file"] = file_handler

    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        if handler.name in {"dada_api.stderr", "dada_api.file"}:
            root_logger.removeHandler(handler)
            handler.close()

    formatter = JsonFormatter()
    for name, handler in handlers.items():
        handler.set_name(name)
        handler.setFormatter(formatter)
        handler.setLevel(settings.log_level)
        root_logger.addHandler(handler)
    root_logger.setLevel(settings.log_level)
