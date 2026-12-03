import sys

import structlog

structlog.configure(
    processors=[
        structlog.processors.format_exc_info,
        structlog.processors.TimeStamper(
            fmt="%Y-%m-%dT%H:%M:%SZ", utc=True, key="time"
        ),
        structlog.processors.add_log_level,
        structlog.processors.EventRenamer("msg"),
        structlog.processors.LogfmtRenderer(key_order=["time", "level", "msg"]),
    ],
    logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
)

log = structlog.get_logger()
