"""Note On bindings for mute and media, distinct from Control Change."""

from __future__ import annotations

import pytest

from nativmix.utils.media_control import (
    collect_occupied_media_bindings,
    dispatch_media_cc,
    media_action_for_cc,
    media_binding_conflict,
    media_cc_blocks_other_handlers,
)
from nativmix.utils.midi_binding import KIND_CC, KIND_NOTE


def test_note_and_cc_with_same_number_are_different_bindings() -> None:
    bindings = {"play_pause": (0, KIND_NOTE, 7)}
    assert media_action_for_cc(0, 7, 127, bindings, kind=KIND_NOTE) == "play_pause"
    assert media_action_for_cc(0, 7, 127, bindings, kind=KIND_CC) is None
    assert media_action_for_cc(0, 7, 64, bindings, kind=KIND_NOTE) == "play_pause"
    assert media_action_for_cc(0, 7, 0, bindings, kind=KIND_NOTE) is None


def test_note_learn_does_not_conflict_with_same_cc_number() -> None:
    occupied = collect_occupied_media_bindings(
        volume_mappings={(0, 7): 1},
        mute_mappings={(0, KIND_CC, 8): 2},
        crossfader_binding=(20, 3),
        profile_ccs=[21],
    )
    assert media_binding_conflict("next", 0, 7, {}, occupied, kind=KIND_NOTE) is None
    assert media_binding_conflict("next", 0, 7, {}, occupied, kind=KIND_CC) == "occupied"
    assert media_binding_conflict("next", 0, 21, {}, occupied, kind=KIND_NOTE) is None
    assert media_binding_conflict("next", 9, 21, {}, occupied, kind=KIND_CC) == "occupied"


def test_note_media_binding_does_not_block_same_cc() -> None:
    bindings = {"play_pause": (1, KIND_NOTE, 20)}
    assert media_cc_blocks_other_handlers(1, 20, bindings, learn_active=False, kind=KIND_NOTE) is True
    assert media_cc_blocks_other_handlers(1, 20, bindings, learn_active=False, kind=KIND_CC) is False


def test_dispatch_note_press_calls_backend() -> None:
    calls: list[tuple[str, str]] = []

    class FakeBackend:
        def list_players(self):
            from nativmix.utils.media_control import Player

            return [Player("vlc", "Playing")]

        def send(self, service: str, action: str) -> bool:
            calls.append((service, action))
            return True

    bindings = {"play_pause": (1, KIND_NOTE, 11)}
    assert dispatch_media_cc(1, 11, 100, bindings, FakeBackend(), previous=None, kind=KIND_NOTE) == "vlc"
    assert dispatch_media_cc(1, 11, 0, bindings, FakeBackend(), previous="vlc", kind=KIND_NOTE) is None
    assert calls == [("vlc", "play_pause")]


def test_media_note_binding_roundtrip(tmp_path) -> None:
    from nativmix.utils.config_manager import ConfigManager

    cfg = ConfigManager(
        config_path=tmp_path / "config.json",
        profiles_dir=tmp_path / "profiles",
    )
    cfg.set_media_midi_binding("play_pause", 0, 11, kind=KIND_NOTE)
    assert cfg.get_media_midi_binding("play_pause") == (0, KIND_NOTE, 11)
    cfg.set_media_midi_binding("stop", 1, 20)
    assert cfg.get_media_midi_binding("stop") == (1, KIND_CC, 20)


def test_legacy_media_cc_binding_loads_as_cc(tmp_path) -> None:
    import json

    from nativmix.utils.config_manager import ConfigManager

    config_path = tmp_path / "config.json"
    cfg = ConfigManager(config_path=config_path, profiles_dir=tmp_path / "profiles")
    data = json.loads(config_path.read_text(encoding="utf-8"))
    data.setdefault("settings", {})["media_midi_bindings"] = {
        "play_pause": {"midi_channel": 0, "cc": 42},
    }
    config_path.write_text(json.dumps(data), encoding="utf-8")
    loaded = ConfigManager(config_path=config_path, profiles_dir=tmp_path / "profiles")
    assert loaded.get_media_midi_binding("play_pause") == (0, KIND_CC, 42)
    del cfg


