from pathlib import Path

import pytest

from nativmix.utils.media_control import (
    Player,
    collect_occupied_media_bindings,
    create_media_backend,
    dispatch_media_cc,
    media_action_for_cc,
    media_binding_conflict,
    media_cc_blocks_other_handlers,
    select_player,
)
from nativmix.utils.media_mpris import MprisBackend
from nativmix.utils.media_smtc import SmtcBackend


class FakeMprisBus:
    """In-memory MPRIS bus for unit tests; no real media player required."""

    def __init__(
        self,
        players: dict[str, str] | None = None,
        extra_names: list[str] | None = None,
        *,
        connected: bool = True,
        fail: bool = False,
    ) -> None:
        self.players = dict(players or {})
        self.extra_names = list(extra_names or [])
        self.connected = connected
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    def is_connected(self) -> bool:
        return self.connected

    def list_names(self) -> list[str]:
        if self.fail:
            raise OSError("session bus unavailable")
        return [*self.extra_names, *self.players]

    def get_playback_status(self, service: str) -> str | None:
        if self.fail:
            raise OSError("session bus unavailable")
        return self.players.get(service)

    def call_player_method(self, service: str, method: str) -> bool:
        if self.fail:
            raise OSError("session bus unavailable")
        if service not in self.players:
            return False
        self.calls.append((service, method))
        return True


class FakeSmtcStatus:
    """SMTC playback-status stand-in with the WinRT enum name and value."""

    def __init__(self, name: str, value: int) -> None:
        self.name = name
        self.value = value

    def __int__(self) -> int:
        return self.value


SMTC_PLAYING = FakeSmtcStatus("PLAYING", 4)
SMTC_PAUSED = FakeSmtcStatus("PAUSED", 5)
SMTC_STOPPED = FakeSmtcStatus("STOPPED", 3)
SMTC_CLOSED = FakeSmtcStatus("CLOSED", 0)


class FakeSmtcManager:
    """In-memory SMTC session manager for unit tests; no Windows media session required."""

    def __init__(
        self,
        sessions: dict[str, object] | None = None,
        *,
        fail: bool = False,
    ) -> None:
        self.sessions = dict(sessions or {})
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    def list_sessions(self) -> list[tuple[str, object]]:
        if self.fail:
            raise OSError("SMTC unavailable")
        return list(self.sessions.items())

    def get_playback_status(self, session_id: str) -> object | None:
        if self.fail:
            raise OSError("SMTC unavailable")
        return self.sessions.get(session_id)

    def play(self, session_id: str) -> bool:
        return self._call(session_id, "play")

    def pause(self, session_id: str) -> bool:
        return self._call(session_id, "pause")

    def skip_next(self, session_id: str) -> bool:
        return self._call(session_id, "next")

    def skip_previous(self, session_id: str) -> bool:
        return self._call(session_id, "previous")

    def stop(self, session_id: str) -> bool:
        return self._call(session_id, "stop")

    def _call(self, session_id: str, method: str) -> bool:
        if self.fail:
            raise OSError("SMTC unavailable")
        if session_id not in self.sessions:
            return False
        self.calls.append((session_id, method))
        return True


def test_media_binding_roundtrip(tmp_path) -> None:
    from nativmix.utils.config_manager import ConfigManager

    cfg = ConfigManager(
        config_path=tmp_path / "config.json",
        profiles_dir=tmp_path / "profiles",
    )
    assert cfg.get_media_midi_binding("play_pause") is None
    cfg.set_media_midi_binding("play_pause", 0, 42)
    assert cfg.get_media_midi_binding("play_pause") == (0, "cc", 42)
    cfg.set_media_midi_binding("play_pause", None, None)
    assert cfg.get_media_midi_binding("play_pause") is None


def test_select_prefers_playing_then_previous_then_paused() -> None:
    players = [
        Player("org.mpris.MediaPlayer2.vlc", "Paused"),
        Player("org.mpris.MediaPlayer2.spotify", "Playing"),
    ]
    assert select_player(players, previous=None).service.endswith("spotify")
    paused_only = [Player("org.mpris.MediaPlayer2.vlc", "Paused")]
    assert select_player(paused_only, previous="org.mpris.MediaPlayer2.vlc").service.endswith("vlc")
    assert select_player([], previous=None) is None


