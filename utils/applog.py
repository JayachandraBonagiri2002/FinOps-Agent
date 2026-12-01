"""
Structured logging for the FinOps Agent.
JSON lines to logs/finops.log (rotating) + human-readable console.
Use: from utils.applog import get_logger; log = get_logger(__name__)
    log.info("tool_executed", extra={"evt": {"tool": name, "ms": 123}})
"""
import json
import logging
import os
from logging.handlers import RotatingFileHandler

LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")
os.makedirs(LOG_DIR, exist_ok=True)

_configured = False


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        evt = getattr(record, "evt", None)
        if isinstance(evt, dict):
            entry.update(evt)
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)[:2000]
        return json.dumps(entry, default=str)


def _configure():
    global _configured
    if _configured:
        return
    root = logging.getLogger("finops")
    root.setLevel(logging.INFO)

    file_handler = RotatingFileHandler(
        os.path.join(LOG_DIR, "finops.log"), maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8",
    )
    file_handler.setFormatter(JsonFormatter())
    root.addHandler(file_handler)

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S"))
    root.addHandler(console)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    _configure()
    return logging.getLogger(f"finops.{name}")
