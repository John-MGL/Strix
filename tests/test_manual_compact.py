"""Tests for manual interactive context compaction."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from strix.core.agents import AgentCoordinator
from strix.interface.tui.messages import send_user_message_to_agent


COMPACT_COMMAND = "/compact"
COMPRESS_COMMAND = "/compress"
TARGET_AGENT_ID = "agent"
WAIT_TIMEOUT_SECONDS = 1.0
TEST_COMPACTION_SUCCESS = "success"
TEST_COMPACTION_UNAVAILABLE = "unavailable"
TEST_COMPACTION_FAILED = "failed"
COMPACTION_SUCCESS_MESSAGE = "Context compaction complete."
COMPACTION_FAILED_MESSAGE = "Context compaction failed. Please try again."


class CompactAwareSession:
    def __init__(self) -> None:
        self.compaction_args: list[dict[str, Any]] = []

    async def run_compaction(self, args: dict[str, Any] | None = None) -> None:
        self.compaction_args.append(dict(args or {}))


class FailingCompactSession:
    async def run_compaction(self, _args: dict[str, Any] | None = None) -> None:
        raise RuntimeError("compaction backend failed")


class RecordingCoordinator:
    def __init__(
        self,
        *,
        compact_done: threading.Event,
        compact_result: str = TEST_COMPACTION_SUCCESS,
    ) -> None:
        self.compact_done = compact_done
        self.compact_result = compact_result
        self.compacted_agents: list[str] = []
        self.sent_messages: list[tuple[str, dict[str, Any]]] = []

    async def compact_agent_session(self, target_agent_id: str) -> str:
        self.compacted_agents.append(target_agent_id)
        self.compact_done.set()
        return self.compact_result

    async def send(self, target_agent_id: str, message: dict[str, Any]) -> bool:
        self.sent_messages.append((target_agent_id, message))
        return True


class RecordingLiveView:
    def __init__(self) -> None:
        self.user_messages: list[tuple[str, str]] = []
        self.system_messages: list[tuple[str, str]] = []
        self.ui_thread_calls: list[tuple[Any, tuple[Any, ...]]] = []

    def record_user_message(self, target_agent_id: str, message: str) -> None:
        self.user_messages.append((target_agent_id, message))

    def record_system_message(self, target_agent_id: str, message: str) -> None:
        self.system_messages.append((target_agent_id, message))

    def call_from_thread(self, callback: Any, *args: Any) -> None:
        self.ui_thread_calls.append((callback, args))
        callback(*args)


@pytest.mark.asyncio
async def test_coordinator_forces_compaction_on_attached_session() -> None:
    coordinator = AgentCoordinator()
    session = CompactAwareSession()
    await coordinator.register(TARGET_AGENT_ID, "strix", parent_id=None)
    await coordinator.attach_runtime(TARGET_AGENT_ID, session=session)

    compacted = await coordinator.compact_agent_session(TARGET_AGENT_ID)

    assert compacted == TEST_COMPACTION_SUCCESS
    assert session.compaction_args == [{"force": True}]


@pytest.mark.asyncio
async def test_coordinator_reports_unavailable_when_session_is_not_attached() -> None:
    coordinator = AgentCoordinator()
    await coordinator.register(TARGET_AGENT_ID, "strix", parent_id=None)

    compacted = await coordinator.compact_agent_session(TARGET_AGENT_ID)

    assert compacted == TEST_COMPACTION_UNAVAILABLE


@pytest.mark.asyncio
async def test_coordinator_reports_failed_when_compaction_raises() -> None:
    coordinator = AgentCoordinator()
    await coordinator.register(TARGET_AGENT_ID, "strix", parent_id=None)
    await coordinator.attach_runtime(TARGET_AGENT_ID, session=FailingCompactSession())

    compacted = await coordinator.compact_agent_session(TARGET_AGENT_ID)

    assert compacted == TEST_COMPACTION_FAILED


@pytest.mark.parametrize("command", [COMPACT_COMMAND, COMPRESS_COMMAND])
def test_compact_command_runs_compaction_without_sending_agent_message(command: str) -> None:
    compact_done = threading.Event()
    coordinator = RecordingCoordinator(compact_done=compact_done)
    live_view = RecordingLiveView()

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever)
    thread.start()
    try:
        submitted = send_user_message_to_agent(
            coordinator=coordinator,
            loop=loop,
            live_view=live_view,
            target_agent_id=TARGET_AGENT_ID,
            message=command,
            ui_thread_call=live_view.call_from_thread,
        )

        assert submitted is True
        assert compact_done.wait(WAIT_TIMEOUT_SECONDS)
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=WAIT_TIMEOUT_SECONDS)
        loop.close()

    assert coordinator.compacted_agents == [TARGET_AGENT_ID]
    assert coordinator.sent_messages == []
    assert live_view.user_messages == [(TARGET_AGENT_ID, command)]
    assert live_view.system_messages == [(TARGET_AGENT_ID, COMPACTION_SUCCESS_MESSAGE)]
    assert live_view.ui_thread_calls == [
        (live_view.record_system_message, (TARGET_AGENT_ID, COMPACTION_SUCCESS_MESSAGE))
    ]


def test_compact_command_reports_failed_compaction() -> None:
    compact_done = threading.Event()
    coordinator = RecordingCoordinator(
        compact_done=compact_done,
        compact_result=TEST_COMPACTION_FAILED,
    )
    live_view = RecordingLiveView()

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever)
    thread.start()
    try:
        submitted = send_user_message_to_agent(
            coordinator=coordinator,
            loop=loop,
            live_view=live_view,
            target_agent_id=TARGET_AGENT_ID,
            message=COMPACT_COMMAND,
            ui_thread_call=live_view.call_from_thread,
        )

        assert submitted is True
        assert compact_done.wait(WAIT_TIMEOUT_SECONDS)
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=WAIT_TIMEOUT_SECONDS)
        loop.close()

    assert live_view.system_messages == [(TARGET_AGENT_ID, COMPACTION_FAILED_MESSAGE)]