def test_media_dispatch_press_only_and_conflict() -> None:
    bindings = {"play_pause": (1, 20)}
    assert media_action_for_cc(1, 20, 127, bindings) == "play_pause"
    assert media_action_for_cc(1, 20, 0, bindings) is None
    assert media_binding_conflict("next", 1, 20, bindings, occupied=set()) == "play_pause"
    assert media_binding_conflict("next", 0, 7, {}, occupied={(0, 7)}) == "occupied"


def test_media_conflict_profile_cc_any_channel_and_exact_pairs() -> None:
    assert media_binding_conflict("next", 1, 20, {}, occupied={20}) == "occupied"
    assert media_binding_conflict("next", 9, 20, {}, occupied={20}) == "occupied"
    assert media_binding_conflict("next", 1, 20, {}, occupied={(0, 20)}) is None
    assert media_binding_conflict("play_pause", 1, 20, {"play_pause": (1, 20)}, occupied=set()) is None
    assert media_action_for_cc(0, 20, 127, {"play_pause": (1, 20)}) is None
    assert media_action_for_cc(1, 20, 64, {"play_pause": (1, 20)}) is None
    assert media_binding_conflict("next", 2, 8, {}, occupied=set()) is None


def test_mpris_list_players_uses_fake_bus() -> None:
    bus = FakeMprisBus(
        {
            "org.mpris.MediaPlayer2.vlc": "Playing",
            "org.mpris.MediaPlayer2.spotify": "Paused",
        },
        extra_names=["org.freedesktop.Notifications", "org.mpris.MediaPlayer2"],
    )
    players = MprisBackend(bus=bus).list_players()
    assert sorted(players, key=lambda player: player.service) == [
        Player("org.mpris.MediaPlayer2.spotify", "Paused"),
        Player("org.mpris.MediaPlayer2.vlc", "Playing"),
    ]


def test_mpris_send_maps_actions_to_player_methods() -> None:
    service = "org.mpris.MediaPlayer2.vlc"
    bus = FakeMprisBus({service: "Playing"})
    backend = MprisBackend(bus=bus)
    assert backend.send(service, "play_pause") is True
    assert backend.send(service, "next") is True
    assert backend.send(service, "previous") is True
    assert backend.send(service, "stop") is True
    assert bus.calls == [
        (service, "PlayPause"),
        (service, "Next"),
        (service, "Previous"),
        (service, "Stop"),
    ]
    assert backend.send(service, "rewind") is False


def test_mpris_dbus_failure_returns_empty_or_false() -> None:
    backend = MprisBackend(bus=FakeMprisBus(fail=True))
    assert backend.list_players() == []
    assert backend.send("org.mpris.MediaPlayer2.vlc", "play_pause") is False

    disconnected = MprisBackend(bus=FakeMprisBus({"org.mpris.MediaPlayer2.vlc": "Playing"}, connected=False))
    assert disconnected.list_players() == []
    assert disconnected.send("org.mpris.MediaPlayer2.vlc", "next") is False


def test_create_media_backend_linux_returns_mpris(monkeypatch) -> None:
    import nativmix.utils.media_control as media_control

    monkeypatch.setattr(media_control.sys, "platform", "linux")
    backend = create_media_backend()
    assert isinstance(backend, MprisBackend)


def test_create_media_backend_windows_noop_without_smtc(monkeypatch) -> None:
    import nativmix.utils.media_control as media_control

    monkeypatch.setattr(media_control.sys, "platform", "win32")
    monkeypatch.setattr(media_control, "_load_smtc_backend", lambda: None)
    backend = create_media_backend()
    assert backend.list_players() == []
    assert backend.send("session", "play_pause") is False


def test_create_media_backend_unknown_platform_is_noop(monkeypatch) -> None:
    import nativmix.utils.media_control as media_control

    monkeypatch.setattr(media_control.sys, "platform", "darwin")
    backend = create_media_backend()
    assert backend.list_players() == []
    assert backend.send("session", "stop") is False


def test_windows_backend_is_noop_when_smtc_missing(monkeypatch) -> None:
    import nativmix.utils.media_control as media_control

    monkeypatch.setattr(media_control.sys, "platform", "win32")
    monkeypatch.setattr(media_control, "_load_smtc_backend", lambda: None)
    backend = media_control.create_media_backend()
    assert backend.list_players() == []
    assert backend.send("session", "play_pause") is False


def test_smtc_list_players_uses_fake_manager() -> None:
    manager = FakeSmtcManager(
        {
            "Spotify.exe": SMTC_PLAYING,
            "vlc": SMTC_PAUSED,
        }
    )
    players = SmtcBackend(manager=manager).list_players()
    assert sorted(players, key=lambda player: player.service) == [
        Player("Spotify.exe", "Playing"),
        Player("vlc", "Paused"),
    ]


