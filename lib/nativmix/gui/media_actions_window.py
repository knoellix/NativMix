"""MIDI Actions window for global media transport bindings.

The dialog only reports Learn/Clear intent and displays the current
``(midi_channel, cc)`` pair. Binding storage, conflict checks, and player
dispatch stay in ``main.py``.
"""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from nativmix.utils.media_control import MEDIA_ACTIONS
from nativmix.utils.qt_utils import _slot_guard

_ACTION_LABELS = {
    "play_pause": "Play/Pause",
    "next": "Next",
    "previous": "Previous",
    "stop": "Stop",
}


class MediaActionsWindow(QDialog):
    """Plain dialog with Play/Pause, Next, Previous, and Stop rows."""

    learn_requested = pyqtSignal(str)
    clear_requested = pyqtSignal(str)
    learn_cancel_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("MIDI Actions")
        self._binding_labels: dict[str, QLabel] = {}
        self._learn_buttons: dict[str, QPushButton] = {}
        self._clear_buttons: dict[str, QPushButton] = {}

        root = QVBoxLayout(self)
        form = QFormLayout()
        for action in MEDIA_ACTIONS:
            binding_label = QLabel("—")
            learn_btn = QPushButton("Learn")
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
        root.addLayout(form)

    def binding_label(self, action: str) -> QLabel:
        return self._binding_labels[action]

    def learn_button(self, action: str) -> QPushButton:
        return self._learn_buttons[action]

    def clear_button(self, action: str) -> QPushButton:
        return self._clear_buttons[action]

    def set_binding(self, action: str, midi_channel: int | None, cc: int | None) -> None:
        """Show the bound MIDI channel and CC, or an em dash when unset."""
        label = self._binding_labels.get(action)
        if label is None:
            return
        if midi_channel is None or cc is None:
            label.setText("—")
            return
        label.setText(f"M{int(midi_channel) + 1}/CC{int(cc)}")

    def set_learning(self, action: str | None) -> None:
        """Mark the Learn button for *action* as Cancel; reset the others."""
        for name, button in self._learn_buttons.items():
            button.setText("Cancel" if name == action else "Learn")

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
