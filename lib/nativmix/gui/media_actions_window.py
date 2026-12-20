"""MIDI Actions window for global media transport bindings and user commands.

The dialog only reports Learn/Clear/channel/command intent and displays the
current binding. Binding storage, conflict checks, player dispatch, and command
launch stay in ``main.py``.
"""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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


def _command_binding_text(entry: dict[str, object]) -> str:
    midi_channel = entry.get("midi_channel")
    number = entry.get("number")
    if midi_channel is None or number is None:
        return "—"
    kind = str(entry.get("kind") or KIND_CC)
    return _format_media_binding(int(midi_channel), int(number), kind)


class MediaActionsWindow(QDialog):
    """Dialog with media rows plus named user-command rows."""

    learn_requested = pyqtSignal(str)
    clear_requested = pyqtSignal(str)
    learn_cancel_requested = pyqtSignal()
    channel_changed = pyqtSignal(str, int)
    command_add_requested = pyqtSignal()
    command_name_changed = pyqtSignal(str, str)
    command_learn_requested = pyqtSignal(str)
    command_clear_requested = pyqtSignal(str)
    command_delete_requested = pyqtSignal(str)
    command_edit_requested = pyqtSignal(str)
    command_channel_changed = pyqtSignal(str, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("MIDI Actions")
        self._binding_labels: dict[str, QLabel] = {}
        self._learn_buttons: dict[str, QToolButton] = {}
        self._clear_buttons: dict[str, QPushButton] = {}
        self._learn_menus: dict[str, QMenu] = {}
        self._midi_channels: dict[str, int] = dict.fromkeys(MEDIA_ACTIONS, 0)
        self._learning_action: str | None = None
        self._command_rows: list[QWidget] = []
        self._command_name_edits: dict[str, QLineEdit] = {}
        self._command_binding_labels: dict[str, QLabel] = {}
        self._command_learn_buttons: dict[str, QToolButton] = {}
        self._command_learn_menus: dict[str, QMenu] = {}
        self._command_edit_buttons: dict[str, QPushButton] = {}
        self._command_clear_buttons: dict[str, QPushButton] = {}
        self._command_delete_buttons: dict[str, QPushButton] = {}
        self._command_midi_channels: dict[str, int] = {}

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

        commands_header = QHBoxLayout()
        commands_header.addWidget(QLabel("Commands"))
        commands_header.addStretch()
        self._add_button = QPushButton("+")
        self._add_button.setToolTip("Add a MIDI command")
        self._add_button.clicked.connect(self._on_add_clicked)
        commands_header.addWidget(self._add_button)
        root.addLayout(commands_header)
        self._command_layout = QVBoxLayout()
        root.addLayout(self._command_layout)

    def binding_label(self, action: str) -> QLabel:
        return self._binding_labels[action]

    def learn_button(self, action: str) -> QToolButton:
        return self._learn_buttons[action]

    def clear_button(self, action: str) -> QPushButton:
        return self._clear_buttons[action]

    def add_button(self) -> QPushButton:
        return self._add_button

    def command_name_edit(self, command_id: str) -> QLineEdit:
        return self._command_name_edits[command_id]

    def command_binding_label(self, command_id: str) -> QLabel:
        return self._command_binding_labels[command_id]

    def command_learn_button(self, command_id: str) -> QToolButton:
        return self._command_learn_buttons[command_id]

    def command_edit_button(self, command_id: str) -> QPushButton:
        return self._command_edit_buttons[command_id]

    def command_clear_button(self, command_id: str) -> QPushButton:
        return self._command_clear_buttons[command_id]

    def command_delete_button(self, command_id: str) -> QPushButton:
        return self._command_delete_buttons[command_id]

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

    def set_commands(self, commands: list[dict[str, object]]) -> None:
        """Rebuild command rows from *commands* without persisting them."""
        self._clear_command_rows()
        for entry in commands:
            command_id = str(entry.get("id") or "")
            if not command_id:
                continue
            self._add_command_row(command_id, entry)
        self.set_learning(self._learning_action)

    def set_learning(self, action: str | None) -> None:
        """Mark the Learn button for *action* as Cancel; reset the others."""
        self._learning_action = action
        for name, button in self._learn_buttons.items():
            if name == action:
                button.setText("Cancel")
                continue
            label = self._binding_labels[name].text()
            button.setText("Learn" if label == "—" else label)
        for command_id, button in self._command_learn_buttons.items():
            if command_id == action:
                button.setText("Cancel")
                continue
            label = self._command_binding_labels[command_id].text()
            button.setText("Learn" if label == "—" else label)

    def _clear_command_rows(self) -> None:
        for row in self._command_rows:
            self._command_layout.removeWidget(row)
            row.deleteLater()
        self._command_rows.clear()
        self._command_name_edits.clear()
        self._command_binding_labels.clear()
        self._command_learn_buttons.clear()
        self._command_learn_menus.clear()
        self._command_edit_buttons.clear()
        self._command_clear_buttons.clear()
        self._command_delete_buttons.clear()
        self._command_midi_channels.clear()

    def _add_command_row(self, command_id: str, entry: dict[str, object]) -> None:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        name_edit = QLineEdit(str(entry.get("name") or ""))
        name_edit.editingFinished.connect(lambda current=command_id: self._on_command_name_finished(current))
        binding_text = _command_binding_text(entry)
        binding_label = QLabel(binding_text)
        learn_btn = QToolButton()
        learn_btn.setText("Learn" if binding_text == "—" else binding_text)
        learn_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        learn_btn.setToolTip(
            "Learn a MIDI button (CC 127 or Note On).\nUse the ▼ menu to change MIDI channel (1–16) manually."
        )
        menu = QMenu(learn_btn)
        menu.aboutToShow.connect(lambda current=command_id: self._rebuild_command_channel_menu(current))
        learn_btn.setMenu(menu)
        command_btn = QPushButton("Command")
        clear_btn = QPushButton("Clear")
        delete_btn = QPushButton("Delete")
        learn_btn.clicked.connect(
            lambda checked=False, current=command_id: self._on_command_learn_clicked(current, checked)
        )
        command_btn.clicked.connect(
            lambda checked=False, current=command_id: self._on_command_edit_clicked(current, checked)
        )
        clear_btn.clicked.connect(
            lambda checked=False, current=command_id: self._on_command_clear_clicked(current, checked)
        )
        delete_btn.clicked.connect(
            lambda checked=False, current=command_id: self._on_command_delete_clicked(current, checked)
        )
        layout.addWidget(name_edit)
        layout.addWidget(binding_label)
        layout.addWidget(learn_btn)
        layout.addWidget(command_btn)
        layout.addWidget(clear_btn)
        layout.addWidget(delete_btn)
        self._command_layout.addWidget(row)
        midi_channel = entry.get("midi_channel")
        self._command_rows.append(row)
        self._command_name_edits[command_id] = name_edit
        self._command_binding_labels[command_id] = binding_label
        self._command_learn_buttons[command_id] = learn_btn
        self._command_learn_menus[command_id] = menu
        self._command_edit_buttons[command_id] = command_btn
        self._command_clear_buttons[command_id] = clear_btn
        self._command_delete_buttons[command_id] = delete_btn
        self._command_midi_channels[command_id] = max(0, min(15, int(midi_channel))) if midi_channel is not None else 0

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
    def _rebuild_command_channel_menu(self, command_id: str) -> None:
        menu = self._command_learn_menus[command_id]
        menu.clear()
        current = self._command_midi_channels.get(command_id, 0)
        for display in range(1, 17):
            act = menu.addAction(f"MIDI channel {display}")
            act.setCheckable(True)
            act.setChecked((display - 1) == current)
            act.triggered.connect(
                lambda _checked=False, current_id=command_id, midi_ch=display - 1: self._on_command_channel_chosen(
                    current_id, midi_ch
                )
            )

    @_slot_guard
    def _on_channel_chosen(self, action: str, midi_channel: int) -> None:
        self._midi_channels[action] = max(0, min(15, int(midi_channel)))
        self.channel_changed.emit(action, self._midi_channels[action])

    @_slot_guard
    def _on_command_channel_chosen(self, command_id: str, midi_channel: int) -> None:
        self._command_midi_channels[command_id] = max(0, min(15, int(midi_channel)))
        self.command_channel_changed.emit(command_id, self._command_midi_channels[command_id])

    @_slot_guard
    def _on_learn_clicked(self, action: str, checked: bool = False) -> None:
        self.learn_requested.emit(action)

    @_slot_guard
    def _on_clear_clicked(self, action: str, checked: bool = False) -> None:
        self.clear_requested.emit(action)

    @_slot_guard
    def _on_add_clicked(self, checked: bool = False) -> None:
        self.command_add_requested.emit()

    @_slot_guard
    def _on_command_name_finished(self, command_id: str) -> None:
        edit = self._command_name_edits.get(command_id)
        if edit is None:
            return
        self.command_name_changed.emit(command_id, edit.text())

    @_slot_guard
    def _on_command_learn_clicked(self, command_id: str, checked: bool = False) -> None:
        self.command_learn_requested.emit(command_id)

    @_slot_guard
    def _on_command_edit_clicked(self, command_id: str, checked: bool = False) -> None:
        self.command_edit_requested.emit(command_id)

    @_slot_guard
    def _on_command_clear_clicked(self, command_id: str, checked: bool = False) -> None:
        self.command_clear_requested.emit(command_id)

    @_slot_guard
    def _on_command_delete_clicked(self, command_id: str, checked: bool = False) -> None:
        self.command_delete_requested.emit(command_id)

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        """Cancel Learn when the dialog is closed, escaped, or otherwise hidden."""
        super().hideEvent(event)
        self.learn_cancel_requested.emit()
