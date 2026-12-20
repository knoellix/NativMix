from pathlib import Path

import pytest

from nativmix.utils.midi_binding import KIND_CC, KIND_NOTE
from nativmix.utils.midi_commands import (
    COMMAND_COOLDOWN_S,
    CommandCooldown,
    command_argv,
    command_binding_conflict,
    command_for_event,
    launch_user_command,
)


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_flatpak_manifest_allows_flatpak_spawn_host() -> None:
    text = Path("flatpak/net.knoellix.NativMix.yml").read_text(encoding="utf-8")
    assert "--talk-name=org.freedesktop.Flatpak" in text


def test_midi_user_commands_roundtrip(tmp_path) -> None:
    from nativmix.utils.config_manager import ConfigManager

    cfg = ConfigManager(
        config_path=tmp_path / "config.json",
        profiles_dir=tmp_path / "profiles",
    )
    assert cfg.get_midi_user_commands() == []
    cfg.set_midi_user_commands(
        [
            {
                "id": "cmd-1",
                "name": "Browser",
                "command": "xdg-open https://example.com",
                "midi_channel": 0,
                "kind": "note",
                "number": 60,
            }
        ]
    )
    stored = cfg.get_midi_user_commands()
    assert stored[0]["id"] == "cmd-1"
    assert stored[0]["name"] == "Browser"
    assert stored[0]["command"] == "xdg-open https://example.com"
    assert stored[0]["kind"] == "note"
    cfg.set_midi_user_commands([])
    assert cfg.get_midi_user_commands() == []


COMMANDS = [
    {
        "id": "cmd-1",
        "name": "One",
        "command": "true",
        "midi_channel": 0,
        "kind": KIND_NOTE,
        "number": 60,
    }
]


def test_command_matches_note_press_only() -> None:
    assert command_for_event(0, 60, 100, COMMANDS, kind=KIND_NOTE) == "cmd-1"
    assert command_for_event(0, 60, 0, COMMANDS, kind=KIND_NOTE) is None
    assert command_for_event(0, 60, 127, COMMANDS, kind=KIND_CC) is None


def test_command_conflict_with_media_and_other_command() -> None:
    occupied = {(0, KIND_NOTE, 60)}
    assert command_binding_conflict("cmd-2", 0, 60, COMMANDS, occupied, kind=KIND_NOTE) == "occupied"
    assert command_binding_conflict("cmd-2", 0, 60, COMMANDS, set(), kind=KIND_NOTE) == "cmd-1"
    assert command_binding_conflict("cmd-1", 0, 60, COMMANDS, set(), kind=KIND_NOTE) is None


def test_cooldown_is_per_command_and_does_not_reset_on_ignore() -> None:
    gate = CommandCooldown(COMMAND_COOLDOWN_S)
    assert gate.allow("cmd-1", now=10.0) is True
    assert gate.allow("cmd-1", now=10.2) is False
    assert gate.allow("cmd-2", now=10.2) is True
    assert gate.allow("cmd-1", now=10.5) is True


def test_unbound_command_never_matches() -> None:
    unbound = [{"id": "cmd-2", "name": "Two", "command": "true"}]
    assert command_for_event(0, 60, 127, unbound, kind=KIND_CC) is None
    assert command_binding_conflict("cmd-3", 0, 60, unbound, set(), kind=KIND_CC) is None


def test_command_matches_cc_press_at_127() -> None:
    commands = [
        {
            "id": "cmd-cc",
            "name": "CC",
            "command": "true",
            "midi_channel": 1,
            "kind": KIND_CC,
            "number": 20,
        }
    ]
    assert command_for_event(1, 20, 127, commands) == "cmd-cc"
    assert command_for_event(1, 20, 126, commands) is None
    assert command_for_event(1, 20, 0, commands) is None


def test_profile_cc_and_legacy_pair_occupy_cc_only() -> None:
    assert command_binding_conflict("cmd-2", 9, 20, [], {20}, kind=KIND_CC) == "occupied"
    assert command_binding_conflict("cmd-2", 9, 20, [], {20}, kind=KIND_NOTE) is None
    assert command_binding_conflict("cmd-2", 0, 7, [], {(0, 7)}, kind=KIND_CC) == "occupied"
    assert command_binding_conflict("cmd-2", 1, 7, [], {(0, 7)}, kind=KIND_CC) is None
    assert command_binding_conflict("cmd-2", 0, 7, [], {(0, 7)}, kind=KIND_NOTE) is None


def test_command_argv_selects_platform_launcher() -> None:
    assert command_argv("echo hi", platform="linux", flatpak=False) == ["/bin/sh", "-c", "echo hi"]
    assert command_argv("echo hi", platform="win32", flatpak=False) == ["cmd.exe", "/c", "echo hi"]
    assert command_argv("echo hi", platform="linux", flatpak=True) == [
        "flatpak-spawn",
        "--host",
        "/bin/sh",
        "-c",
        "echo hi",
    ]
    assert command_argv("   ", platform="linux", flatpak=False) is None


