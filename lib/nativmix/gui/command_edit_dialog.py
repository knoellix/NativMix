"""Dialog for editing a MIDI user-command shell line."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from nativmix.utils.qt_utils import _slot_guard


class CommandEditDialog(QDialog):
    """One command input line with OK (save) and Cancel (discard)."""

    def __init__(self, command: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Command")
        self._original = command
        self._accepted = command
        self._edit = QLineEdit(command)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self._on_cancel)
        layout = QVBoxLayout(self)
        layout.addWidget(self._edit)
        layout.addWidget(buttons)

    def set_command_text(self, text: str) -> None:
        """Replace the current editor text without accepting it."""
        self._edit.setText(text)

    def command_text(self) -> str:
        """Return the last accepted command line."""
        return self._accepted

    def accept(self) -> None:  # noqa: N802 - Qt override
        self._accepted = self._edit.text()
        super().accept()

    def reject(self) -> None:  # noqa: N802 - Qt override
        self._edit.setText(self._original)
        super().reject()

    @_slot_guard
    def _on_ok(self) -> None:
        self.accept()

    @_slot_guard
    def _on_cancel(self) -> None:
        self.reject()
