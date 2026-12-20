"""Windows SMTC media backend via Global System Media Transport Controls."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from typing import Any, Protocol, TypeVar

from nativmix.utils.media_control import (
    ACTION_NEXT,
    ACTION_PLAY_PAUSE,
    ACTION_PREVIOUS,
    ACTION_STOP,
    MEDIA_ACTIONS,
    Player,
)

logger = logging.getLogger(__name__)

# Bound WinRT waits so a hung SMTC session cannot freeze the mixer GUI.
SMTC_WAIT_TIMEOUT_S = 0.5

T = TypeVar("T")

_STATUS_PLAYING = "Playing"
_STATUS_PAUSED = "Paused"
_STATUS_STOPPED = "Stopped"

# WinRT GlobalSystemMediaTransportControlsSessionPlaybackStatus
_PLAYING_TOKENS = frozenset({"PLAYING", "Playing", "4"})
_PAUSED_TOKENS = frozenset({"PAUSED", "Paused", "5"})


class SmtcManager(Protocol):
    def list_sessions(self) -> list[tuple[str, object]]: ...

    def get_playback_status(self, session_id: str) -> object | None: ...

    def play(self, session_id: str) -> bool: ...

    def pause(self, session_id: str) -> bool: ...

    def skip_next(self, session_id: str) -> bool: ...

    def skip_previous(self, session_id: str) -> bool: ...

    def stop(self, session_id: str) -> bool: ...


def map_playback_status(raw: object) -> str:
    """Map an SMTC playback status value to Playing, Paused, or Stopped."""
    if raw is None:
        return _STATUS_STOPPED
    tokens = {str(raw)}
    name = getattr(raw, "name", None)
    if name is not None:
        tokens.add(str(name))
        tokens.add(str(name).upper())
    value = _status_int(raw)
    if value is not None:
        tokens.add(str(value))
    if value == 4 or tokens & _PLAYING_TOKENS:
        return _STATUS_PLAYING
    if value == 5 or tokens & _PAUSED_TOKENS:
        return _STATUS_PAUSED
    return _STATUS_STOPPED


def _status_int(raw: object) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    value = getattr(raw, "value", None)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


async def _as_coro(awaitable: Awaitable[T]) -> T:
    return await awaitable


def _run_async(awaitable: Awaitable[T], timeout: float = SMTC_WAIT_TIMEOUT_S) -> T:
    """Run a WinRT awaitable from the synchronous media-backend API."""

    async def _bounded() -> T:
        return await asyncio.wait_for(_as_coro(awaitable), timeout=timeout)

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        try:
            return asyncio.run(_bounded())
        except TimeoutError:
            logger.debug("SMTC wait timed out after %.2fs", timeout)
            raise

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(asyncio.run, _bounded())
        try:
            return future.result(timeout=timeout)
        except (TimeoutError, concurrent.futures.TimeoutError) as exc:
            logger.debug("SMTC wait timed out after %.2fs", timeout)
            raise TimeoutError(f"SMTC wait timed out after {timeout:.2f}s") from exc


class WinsdkSmtcManager:
    """SMTC adapter that talks to Windows media sessions through winsdk."""

    def __init__(self) -> None:
        self._manager: Any | None = None

    def _session_manager(self) -> Any:
        if self._manager is not None:
            return self._manager
        from winsdk.windows.media.control import (  # type: ignore[import-not-found]
            GlobalSystemMediaTransportControlsSessionManager as SessionManager,
        )

        self._manager = _run_async(SessionManager.request_async())
        return self._manager

    def _session(self, session_id: str) -> Any | None:
        for session in self._session_manager().get_sessions():
            if str(getattr(session, "source_app_user_model_id", "") or "") == session_id:
                return session
        return None

    def list_sessions(self) -> list[tuple[str, object]]:
        sessions: list[tuple[str, object]] = []
        for session in self._session_manager().get_sessions():
            session_id = str(getattr(session, "source_app_user_model_id", "") or "")
            if not session_id:
                continue
            info = session.get_playback_info()
            status = getattr(info, "playback_status", None) if info is not None else None
            sessions.append((session_id, status))
        return sessions

    def get_playback_status(self, session_id: str) -> object | None:
        session = self._session(session_id)
        if session is None:
            return None
        info = session.get_playback_info()
        if info is None:
            return None
        return getattr(info, "playback_status", None)

    def play(self, session_id: str) -> bool:
        return self._call(session_id, "try_play_async")

    def pause(self, session_id: str) -> bool:
        return self._call(session_id, "try_pause_async")

    def skip_next(self, session_id: str) -> bool:
        return self._call(session_id, "try_skip_next_async")

    def skip_previous(self, session_id: str) -> bool:
        return self._call(session_id, "try_skip_previous_async")

    def stop(self, session_id: str) -> bool:
        return self._call(session_id, "try_stop_async")

    def _call(self, session_id: str, method_name: str) -> bool:
        session = self._session(session_id)
        if session is None:
            logger.debug("SMTC session missing: %s", session_id)
            return False
        method = getattr(session, method_name)
        return bool(_run_async(method()))


class SmtcBackend:
    """Control Windows media sessions through SMTC."""

    def __init__(self, manager: SmtcManager | None = None) -> None:
        self._manager: SmtcManager | None = manager
        self._load_failed = False

    def _get_manager(self) -> SmtcManager | None:
        if self._manager is not None:
            return self._manager
        if self._load_failed:
            return None
        try:
            self._manager = WinsdkSmtcManager()
        except Exception as exc:
            logger.debug("SMTC manager unavailable: %s", exc)
            self._load_failed = True
            return None
        return self._manager

    def list_players(self) -> list[Player]:
        try:
            manager = self._get_manager()
            if manager is None:
                logger.debug("SMTC: session manager unavailable")
                return []
            players: list[Player] = []
            for session_id, raw_status in manager.list_sessions():
                if not session_id:
                    continue
                players.append(Player(str(session_id), map_playback_status(raw_status)))
            return players
        except Exception as exc:
            logger.debug("SMTC: list_players failed: %s", exc)
            return []

    def send(self, service: str, action: str) -> bool:
        if action not in MEDIA_ACTIONS:
            logger.debug("SMTC: unknown action %s", action)
            return False
        try:
            manager = self._get_manager()
            if manager is None:
                logger.debug("SMTC: session manager unavailable")
                return False
            if action == ACTION_PLAY_PAUSE:
                raw_status = manager.get_playback_status(service)
                if raw_status is None:
                    logger.debug("SMTC: no playback status for %s", service)
                    return False
                if map_playback_status(raw_status) == _STATUS_PLAYING:
                    return bool(manager.pause(service))
                return bool(manager.play(service))
            if action == ACTION_NEXT:
                return bool(manager.skip_next(service))
            if action == ACTION_PREVIOUS:
                return bool(manager.skip_previous(service))
            if action == ACTION_STOP:
                return bool(manager.stop(service))
            return False
        except Exception as exc:
            logger.debug("SMTC: send %s to %s failed: %s", action, service, exc)
            return False