def test_launch_user_command_empty_is_noop() -> None:
    calls: list[list[str]] = []
    assert launch_user_command("  ", runner=lambda argv: calls.append(argv)) is False
    assert calls == []


def test_launch_user_command_start_failure_returns_false() -> None:
    def boom(argv: list[str]) -> None:
        raise OSError("spawn failed")

    assert launch_user_command("true", runner=boom) is False


def test_command_argv_windows_ignores_flatpak() -> None:
    assert command_argv("echo hi", platform="win32", flatpak=True) == ["cmd.exe", "/c", "echo hi"]


def test_command_argv_strips_command() -> None:
    assert command_argv("  echo hi  ", platform="linux", flatpak=False) == ["/bin/sh", "-c", "echo hi"]
    assert command_argv("", platform="linux", flatpak=False) is None


def test_launch_user_command_success_calls_runner(monkeypatch) -> None:
    monkeypatch.setattr("nativmix.utils.midi_commands.sys.platform", "linux")
    monkeypatch.setattr("nativmix.utils.midi_commands.is_flatpak", lambda: False)
    calls: list[list[str]] = []
    assert launch_user_command("  echo hi  ", runner=lambda argv: calls.append(argv)) is True
    assert calls == [["/bin/sh", "-c", "echo hi"]]


def test_launch_user_command_uses_flatpak_host_spawn(monkeypatch) -> None:
    monkeypatch.setattr("nativmix.utils.midi_commands.sys.platform", "linux")
    monkeypatch.setattr("nativmix.utils.midi_commands.is_flatpak", lambda: True)
    calls: list[list[str]] = []
    assert launch_user_command("echo hi", runner=lambda argv: calls.append(argv)) is True
    assert calls == [["flatpak-spawn", "--host", "/bin/sh", "-c", "echo hi"]]


def test_command_edit_dialog_ok_and_cancel(qapp) -> None:
    from nativmix.gui.command_edit_dialog import CommandEditDialog

    dialog = CommandEditDialog("old")
    dialog.set_command_text("new")
    dialog.reject()
    assert dialog.command_text() == "old"

    dialog = CommandEditDialog("old")
    dialog.set_command_text("saved")
    dialog.accept()
    assert dialog.command_text() == "saved"


def test_media_actions_plus_adds_command_row_signals(qapp) -> None:
    from nativmix.gui.media_actions_window import MediaActionsWindow

    window = MediaActionsWindow()
    added: list[bool] = []
    deleted: list[str] = []
    window.command_add_requested.connect(lambda: added.append(True))
    window.command_delete_requested.connect(deleted.append)
    window.add_button().click()
    assert added == [True]
    window.set_commands([{"id": "cmd-1", "name": "Browser", "command": "true"}])
    assert window.command_name_edit("cmd-1").text() == "Browser"
    window.command_delete_button("cmd-1").click()
    assert deleted == ["cmd-1"]
    window.learn_button("play_pause").menu()  # media Learn still present
    window.close()


def test_command_row_emits_name_learn_clear_edit_and_channel(qapp) -> None:
    from nativmix.gui.media_actions_window import MediaActionsWindow

    window = MediaActionsWindow()
    names: list[tuple[str, str]] = []
    learned: list[str] = []
    cleared: list[str] = []
    edited: list[str] = []
    channels: list[tuple[str, int]] = []
    window.command_name_changed.connect(lambda command_id, name: names.append((command_id, name)))
    window.command_learn_requested.connect(learned.append)
    window.command_clear_requested.connect(cleared.append)
    window.command_edit_requested.connect(edited.append)
    window.command_channel_changed.connect(lambda command_id, channel: channels.append((command_id, channel)))
    window.set_commands(
        [
            {
                "id": "cmd-1",
                "name": "Browser",
                "command": "true",
                "midi_channel": 0,
                "kind": "note",
                "number": 60,
            }
        ]
    )
    assert window.command_binding_label("cmd-1").text() == "M1/N60"
    name_edit = window.command_name_edit("cmd-1")
    name_edit.setText("Mail")
    name_edit.editingFinished.emit()
    window.command_learn_button("cmd-1").click()
    window.command_clear_button("cmd-1").click()
    window.command_edit_button("cmd-1").click()
    window.command_learn_button("cmd-1").menu().aboutToShow.emit()
    window.command_learn_button("cmd-1").menu().actions()[2].trigger()
    assert names == [("cmd-1", "Mail")]
    assert learned == ["cmd-1"]
    assert cleared == ["cmd-1"]
    assert edited == ["cmd-1"]
    assert channels == [("cmd-1", 2)]
    window.close()