def test_smtc_status_maps_playing_paused_stopped() -> None:
    manager = FakeSmtcManager(
        {
            "playing": SMTC_PLAYING,
            "paused": SMTC_PAUSED,
            "stopped": SMTC_STOPPED,
            "closed": SMTC_CLOSED,
        }
    )
    players = {player.service: player.status for player in SmtcBackend(manager=manager).list_players()}
    assert players == {
        "playing": "Playing",
        "paused": "Paused",
        "stopped": "Stopped",
        "closed": "Stopped",
    }


def test_smtc_play_pause_toggles_from_session_status() -> None:
    playing = FakeSmtcManager({"app": SMTC_PLAYING})
    paused = FakeSmtcManager({"app": SMTC_PAUSED})
    stopped = FakeSmtcManager({"app": SMTC_STOPPED})

    assert SmtcBackend(manager=playing).send("app", "play_pause") is True
    assert SmtcBackend(manager=paused).send("app", "play_pause") is True
    assert SmtcBackend(manager=stopped).send("app", "play_pause") is True
    assert playing.calls == [("app", "pause")]
    assert paused.calls == [("app", "play")]
    assert stopped.calls == [("app", "play")]


def test_smtc_send_maps_next_previous_stop() -> None:
    manager = FakeSmtcManager({"app": SMTC_PLAYING})
    backend = SmtcBackend(manager=manager)
    assert backend.send("app", "next") is True
    assert backend.send("app", "previous") is True
    assert backend.send("app", "stop") is True
    assert manager.calls == [
        ("app", "next"),
        ("app", "previous"),
        ("app", "stop"),
    ]
    assert backend.send("app", "rewind") is False


def test_smtc_failure_returns_empty_or_false() -> None:
    backend = SmtcBackend(manager=FakeSmtcManager(fail=True))
    assert backend.list_players() == []
    assert backend.send("app", "play_pause") is False

    missing = SmtcBackend(manager=FakeSmtcManager({"app": SMTC_PLAYING}))
    assert missing.send("other", "next") is False


def test_smtc_backend_without_winsdk_is_noop() -> None:
    backend = SmtcBackend()
    assert backend.list_players() == []
    assert backend.send("session", "play_pause") is False


def test_load_smtc_backend_constructor_failure_is_noop(monkeypatch) -> None:
    import sys
    import types

    import nativmix.utils.media_control as media_control

    fake = types.ModuleType("nativmix.utils.media_smtc")

    class Boom:
        def __init__(self) -> None:
            raise RuntimeError("broken smtc")

    fake.SmtcBackend = Boom
    monkeypatch.setitem(sys.modules, "nativmix.utils.media_smtc", fake)
    monkeypatch.setattr(media_control.sys, "platform", "win32")
    assert media_control._load_smtc_backend() is None
    backend = media_control.create_media_backend()
    assert backend.list_players() == []
    assert backend.send("session", "stop") is False


def test_create_media_backend_windows_returns_smtc(monkeypatch) -> None:
    import nativmix.utils.media_control as media_control

    monkeypatch.setattr(media_control.sys, "platform", "win32")
    backend = create_media_backend()
    assert isinstance(backend, SmtcBackend)


def test_windows_extra_includes_winsdk_only() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    windows_block = text.split("windows = [", 1)[1].split("]", 1)[0]
    deps_block = text.split("dependencies = [", 1)[1].split("]", 1)[0]
    assert "winsdk" in windows_block
    assert "winsdk" not in deps_block


def test_windows_spec_hiddenimports_smtc_projection() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "packaging/win/nativmix.spec").read_text(encoding="utf-8")
    assert "nativmix.utils.media_smtc" in text
    assert "winsdk.windows.media.control" in text


def test_dispatch_media_cc_calls_backend_once() -> None:
    calls: list[tuple[str, str]] = []

    class FakeBackend:
        def list_players(self):
            return [Player("vlc", "Playing")]

        def send(self, service: str, action: str) -> bool:
            calls.append((service, action))
            return True

    dispatch_media_cc(1, 20, 127, {"play_pause": (1, 20)}, FakeBackend(), previous=None)
    assert calls == [("vlc", "play_pause")]


