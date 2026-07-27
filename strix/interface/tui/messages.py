"""Message delivery bridge from TUI input to SDK-backed agents."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from strix.core.agents import COMPACTION_FAILED, COMPACTION_SUCCESS, COMPACTION_UNAVAILABLE


if TYPE_CHECKING:
    from collections.abc import Callable


logger = logging.getLogger(__name__)

_COMPACT_COMMANDS = frozenset({"/compact", "/compress"})
_COMPACT_SUCCESS_MESSAGE = "Context compaction complete."
_COMPACT_UNAVAILABLE_MESSAGE = "Context compaction is unavailable for this agent."
_COMPACT_FAILED_MESSAGE = "Context compaction failed. Please try again."
_COMPACT_RESULT_MESSAGES = {
    COMPACTION_SUCCESS: _COMPACT_SUCCESS_MESSAGE,
    COMPACTION_UNAVAILABLE: _COMPACT_UNAVAILABLE_MESSAGE,
    COMPACTION_FAILED: _COMPACT_FAILED_MESSAGE,
}


def send_user_message_to_agent(
    *,
    coordinator: Any,
    loop: asyncio.AbstractEventLoop | None,
    live_view: Any,
    target_agent_id: str,
    message: str,
    ui_thread_call: Callable[..., Any] | None = None,
) -> bool:
    if loop is None or loop.is_closed():
        return False

    live_view.record_user_message(target_agent_id, message)
    if message.strip().lower() in _COMPACT_COMMANDS:
        future = asyncio.run_coroutine_threadsafe(
            coordinator.compact_agent_session(target_agent_id),
            loop,
        )
        future.add_done_callback(
            lambda compact_future: _record_compaction_result(
                compact_future,
                live_view=live_view,
                target_agent_id=target_agent_id,
                ui_thread_call=ui_thread_call,
            ),
        )
        return True

    future = asyncio.run_coroutine_threadsafe(
        coordinator.send(
            target_agent_id,
            {"from": "user", "content": message, "type": "instruction"},
        ),
        loop,
    )
    future.add_done_callback(_log_delivery_failure)
    return True


def _log_delivery_failure(future: Any) -> None:
    try:
        delivered = bool(future.result())
    except Exception:
        logger.exception("TUI user message delivery failed")
        return
    if not delivered:
        logger.warning("TUI user message was not persisted to the SDK session")


def _record_compaction_result(
    future: Any,
    *,
    live_view: Any,
    target_agent_id: str,
    ui_thread_call: Callable[..., Any] | None = None,
) -> None:
    try:
        result = future.result()
    except Exception:
        logger.exception("TUI context compaction failed")
        result = COMPACTION_FAILED

    message = _COMPACT_RESULT_MESSAGES.get(result, _COMPACT_FAILED_MESSAGE)
    _record_system_message(
        live_view=live_view,
        target_agent_id=target_agent_id,
        message=message,
        ui_thread_call=ui_thread_call,
    )


def _record_system_message(
    *,
    live_view: Any,
    target_agent_id: str,
    message: str,
    ui_thread_call: Callable[..., Any] | None,
) -> None:
    record_system_message = getattr(live_view, "record_system_message", None)
    if not callable(record_system_message):
        return
    if ui_thread_call is not None:
        ui_thread_call(record_system_message, target_agent_id, message)
        return
    record_system_message(target_agent_id, message)
