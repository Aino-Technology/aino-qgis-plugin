"""One stylesheet for the Aino dock, keyed by a `role` property on widgets.

Brand colours follow aino.world: ink #292929, muted #636363, accent orange #FF694F.
Only the Run analysis button is filled; every other action is a chip or a text link.
"""

from qgis.PyQt import QtCore, QtWidgets
from qgis.PyQt.QtCore import Qt

INK = "#292929"
MUTED = "#636363"
FAINT = "#8C8C8C"
LINE = "#E6E6E6"
SURFACE = "#F7F7F7"
ACCENT = "#FF694F"
ACCENT_HOVER = "#F2553A"
SUCCESS = "#12B76A"
DANGER = "#D92D20"

_POINTING = getattr(getattr(Qt, "CursorShape", Qt), "PointingHandCursor")

STYLE = f"""
QTabWidget, QTabWidget > QWidget {{ background: #FFFFFF; color: {INK}; }}
QTabWidget::pane {{ border: none; background: #FFFFFF; }}
QLabel {{ color: {INK}; }}
QLabel[role="muted"] {{ color: {MUTED}; font-size: 11px; }}
QLabel[role="title"] {{ color: {INK}; font-size: 17px; font-weight: 700; }}
QLabel[role="headline"] {{ color: {INK}; font-size: 14px; font-weight: 600; }}
QLabel[role="error"] {{ color: {DANGER}; font-size: 11px; }}

QTextEdit#prompt_field {{
  background: {SURFACE}; color: {INK};
  border: 1px solid {LINE}; border-radius: 12px; padding: 10px;
  font-size: 13px; selection-background-color: #FFD3CA;
}}
QTextEdit#prompt_field:focus {{ border: 1px solid {ACCENT}; background: #FFFFFF; }}

QPushButton[role="primary"] {{
  background: {ACCENT}; color: #FFFFFF; border: none; border-radius: 10px;
  padding: 10px 16px; font-size: 13px; font-weight: 600;
}}
QPushButton[role="primary"]:hover {{ background: {ACCENT_HOVER}; }}
QPushButton[role="primary"]:focus {{ border: 2px solid {INK}; }}
QPushButton[role="primary"]:disabled {{ background: #FFE3DD; color: #B8452F; }}

QPushButton[role="chip"] {{
  background: #FFFFFF; color: {MUTED}; border: 1px solid {LINE};
  border-radius: 9px; padding: 3px 10px; font-size: 11px; min-height: 14px;
}}
QPushButton[role="chip"]:hover {{ color: {INK}; border-color: #C8C8C8; }}
QPushButton[role="chip"]:checked {{ background: {INK}; color: #FFFFFF; border-color: {INK}; }}
QPushButton[role="chip"]:focus {{ border: 1px solid {ACCENT}; }}
QPushButton[role="chip"]:disabled {{ color: #BDBDBD; }}

QPushButton[role="secondary"] {{
  background: #FFFFFF; color: {INK}; border: 1px solid {INK};
  border-radius: 8px; padding: 6px 12px; font-size: 12px;
}}
QPushButton[role="secondary"]:hover {{ background: {SURFACE}; }}
QPushButton[role="secondary"]:focus {{ border: 2px solid {ACCENT}; }}
QPushButton[role="secondary"]:disabled {{ color: #BDBDBD; border-color: {LINE}; }}

QPushButton[role="link"] {{
  background: transparent; color: {MUTED}; border: none;
  padding: 2px 0px; font-size: 11px; text-align: left;
}}
QPushButton[role="link"]:hover {{ color: {INK}; text-decoration: underline; }}
QPushButton[role="link"]:focus {{ color: {INK}; text-decoration: underline; }}
QPushButton[role="link"]:checked {{ color: {INK}; }}
QPushButton[role="accent-link"] {{
  background: transparent; color: {ACCENT}; border: none;
  padding: 2px 0px; font-size: 11px; font-weight: 600; text-align: left;
}}
QPushButton[role="accent-link"]:hover {{ color: {ACCENT_HOVER}; text-decoration: underline; }}

QFrame[role="alert"] {{ background: #FFF4F1; border: 1px solid #FFD3CA; border-radius: 12px; }}
QFrame[role="alert"] QLabel {{ background: transparent; border: none; }}
QLabel[role="alert-title"] {{ color: {INK}; font-size: 14px; font-weight: 700; }}
QLabel[role="alert-text"] {{ color: {INK}; font-size: 12px; }}
QFrame[role="card"] {{ background: #FFFFFF; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame[role="option"] {{ background: #FFFFFF; border: 1px solid {LINE}; border-radius: 8px; }}
QFrame[role="option"]:hover {{ border-color: #C8C8C8; }}
QFrame[role="divider"] {{ background: {LINE}; border: none; max-height: 1px; min-height: 1px; }}

QTextBrowser {{
  background: {SURFACE}; color: {INK}; border: none; border-radius: 8px; padding: 6px;
}}
QPlainTextEdit {{
  background: {SURFACE}; color: {INK}; border: 1px solid {LINE}; border-radius: 8px; padding: 6px;
}}
QPlainTextEdit:focus {{ border: 1px solid {ACCENT}; }}
QListWidget {{
  background: #FFFFFF; color: {INK}; border: 1px solid {LINE}; border-radius: 8px; padding: 2px;
}}
QComboBox, QDoubleSpinBox {{
  background: #FFFFFF; color: {INK}; border: 1px solid {LINE}; border-radius: 6px;
  padding: 2px 6px; font-size: 11px;
}}
QRadioButton, QCheckBox {{ color: {INK}; }}
QRadioButton::indicator, QCheckBox::indicator {{
  width: 14px; height: 14px; border: 1px solid {FAINT}; background: #FFFFFF;
}}
QRadioButton::indicator {{ border-radius: 7px; }}
QRadioButton::indicator:checked, QCheckBox::indicator:checked {{
  background: {ACCENT}; border-color: {ACCENT};
}}

QMessageBox {{ background: #FFFFFF; color: {INK}; }}
QMessageBox QLabel {{ background: transparent; color: {INK}; }}
QMessageBox QPushButton {{
  background: #FFFFFF; color: {INK}; border: 1px solid {INK};
  border-radius: 8px; min-width: 72px; padding: 5px 14px;
}}
"""