def test_mute_note_mapping_roundtrip(tmp_path) -> None:
    from nativmix.utils.config_manager import ConfigManager

    cfg = ConfigManager(
        config_path=tmp_path / "config.json",
        profiles_dir=tmp_path / "profiles",
    )
    cfg.set_midi_mute_cc(0, 60, midi_channel=1, kind=KIND_NOTE)
    assert cfg.get_midi_mute_cc(0) == 60
    assert cfg.get_midi_mute_kind(0) == KIND_NOTE
    assert cfg.get_all_midi_mute_mappings() == {(1, KIND_NOTE, 60): 0}


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_note_on_toggles_mute_and_note_off_does_not(qapp) -> None:
    from nativmix.hardware.midi import MidiThread

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mute_mappings({(0, KIND_NOTE, 60): 2})

    mutes: list[int] = []
    notes: list[tuple[int, int, int]] = []
    thread.midi_mute_toggled.connect(mutes.append)
    thread.midi_note_received.connect(lambda ch, note, vel: notes.append((ch, note, vel)))

    thread._handle_note(0, 60, 100)
    thread._handle_note(0, 60, 0)
    thread._handle_raw_midi([0x80, 60, 0])
    assert notes == [(0, 60, 100)]
    assert mutes == [2]


def test_cc_mute_still_requires_value_127(qapp) -> None:
    from nativmix.hardware.midi import MidiThread

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mute_mappings({(1, KIND_CC, 8): 1})
    mutes: list[int] = []
    thread.midi_mute_toggled.connect(mutes.append)
    thread._handle_cc(1, 8, 64)
    thread._handle_cc(1, 8, 127)
    assert mutes == [1]


def test_note_does_not_move_fader_or_switch_profile(qapp) -> None:
    from nativmix.hardware.midi import MidiThread

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mappings({(0, 60): 0})
    thread.set_profile_ccs(60, None, {})
    volumes: list[object] = []
    profiles: list[str] = []
    thread.midi_volumes_changed.connect(volumes.append)
    thread.profile_switch_requested.connect(profiles.append)
    thread._handle_note(0, 60, 127)
    assert volumes == []
    assert profiles == []


def test_media_note_skips_mute_side_effect(qapp) -> None:
    from nativmix.hardware.midi import MidiThread

    thread = MidiThread(device_name="", input_mode="midi_only")
    thread.update_mute_mappings({(0, KIND_NOTE, 11): 0})
    thread.update_media_bindings({(0, KIND_NOTE, 11)})
    mutes: list[int] = []
    thread.midi_mute_toggled.connect(mutes.append)
    thread._handle_note(0, 11, 127)
    assert mutes == []


def test_virtual_raw_note_on_is_handled(qapp) -> None:
    from nativmix.hardware.midi import MidiThread

    thread = MidiThread(device_name="", input_mode="midi_only")
    notes: list[tuple[int, int, int]] = []
    thread.midi_note_received.connect(lambda ch, note, vel: notes.append((ch, note, vel)))
    thread._handle_raw_midi([0x90, 11, 127])
    thread._handle_raw_midi([0x90, 11, 0])
    thread._handle_raw_midi([0xB0, 7, 64])
    assert notes == [(0, 11, 127)]


def test_media_actions_learn_matches_old_strip_controls(qapp) -> None:
    from PyQt6.QtWidgets import QToolButton

    from nativmix.gui.media_actions_window import MediaActionsWindow

    window = MediaActionsWindow()
    channels: list[tuple[str, int]] = []
    window.channel_changed.connect(lambda action, midi_ch: channels.append((action, midi_ch)))

    learn = window.learn_button("play_pause")
    assert isinstance(learn, QToolButton)
    assert learn.menu() is not None
    learn.menu().aboutToShow.emit()
    labels = [action.text() for action in learn.menu().actions()]
    assert labels[0] == "MIDI channel 1"
    assert labels[-1] == "MIDI channel 16"
    learn.menu().actions()[2].trigger()
    assert channels == [("play_pause", 2)]

    window.set_binding("play_pause", 0, 7, kind=KIND_CC)
    assert "CC" in window.binding_label("play_pause").text() or "7" in learn.text()
    window.set_binding("next", 1, 11, kind=KIND_NOTE)
    assert "N" in window.learn_button("next").text() or "N" in window.binding_label("next").text()

    window.set_learning("previous")
    assert window.learn_button("previous").text() == "Cancel"
    window.close()
