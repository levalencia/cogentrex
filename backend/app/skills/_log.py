"""A logger that is resolved at call time, so processors configured later are honoured.

The app configures structlog with ``cache_logger_on_first_use=True``. A module-level logger that has
already emitted once keeps the processors it saw then, so a test (or a later reconfiguration) that
swaps them never sees its events. Resolving the logger on every call costs a dict lookup and removes
that trap.
"""

from __future__ import annotations

from typing import Any

import structlog


class _LateBoundLogger:
    def __getattr__(self, name: str) -> Any:
        return getattr(structlog.get_logger(), name)


logger = _LateBoundLogger()