def test_set_learning_marks_command_learn_cancel(qapp) -> None:
    from nativmix.gui.media_actions_window import MediaActionsWindow

    window = MediaActionsWindow()
    window.set_commands([{"id": "cmd-1", "name": "", "command": ""}])
    assert window.command_binding_label("cmd-1").text() == "—"
    window.set_learning("cmd-1")
    assert window.command_learn_button("cmd-1").text() == "Cancel"
    assert window.learn_button("play_pause").text() == "Learn"
    window.set_learning("play_pause")
    assert window.learn_button("play_pause").text() == "Cancel"
    assert window.command_learn_button("cmd-1").text() == "Learn"
    window.set_learning(None)
    assert window.command_learn_button("cmd-1").text() == "Learn"
    window.close()


def test_matched_command_note_skips_mute(qapp) -> None:
    from nativmix.hardware.midi import MidiThread
    from nativmix.utils.midi_binding import KIND_NOTE

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mute_mappings({(0, KIND_NOTE, 60): 1})
    thread.update_command_bindings({(0, KIND_NOTE, 60)})
    mutes: list[int] = []
    thread.midi_mute_toggled.connect(mutes.append)
    thread._handle_note(0, 60, 100)
    assert mutes == []


def test_command_cooldown_blocks_second_launch() -> None:
    from nativmix.utils.midi_commands import CommandCooldown

    launches: list[str] = []
    gate = CommandCooldown(0.5)
    if gate.allow("cmd-1", now=1.0):
        launches.append("cmd-1")
    if gate.allow("cmd-1", now=1.2):
        launches.append("cmd-1")
    assert launches == ["cmd-1"]


def test_matched_command_cc_skips_fader_mute_and_profile(qapp) -> None:
    from nativmix.hardware.midi import MidiThread

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mappings({(1, 20): 0})
    thread.update_mute_mappings({(1, 20): 0})
    thread.set_profile_ccs(20, None, {})
    thread.update_command_bindings({(1, 20)})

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


def test_command_learn_skips_midi_thread_side_effects(qapp) -> None:
    from nativmix.hardware.midi import MidiThread

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mappings({(0, 7): 0})
    thread.update_mute_mappings({(1, 8): 1})
    thread.set_profile_ccs(21, None, {})
    thread.set_command_learn_active(True)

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

    thread.set_command_learn_active(False)
    thread._handle_cc(0, 7, 32)
    assert volumes
    thread._handle_cc(1, 8, 127)
    assert mutes == [1]
    thread._handle_cc(0, 21, 127)
    assert profiles == ["next"]


def test_media_learn_still_skips_when_command_learn_also_active(qapp) -> None:
    from nativmix.hardware.midi import MidiThread

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mute_mappings({(0, 8): 1})
    thread.set_media_learn_active(True)
    thread.set_command_learn_active(True)
    mutes: list[int] = []
    thread.midi_mute_toggled.connect(mutes.append)
    thread._handle_cc(0, 8, 127)
    assert mutes == []


def test_main_window_blocks_command_learn_and_bindings(qapp, tmp_path) -> None:
    from unittest.mock import MagicMock

    from nativmix.gui.main_window import MainWindow
    from nativmix.utils.config_manager import ConfigManager
    from nativmix.utils.midi_binding import KIND_NOTE

    cfg = ConfigManager(
        config_path=tmp_path / "config.json",
        profiles_dir=tmp_path / "profiles",
    )
    cfg.set_midi_user_commands(
        [
            {
                "id": "cmd-1",
                "name": "One",
                "command": "true",
                "midi_channel": 0,
                "kind": KIND_NOTE,
                "number": 60,
            }
        ]
    )
    window = MainWindow(cfg, MagicMock())
    assert window.media_cc_blocks_other_handlers(0, 60, kind="note") is True
    assert window.media_cc_blocks_other_handlers(0, 60, kind="cc") is False
    window.set_command_learn_active(True)
    assert window.media_cc_blocks_other_handlers(1, 7) is True
    window.set_command_learn_active(False)
    assert window.media_cc_blocks_other_handlers(1, 7) is False
    window.close()


def test_main_wires_command_learn_dispatch_and_occupied_keys() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "lib/nativmix/main.py").read_text(encoding="utf-8")
    assert "command_add_requested" in source
    assert "command_learn_requested" in source
    assert "command_edit_requested" in source
    assert "command_clear_requested" in source
    assert "command_delete_requested" in source
    assert "command_name_changed" in source
    assert "command_channel_changed" in source
    assert "set_commands(" in source
    assert "CommandEditDialog" in source
    assert "launch_user_command" in source
    assert "CommandCooldown" in source
    assert "update_command_bindings" in source
    assert "set_command_learn_active" in source
    assert "command_for_event" in source
    assert "command_binding_conflict" in source
    assert "uuid4" in source
