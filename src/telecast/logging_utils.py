import logging
import pathlib
from logging.handlers import RotatingFileHandler
from typing import Any


class ContextAdapter(logging.LoggerAdapter):
    def process(self, msg: str, kwargs: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        context = " ".join(f"{k}={v}" for k, v in self.extra.items() if v is not None)
        if context:
            msg = f"{msg} | {context}"
        return msg, kwargs


def get_logger(name: str, **extra: Any) -> logging.LoggerAdapter:
    logger = logging.getLogger(name)
    return ContextAdapter(logger, extra)


def setup_logging(log_dir: str, service: str, level: str = "INFO") -> None:
    path = pathlib.Path(log_dir)
    path.mkdir(parents=True, exist_ok=True)
    logfile = path / f"{service}.log"
    rotating = RotatingFileHandler(
        logfile,
        maxBytes=2 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    handlers = [
        logging.StreamHandler(),
        rotating,
    ]
    logging.basicConfig(
        level=level,
        format="%(levelname)s:%(name)s:%(message)s",
        handlers=handlers,
    )
