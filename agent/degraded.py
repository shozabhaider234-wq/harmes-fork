"""Carry on after a non-essential step fails: log the cause, tell the user once."""
from __future__ import annotations

import logging
from typing import Any, Callable

logger = logging.getLogger(__name__)


def report_degraded(agent: Any, what: str, exc: BaseException) -> None:
    """Log ``exc`` with its traceback and warn the user once per cause while ``agent`` lives. Never raises."""
    logger.warning("%s: %s", what, exc, exc_info=exc)
    try:
        cause = f"{type(exc).__name__}: {exc}"
        warned = vars(agent).setdefault("_degraded_causes", set())
        if cause not in warned:
            warned.add(cause)
            agent._emit_warning(f"⚠ {what}: {exc}. Continuing.")
    except Exception:
        logger.debug("could not warn the user: %s", what, exc_info=True)


def run_best_effort(agent: Any, step: str, fn: Callable, *args: Any, **kwargs: Any) -> Any:
    """``fn(*args, **kwargs)``, or None after reporting its failure. For steps that must not stop the caller."""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        report_degraded(agent, f"Could not finish {step}", exc)
        return None