def set_role(widget, role):
    """Tag a widget for STYLE and re-polish it so the change applies at once."""
    widget.setProperty("role", role)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    if isinstance(widget, QtWidgets.QAbstractButton):
        widget.setCursor(_POINTING)
    return widget


class LinkButton(QtWidgets.QPushButton):
    """A text-link action that is hidden whenever it cannot be used."""

    def __init__(self, text, parent=None, role="link"):
        super().__init__(text, parent)
        set_role(self, role)
        self.setFlat(True)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Maximum, QtWidgets.QSizePolicy.Policy.Fixed
        )

    def setEnabled(self, enabled):
        super().setEnabled(enabled)
        self.setVisible(bool(enabled))


class AutoLabel(QtWidgets.QLabel):
    """A label that takes no space while it has no text."""

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))

    def clear(self):
        super().clear()
        self.hide()


class WrappedPlaceholder(QtCore.QObject):
    """A placeholder for QTextEdit that wraps instead of being cut off.

    Qt draws QTextEdit placeholders on one line, so a long example is clipped in a
    narrow dock. This label sits in the viewport, ignores the mouse and is shown
    only while the field is empty.
    """

    def __init__(self, editor, text):
        super().__init__(editor)
        self.editor = editor
        editor.setPlaceholderText("")
        editor.setAccessibleDescription(text)
        self.label = QtWidgets.QLabel(text, editor.viewport())
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.label.setStyleSheet(
            f"color: {FAINT}; background: transparent; border: none; padding: 0px;"
        )
        self.label.setFont(editor.font())
        editor.viewport().installEventFilter(self)
        editor.textChanged.connect(self.update)
        self.update()

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show):
            self.update()
        return False

    def update(self):
        margin = int(self.editor.document().documentMargin())
        area = self.editor.viewport().rect().adjusted(margin, margin, -margin, -margin)
        self.label.setGeometry(area)
        self.label.setVisible(not self.editor.toPlainText())


def muted_label(text="", parent=None, role="muted"):
    label = AutoLabel(text, parent)
    label.setVisible(bool(text))
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    set_role(label, role)
    return label
