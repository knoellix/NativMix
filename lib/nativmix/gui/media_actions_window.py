"""MIDI Actions window for global media transport bindings.

The dialog only reports Learn/Clear/channel intent and displays the current
binding. Binding storage, conflict checks, and player dispatch stay in
``main.py``.
"""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from nativmix.utils.media_control import MEDIA_ACTIONS
from nativmix.utils.midi_binding import KIND_CC, KIND_NOTE, normalize_kind
from nativmix.utils.qt_utils import _slot_guard

_ACTION_LABELS = {
    "play_pause": "Play/Pause",
    "next": "Next",
    "previous": "Previous",
    "stop": "Stop",
}


def _format_media_binding(midi_channel: int, number: int, kind: str) -> str:
    prefix = "N" if normalize_kind(kind) == KIND_NOTE else "CC"
    return f"M{int(midi_channel) + 1}/{prefix}{int(number)}"


class MediaActionsWindow(QDialog):
    """Dialog with Play/Pause, Next, Previous, and Stop rows."""

    learn_requested = pyqtSignal(str)
    clear_requested = pyqtSignal(str)
    learn_cancel_requested = pyqtSignal()
    channel_changed = pyqtSignal(str, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("MIDI Actions")
        self._binding_labels: dict[str, QLabel] = {}
        self._learn_buttons: dict[str, QToolButton] = {}
        self._clear_buttons: dict[str, QPushButton] = {}
        self._learn_menus: dict[str, QMenu] = {}
        self._midi_channels: dict[str, int] = dict.fromkeys(MEDIA_ACTIONS, 0)
        self._learning_action: str | None = None

        root = QVBoxLayout(self)
        form = QFormLayout()
        for action in MEDIA_ACTIONS:
            binding_label = QLabel("—")
            learn_btn = QToolButton()
            learn_btn.setText("Learn")
            learn_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            learn_btn.setToolTip(
                "Learn a MIDI button (CC 127 or Note On).\nUse the ▼ menu to change MIDI channel (1–16) manually."
            )
            menu = QMenu(learn_btn)
            menu.aboutToShow.connect(lambda current=action: self._rebuild_channel_menu(current))
            learn_btn.setMenu(menu)
            clear_btn = QPushButton("Clear")
            learn_btn.clicked.connect(lambda checked=False, current=action: self._on_learn_clicked(current, checked))
            clear_btn.clicked.connect(lambda checked=False, current=action: self._on_clear_clicked(current, checked))
            row = QHBoxLayout()
            row.addWidget(binding_label)
            row.addWidget(learn_btn)
            row.addWidget(clear_btn)
            form.addRow(_ACTION_LABELS[action], row)
            self._binding_labels[action] = binding_label
            self._learn_buttons[action] = learn_btn
            self._clear_buttons[action] = clear_btn
            self._learn_menus[action] = menu
        root.addLayout(form)

    def binding_label(self, action: str) -> QLabel:
        return self._binding_labels[action]

    def learn_button(self, action: str) -> QToolButton:
        return self._learn_buttons[action]

    def clear_button(self, action: str) -> QPushButton:
        return self._clear_buttons[action]

    def set_binding(
        self,
        action: str,
        midi_channel: int | None,
        cc: int | None,
        kind: str = KIND_CC,
    ) -> None:
        """Show the bound MIDI channel and CC/note, or an em dash when unset."""
        label = self._binding_labels.get(action)
        button = self._learn_buttons.get(action)
        if label is None or button is None:
            return
        if midi_channel is None or cc is None:
            label.setText("—")
            if self._learning_action != action:
                button.setText("Learn")
            return
        self._midi_channels[action] = max(0, min(15, int(midi_channel)))
        text = _format_media_binding(midi_channel, cc, kind)
        label.setText(text)
        if self._learning_action != action:
            button.setText(text)

    def set_learning(self, action: str | None) -> None:
        """Mark the Learn button for *action* as Cancel; reset the others."""
        self._learning_action = action
        for name, button in self._learn_buttons.items():
            if name == action:
                button.setText("Cancel")
                continue
            label = self._binding_labels[name].text()
            button.setText("Learn" if label == "—" else label)

    @_slot_guard
    def _rebuild_channel_menu(self, action: str) -> None:
        menu = self._learn_menus[action]
        menu.clear()
        current = self._midi_channels.get(action, 0)
        for display in range(1, 17):
            act = menu.addAction(f"MIDI channel {display}")
            act.setCheckable(True)
            act.setChecked((display - 1) == current)
            act.triggered.connect(
                lambda _checked=False, current_action=action, midi_ch=display - 1: self._on_channel_chosen(
                    current_action, midi_ch
                )
            )

    @_slot_guard
    def _on_channel_chosen(self, action: str, midi_channel: int) -> None:
        self._midi_channels[action] = max(0, min(15, int(midi_channel)))
        self.channel_changed.emit(action, self._midi_channels[action])

    @_slot_guard
    def _on_learn_clicked(self, action: str, checked: bool = False) -> None:
        self.learn_requested.emit(action)

    @_slot_guard
    def _on_clear_clicked(self, action: str, checked: bool = False) -> None:
        self.clear_requested.emit(action)

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        """Cancel Learn when the dialog is closed, escaped, or otherwise hidden."""
        super().hideEvent(event)
        self.learn_cancel_requested.emit()