def test_dispatch_media_cc_returns_service_and_ignores_release() -> None:
    calls: list[tuple[str, str]] = []

    class FakeBackend:
        def list_players(self):
            return [Player("vlc", "Playing")]

        def send(self, service: str, action: str) -> bool:
            calls.append((service, action))
            return True

    backend = FakeBackend()
    bindings = {"play_pause": (1, 20)}
    assert dispatch_media_cc(1, 20, 127, bindings, backend, previous=None) == "vlc"
    assert dispatch_media_cc(1, 20, 0, bindings, backend, previous="vlc") is None
    assert calls == [("vlc", "play_pause")]


def test_dispatch_media_cc_no_player_is_noop() -> None:
    calls: list[tuple[str, str]] = []

    class FakeBackend:
        def list_players(self):
            return []

        def send(self, service: str, action: str) -> bool:
            calls.append((service, action))
            return True

    assert dispatch_media_cc(1, 20, 127, {"play_pause": (1, 20)}, FakeBackend(), previous=None) is None
    assert calls == []


def test_occupied_includes_volume_mute_crossfader_and_profile_ccs() -> None:
    occupied = collect_occupied_media_bindings(
        volume_mappings={(0, 7): 1},
        mute_mappings={(1, 8): 2},
        crossfader_binding=(20, 3),
        profile_ccs=[21, None, 22],
    )
    assert (0, "cc", 7) in occupied
    assert (1, "cc", 8) in occupied
    assert (3, "cc", 20) in occupied
    assert 21 in occupied
    assert 22 in occupied
    assert None not in occupied


def test_media_cc_blocks_other_handlers_on_learn_or_match() -> None:
    bindings = {"play_pause": (1, 20)}
    assert media_cc_blocks_other_handlers(1, 20, bindings, learn_active=False) is True
    assert media_cc_blocks_other_handlers(0, 20, bindings, learn_active=False) is False
    assert media_cc_blocks_other_handlers(0, 7, bindings, learn_active=True) is True


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_media_actions_window_rows_learn_clear_and_binding_label(qapp) -> None:
    from PyQt6.QtWidgets import QToolButton

    from nativmix.gui.media_actions_window import MediaActionsWindow

    window = MediaActionsWindow()
    learned: list[str] = []
    cleared: list[str] = []
    window.learn_requested.connect(learned.append)
    window.clear_requested.connect(cleared.append)

    labels = [window.binding_label(action).text() for action in ("play_pause", "next", "previous", "stop")]
    assert labels == ["—", "—", "—", "—"]

    window.set_binding("play_pause", 1, 20)
    assert "2" in window.binding_label("play_pause").text()
    assert "20" in window.binding_label("play_pause").text()

    window.learn_button("next").click()
    window.clear_button("stop").click()
    assert learned == ["next"]
    assert cleared == ["stop"]
    assert isinstance(window.learn_button("play_pause"), QToolButton)
    window.close()


