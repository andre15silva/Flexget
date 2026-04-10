"""Unit tests for the Matrix notifier that run without matrix-nio installed.

These tests use sys.modules injection to control dependency availability,
avoiding the @pytest.mark.online and cassette requirements of the integration
tests in test_matrix.py.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_nio_stub():
    """Minimal matrix-nio stub sufficient for unit testing."""
    nio = MagicMock(name="nio")
    nio.AsyncClient = MagicMock
    nio.LoginResponse = type("LoginResponse", (), {})
    nio.WhoamiError = type("WhoamiError", (), {})
    nio.JoinError = type("JoinError", (), {})
    nio.RoomSendError = type("RoomSendError", (), {})
    nio.UploadError = type("UploadError", (), {})
    return nio


def _load_notifier(nio_stub=None):
    """Import MatrixNotifier with the given nio stub (or None for missing)."""
    modules_patch = {"nio": nio_stub} if nio_stub else {"nio": None}
    # Remove cached module if present
    for key in list(sys.modules):
        if "matrix" in key and "flexget" in key:
            del sys.modules[key]

    with patch.dict(sys.modules, modules_patch):
        import importlib
        import flexget.components.notify.notifiers.matrix as mod
        importlib.reload(mod)
        return mod


# ---------------------------------------------------------------------------
# Tests: missing nio dependency
# ---------------------------------------------------------------------------

class TestMissingNioDependency:
    def test_nio_missing_raises_plugin_error_on_notify(self) -> None:
        """PluginError with install hint when nio is absent."""
        mod = _load_notifier(nio_stub=None)
        notifier = mod.MatrixNotifier()

        with pytest.raises(mod.PluginError, match="pip install flexget\\[matrix\\]"):
            notifier.notify(
                title="Test",
                message="Hello",
                config={"server": "https://matrix.org", "token": "tok", "room_id": "!r:matrix.org"},
            )

    def test_nio_missing_flag_is_false(self) -> None:
        mod = _load_notifier(nio_stub=None)
        assert mod._NIO_AVAILABLE is False

    def test_nio_present_flag_is_true(self) -> None:
        mod = _load_notifier(nio_stub=_make_nio_stub())
        assert mod._NIO_AVAILABLE is True


# ---------------------------------------------------------------------------
# Tests: token whoami validation
# ---------------------------------------------------------------------------

class TestTokenValidation:
    def test_valid_token_no_error(self) -> None:
        """A token that passes whoami proceeds without raising."""
        nio_stub = _make_nio_stub()

        # whoami returns something that is NOT a WhoamiError
        client_instance = MagicMock()
        client_instance.whoami = AsyncMock(return_value=MagicMock())
        client_instance.close = AsyncMock()
        nio_stub.AsyncClient = MagicMock(return_value=client_instance)
        # Stub get_room_id and send_message so main() completes
        client_instance.join = AsyncMock(return_value=MagicMock())
        send_resp = MagicMock()
        send_resp.event_id = "$evt1"
        client_instance.room_send = AsyncMock(return_value=send_resp)

        mod = _load_notifier(nio_stub=nio_stub)
        notifier = mod.MatrixNotifier()

        import asyncio
        config = {
            "server": "https://matrix.org",
            "token": "valid-token",
            "room_id": "!room:matrix.org",
        }
        # Should not raise
        asyncio.get_event_loop().run_until_complete(notifier.login(config, client_instance))
        client_instance.whoami.assert_awaited_once()

    def test_expired_token_raises_potential_cache_error(self) -> None:
        """WhoamiError response triggers PotentialCacheError for retry."""
        nio_stub = _make_nio_stub()

        client_instance = MagicMock()
        # Return a WhoamiError
        client_instance.whoami = AsyncMock(return_value=nio_stub.WhoamiError())
        client_instance.close = AsyncMock()
        nio_stub.AsyncClient = MagicMock(return_value=client_instance)

        mod = _load_notifier(nio_stub=nio_stub)
        notifier = mod.MatrixNotifier()

        import asyncio
        config = {
            "server": "https://matrix.org",
            "token": "expired-token",
            "room_id": "!room:matrix.org",
        }

        with pytest.raises(mod.PotentialCacheError, match="Access token rejected"):
            asyncio.get_event_loop().run_until_complete(
                notifier.login(config, client_instance)
            )


# ---------------------------------------------------------------------------
# Tests: device identity / login
# ---------------------------------------------------------------------------

class TestDeviceIdentity:
    def test_password_login_persists_access_token(self) -> None:
        """Successful password login saves the access_token in SimplePersistence."""
        nio_stub = _make_nio_stub()

        login_resp = MagicMock(spec=["access_token"])
        login_resp.__class__ = nio_stub.LoginResponse
        login_resp.access_token = "new-tok"

        client_instance = MagicMock()
        client_instance.login = AsyncMock(return_value=login_resp)
        client_instance.close = AsyncMock()

        mod = _load_notifier(nio_stub=nio_stub)
        notifier = mod.MatrixNotifier()

        import asyncio
        config = {
            "server": "https://matrix.org",
            "user": "@me:matrix.org",
            "password": "secret",
            "room_id": "!r:matrix.org",
        }

        asyncio.get_event_loop().run_until_complete(notifier.login(config, client_instance))
        assert mod.persist.get("@me:matrix.org") == "new-tok"
