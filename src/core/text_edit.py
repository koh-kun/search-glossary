"""
The input box: a text editor that tidies up whatever is pasted into it.
"""

import re

from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QBrush, QColor, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QTextEdit

FONT_FAMILY = "Segoe UI"
FONT_SIZE = 10
TEXT_COLOR_LIGHT = "#333333"   # dark text, for the light theme
TEXT_COLOR_DARK = "#e0e0e0"    # light text, for the dark theme


class FormattedTextEdit(QTextEdit):
    """
    A QTextEdit that gives pasted text one consistent font, size and colour,
    while keeping bold, italics, bullet points and so on.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_dark_mode = False

    def set_dark_mode(self, is_dark):
        """Switch text colour to suit the theme, including existing text."""
        self.is_dark_mode = is_dark
        cursor = self.textCursor()          # a copy, so the user's own
        cursor.select(QTextCursor.Document)  # selection is left alone
        self._apply_house_style(cursor)
        # Also covers text typed from now on, even if the box is empty.
        self.mergeCurrentCharFormat(self._house_style())

    def insertFromMimeData(self, source):
        """
        Qt calls this whenever something is pasted or dropped in.

        We let Qt do the pasting, then select what was just added and restyle
        it. The HTML itself is never edited apart from dropping images, so
        no words can be lost.
        """
        start = self.textCursor().selectionStart()

        if source.hasHtml():
            without_images = QMimeData()
            without_images.setHtml(re.sub(r"<img[^>]*>", "", source.html()))
            super().insertFromMimeData(without_images)
        else:
            super().insertFromMimeData(source)

        # The cursor now sits at the end of the pasted text.
        cursor = self.textCursor()
        end = cursor.position()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)

        # "join" makes paste + restyle a single step for Ctrl+Z.
        cursor.joinPreviousEditBlock()
        self._apply_house_style(cursor)
        cursor.endEditBlock()

    def _house_style(self):
        """The font, size and colours that all text should have."""
        style = QTextCharFormat()
        style.setFontFamilies([FONT_FAMILY])
        style.setFontPointSize(FONT_SIZE)
        style.setForeground(
            QColor(TEXT_COLOR_DARK if self.is_dark_mode else TEXT_COLOR_LIGHT)
        )
        style.setBackground(QBrush(Qt.NoBrush))
        return style

    def _apply_house_style(self, cursor):
        """
        Restyle the text selected by cursor.

        "merge" changes only the properties we name, which is why bold and
        italics survive. The block format is the paragraph's own background,
        separate from the background behind the letters.
        """
        cursor.mergeCharFormat(self._house_style())
        paragraph = QTextBlockFormat()
        paragraph.setBackground(QBrush(Qt.NoBrush))
        cursor.mergeBlockFormat(paragraph)
