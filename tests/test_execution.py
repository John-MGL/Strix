"""Tests for the scan-wide budget-stop signal on the agent coordinator."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from agents import RunConfig

from strix.core import execution
from strix.core.agents import AgentCoordinator


if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable


class FakeStream:
    def __init__(
        self,
        final_output: Any,
        on_stream: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.final_output = final_output
        self.on_stream = on_stream
        self.run_loop_exception: Exception | None = None
        self.cancel_modes: list[str] = []

    async def stream_events(self) -> AsyncIterator[Any]:
        if self.on_stream is not None:
            await self.on_stream()
        for event in ():
            yield event

    def cancel(self, mode: str) -> None:
        self.cancel_modes.append(mode)


class FakeSession:
    def __init__(self) -> None:
        self.items: list[Any] = []

    async def add_items(self, items: list[Any]) -> None:
        self.items.extend(items)


def _install_streams(monkeypatch: pytest.MonkeyPatch, streams: list[FakeStream]) -> list[Any]:
    inputs: list[Any] = []

    def fake_run_streamed(*_args: Any, **kwargs: Any) -> FakeStream:
        inputs.append(kwargs["input"])
        return streams.pop(0)

    monkeypatch.setattr(execution.Runner, "run_streamed", fake_run_streamed)
    return inputs


async def _registered_coordinator() -> AgentCoordinator:
    coordinator = AgentCoordinator()
    await coordinator.register("root", "strix", parent_id=None)
    return coordinator


@pytest.mark.asyncio
async def test_budget_stop_sets_flag() -> None:
    coordinator = AgentCoordinator()
    await coordinator.register("root", "strix", parent_id=None)

    assert coordinator.budget_stopped is False
    await coordinator.trigger_budget_stop()
    assert coordinator.budget_stopped is True


@pytest.mark.asyncio
async def test_budget_stop_unblocks_parked_agent() -> None:
    # A parent parked in wait_for_message (awaiting a child) must be released so
    # it can exit, no matter where in the tree the budget limit was hit.
    coordinator = AgentCoordinator()
    await coordinator.register("parent", "strix", parent_id=None)

    waiter = asyncio.create_task(coordinator.wait_for_message("parent"))
    await asyncio.sleep(0)  # let the waiter park
    assert not waiter.done()

    await coordinator.trigger_budget_stop()
    await asyncio.wait_for(waiter, timeout=1.0)


@pytest.mark.asyncio
async def test_wait_for_message_returns_immediately_after_budget_stop() -> None:
    coordinator = AgentCoordinator()
    await coordinator.register("agent", "recon", parent_id="parent")
    await coordinator.trigger_budget_stop()

    # No pending messages, but the stop flag short-circuits the wait.
    await asyncio.wait_for(coordinator.wait_for_message("agent"), timeout=1.0)


@pytest.mark.asyncio
async def test_interactive_tool_call_json_forces_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    session = FakeSession()
    streams = [
        FakeStream('{"action": "exec_command", "params": {"cmd": "ls"}}'),
        FakeStream("plain response after retry"),
    ]
    inputs = _install_streams(monkeypatch, streams)
    coordinator = await _registered_coordinator()

    await execution._run_interactive_until_tool_continuation_settled(
        object(),
        coordinator,
        "root",
        input_data="start",
        run_config=RunConfig(),
        context={"parent_id": None},
        max_turns=3,
        session=session,  # type: ignore[arg-type]
        event_sink=None,
        hooks=None,
    )

    assert inputs == ["start", []]
    assert len(session.items) == 1
    assert "call exactly one tool" in session.items[0]["content"]
    assert await execution._agent_status(coordinator, "root") == "waiting"


@pytest.mark.asyncio
async def test_interactive_tool_call_retry_can_complete(monkeypatch: pytest.MonkeyPatch) -> None:
    session = FakeSession()
    coordinator = await _registered_coordinator()

    async def complete_scan() -> None:
        await coordinator.set_status("root", "completed")

    streams = [
        FakeStream('{"action": "exec_command", "params": {"cmd": "ls"}}'),
        FakeStream('{"success": true, "scan_completed": true}', on_stream=complete_scan),
    ]
    inputs = _install_streams(monkeypatch, streams)

    await execution._run_interactive_until_tool_continuation_settled(
        object(),
        coordinator,
        "root",
        input_data="start",
        run_config=RunConfig(),
        context={"parent_id": None},
        max_turns=3,
        session=session,  # type: ignore[arg-type]
        event_sink=None,
        hooks=None,
    )

    assert inputs == ["start", []]
    assert await execution._agent_status(coordinator, "root") == "completed"


@pytest.mark.asyncio
async def test_interactive_tool_call_json_retry_limit_parks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    streams = [
        FakeStream('{"action": "exec_command", "params": {"cmd": "ls"}}'),
        FakeStream('{"action": "exec_command", "params": {"cmd": "pwd"}}'),
    ]
    inputs = _install_streams(monkeypatch, streams)
    coordinator = await _registered_coordinator()

    await execution._run_interactive_until_tool_continuation_settled(
        object(),
        coordinator,
        "root",
        input_data="start",
        run_config=RunConfig(),
        context={"parent_id": None},
        max_turns=2,
        session=session,  # type: ignore[arg-type]
        event_sink=None,
        hooks=None,
    )

    assert inputs == ["start", []]
    assert len(session.items) == 1
    assert await execution._agent_status(coordinator, "root") == "waiting"


@pytest.mark.asyncio
async def test_interactive_plain_text_still_parks(monkeypatch: pytest.MonkeyPatch) -> None:
    session = FakeSession()
    inputs = _install_streams(monkeypatch, [FakeStream("This is a normal answer.")])
    coordinator = await _registered_coordinator()

    await execution._run_interactive_until_tool_continuation_settled(
        object(),
        coordinator,
        "root",
        input_data="start",
        run_config=RunConfig(),
        context={"parent_id": None},
        max_turns=3,
        session=session,  # type: ignore[arg-type]
        event_sink=None,
        hooks=None,
    )

    assert inputs == ["start"]
    assert session.items == []
    assert await execution._agent_status(coordinator, "root") == "waiting"


@pytest.mark.asyncio
async def test_noninteractive_plain_text_recovery_is_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    coordinator = await _registered_coordinator()

    async def complete_scan() -> None:
        await coordinator.set_status("root", "completed")

    streams = [
        FakeStream("plain response"),
        FakeStream('{"success": true, "scan_completed": true}', on_stream=complete_scan),
    ]
    inputs = _install_streams(monkeypatch, streams)

    await execution._run_noninteractive_until_lifecycle(
        object(),
        coordinator,
        "root",
        initial_input="start",
        run_config=RunConfig(),
        context={"parent_id": None},
        max_turns=3,
        session=session,  # type: ignore[arg-type]
        event_sink=None,
        hooks=None,
    )

    assert inputs == ["start", []]
    assert len(session.items) == 1
    assert "non-interactive mode" in session.items[0]["content"]
    assert await execution._agent_status(coordinator, "root") == "completed"