def test_settings_midi_actions_button_emits(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from PyQt6.QtWidgets import QPushButton

    from nativmix.gui.settings_panel import SettingsPanel
    from nativmix.utils.config_manager import ConfigManager

    panel = SettingsPanel(ConfigManager())
    received: list[bool] = []
    panel.media_actions_requested.connect(lambda: received.append(True))
    buttons = [btn for btn in panel.findChildren(QPushButton) if btn.text() == "MIDI Actions"]
    assert len(buttons) == 1
    buttons[0].click()
    assert received == [True]
    panel.close()


def test_matched_media_cc_skips_midi_thread_side_effects(qapp) -> None:
    from nativmix.hardware.midi import MidiThread

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mappings({(1, 20): 0})
    thread.update_mute_mappings({(1, 20): 0})
    thread.set_profile_ccs(20, None, {})
    thread.update_media_bindings({(1, 20)})

    ccs: list[tuple[int, int, int]] = []
    volumes: list[object] = []
    mutes: list[int] = []
    profiles: list[str] = []
    thread.midi_cc_received.connect(lambda ch, cc, val: ccs.append((ch, cc, val)))
    thread.midi_volumes_changed.connect(volumes.append)
    thread.midi_mute_toggled.connect(mutes.append)
    thread.profile_switch_requested.connect(profiles.append)

    thread._handle_cc(1, 20, 127)
    assert ccs == [(1, 20, 127)]
    assert volumes == []
    assert mutes == []
    assert profiles == []


def test_media_learn_skips_midi_thread_side_effects_for_every_cc(qapp) -> None:
    from nativmix.hardware.midi import MidiThread

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mappings({(0, 7): 0})
    thread.update_mute_mappings({(1, 8): 1})
    thread.set_profile_ccs(21, None, {})
    thread.update_media_bindings({(2, 20)})
    thread.set_media_learn_active(True)

    ccs: list[tuple[int, int, int]] = []
    volumes: list[object] = []
    mutes: list[int] = []
    profiles: list[str] = []
    thread.midi_cc_received.connect(lambda ch, cc, val: ccs.append((ch, cc, val)))
    thread.midi_volumes_changed.connect(volumes.append)
    thread.midi_mute_toggled.connect(mutes.append)
    thread.profile_switch_requested.connect(profiles.append)

    thread._handle_cc(0, 7, 64)
    thread._handle_cc(1, 8, 127)
    thread._handle_cc(0, 21, 127)
    assert ccs == [(0, 7, 64), (1, 8, 127), (0, 21, 127)]
    assert volumes == []
    assert mutes == []
    assert profiles == []

    thread.set_media_learn_active(False)
    thread._handle_cc(0, 7, 32)
    assert volumes
    thread._handle_cc(1, 8, 127)
    assert mutes == [1]
    thread._handle_cc(0, 21, 127)
    assert profiles == ["next"]


def test_media_actions_window_hide_or_close_requests_learn_cancel(qapp) -> None:
    from nativmix.gui.media_actions_window import MediaActionsWindow

    window = MediaActionsWindow()
    cancelled: list[bool] = []
    window.learn_cancel_requested.connect(lambda: cancelled.append(True))
    window.set_learning("next")
    assert window.learn_button("next").text() == "Cancel"

    window.show()
    window.hide()
    assert cancelled == [True]

    window.set_learning(None)
    window.show()
    assert window.learn_button("next").text() == "Learn"
    assert window.learn_button("play_pause").text() == "Learn"

    window.close()
    assert cancelled == [True, True]
    window.set_learning(None)
    window.show()
    assert window.learn_button("next").text() == "Learn"


def test_profile_learn_blocked_when_media_consumed_or_active() -> None:
    from nativmix.utils.media_control import profile_learn_blocked_by_media

    bindings = {"play_pause": (1, 20)}
    assert profile_learn_blocked_by_media(1, 20, bindings, learn_active=False, consumed=False) is True
    assert profile_learn_blocked_by_media(0, 7, bindings, learn_active=True, consumed=False) is True
    assert profile_learn_blocked_by_media(0, 7, bindings, learn_active=False, consumed=True) is True
    assert profile_learn_blocked_by_media(0, 7, bindings, learn_active=False, consumed=False) is False


def test_profile_learn_cc_handler_is_queued_on_gui_thread() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "lib/nativmix/main.py").read_text(encoding="utf-8")
    assert "midi.midi_cc_received.connect(_on_midi_cc_for_profile_learn)" not in source
    assert "class _ProfileLearnBridge" in source
    assert "window.media_cc_blocks_other_handlers" not in source
    assert "profile_learn_blocked_by_media" in source
    assert "learn_cancel_requested" in source
    assert "connection_changed" in source


def test_mpris_dbus_timeout_is_short_and_applied() -> None:
    from nativmix.utils.media_mpris import MPRIS_DBUS_TIMEOUT_MS, apply_mpris_dbus_timeout

    assert 0 < MPRIS_DBUS_TIMEOUT_MS <= 1000
    applied: list[int] = []

    class FakeIface:
        def setTimeout(self, timeout_ms: int) -> None:
            applied.append(timeout_ms)

    apply_mpris_dbus_timeout(FakeIface())
    assert applied == [MPRIS_DBUS_TIMEOUT_MS]


def test_smtc_run_async_times_out_and_logs(caplog) -> None:
    import asyncio
    import logging

    from nativmix.utils.media_smtc import SMTC_WAIT_TIMEOUT_S, _run_async

    assert 0 < SMTC_WAIT_TIMEOUT_S <= 1.0

    async def hang() -> None:
        await asyncio.sleep(5)

    with caplog.at_level(logging.DEBUG, logger="nativmix.utils.media_smtc"):
        with pytest.raises(TimeoutError):
            _run_async(hang(), timeout=0.05)
    assert "timed out" in caplog.text.lower()


def test_windows_spec_collects_winsdk_like_pyqt6() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "packaging/win/nativmix.spec").read_text(encoding="utf-8")
    assert 'collect_all("PyQt6")' in text
    assert 'collect_all("winsdk")' in text
    assert "winsdk_binaries" in text
    assert "winsdk_datas" in text
    assert "winsdk_hidden" in text
