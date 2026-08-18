"""Tests for mount-free transport fail-closed semantics."""

from typing import Any

import pytest

from strix.runtime.backends import register_backend
from strix.runtime.session_manager import create_or_reuse


async def _dummy_backend(*args: Any, **kwargs: Any) -> tuple[Any, Any]:
    return None, None


def test_mount_free_transport_refusal_raises_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # Register a backend that ONLY supports bind mounts and does NOT support mount-free
    register_backend(
        "stub_legacy",
        _dummy_backend,
        supports_bind_mounts=True,
        supports_mount_free=False,
    )
    
    monkeypatch.setenv("STRIX_RUNTIME_BACKEND", "stub_legacy")
    monkeypatch.setenv("STRIX_REQUIRE_MOUNT_FREE", "1")

    # Clear the settings cache so env vars are picked up
    import strix.config.loader
    strix.config.loader._cached = None

    with pytest.raises(RuntimeError, match="Sandbox backend 'stub_legacy' does not support mount-free transport"):
        import asyncio
        asyncio.run(create_or_reuse("scan_123", image="dummy_image", local_sources=[]))
