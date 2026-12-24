#!/usr/bin/env python3
"""
Search Glossary App

A cross-platform desktop application that identifies specialized terminology in pasted text,
displays translations from a glossary, and allows users to copy translations to the clipboard.
"""

import logging
import sys
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QPalette
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView,
    QLabel, QMainWindow, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.glossary import GlossaryManager, user_data_dir
from core.text_edit import FormattedTextEdit
from core.updater import UpdateManager
from version import APP_VERSION   # set in src/version.py, nowhere else

logger = logging.getLogger(__name__)

# (label in the dropdown, language code, glossary file)
LANGUAGES = [
    ("English", "en", "Ja_En_Glossary.csv"),
    ("한국어", "ko", "Ja_Ko_Glossary.csv"),
    ("中文", "zh", "Ja_Zh_Glossary.csv"),
]

# The English CSV has English column names. These are shown instead.
# The Korean and Chinese CSVs already have Japanese ones.
COLUMN_LABELS = {"term": "用語", "translation": "翻訳", "notes": "注釈"}

LIGHT_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #f5f5f5;
    color: #333333;
}
QTextEdit, QTableWidget {
    background-color: white;
    border: 1px solid #cccccc;
}
QTableWidget::item:alternate {
    background-color: #f0f7ff;
}
QPushButton {
    background-color: #e0e0e0;
    border: 1px solid #bbbbbb;
    padding: 5px 10px;
    border-radius: 3px;
}
QPushButton:hover {
    background-color: #d0d0d0;
}
QHeaderView::section {
    background-color: #e0e0e0;
    padding: 4px;
    border: 1px solid #cccccc;
}
"""

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #2e2e2e;
    color: #e0e0e0;
}
QTextEdit, QTableWidget {
    background-color: #3a3a3a;
    color: #e0e0e0;
    border: 1px solid #555555;
}
QTableWidget::item:alternate {
    background-color: #404040;
}
QTableWidget::item {
    color: #e0e0e0;
}
QPushButton {
    background-color: #505050;
    color: #e0e0e0;
    border: 1px solid #666666;
    padding: 5px 10px;
    border-radius: 3px;
}
QPushButton:hover {
    background-color: #606060;
}
QHeaderView::section {
    background-color: #404040;
    color: #e0e0e0;
    padding: 4px;
    border: 1px solid #555555;
}
QLabel, QComboBox {
    color: #e0e0e0;
}
QComboBox {
    background-color: #3a3a3a;
    border: 1px solid #555555;
}
QComboBox QAbstractItemView {
    background-color: #3a3a3a;
    color: #e0e0e0;
}
QStatusBar {
    color: #e0e0e0;
}
"""


def is_dark_theme(app):
    """Detect if the system is using a dark theme."""
    return app.palette().color(QPalette.Window).lightness() < 128


def bundled_glossaries_dir():
    """Locate the glossaries that ship with the app."""
    if getattr(sys, "frozen", False):
        # Running from a PyInstaller build: data files are in a folder
        # that PyInstaller records in sys._MEIPASS.
        return Path(sys._MEIPASS) / "glossaries"
    # Running from source: src/main.py -> repo root -> glossaries/
    return Path(__file__).resolve().parent.parent / "glossaries"


class BackgroundTask(QThread):
    """
    Runs one slow function without freezing the window.

    A window can only do one thing at a time. If it waits for the network, it
    can't redraw or react to clicks, and Windows calls it "not responding". So
    the waiting happens on a second thread, which emits the "done" signal with
    the function's result when it finishes. Qt delivers that signal back on
    the main thread, the only place where it's safe to touch the UI.
    """

    done = Signal(object)

    def __init__(self, work, parent):
        super().__init__(parent)
        self.work = work

    def run(self):
        """Called by Qt on the second thread after start()."""
        try:
            result = self.work()
        except Exception:
            logger.exception("Background task failed")
            result = None
        self.done.emit(result)


class MainWindow(QMainWindow):
    """Main application window."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"SearchGlossary v{APP_VERSION}")
        self.setMinimumSize(800, 600)

        self.glossary_manager = GlossaryManager()
        self.update_manager = UpdateManager(APP_VERSION)

        is_dark = is_dark_theme(QApplication.instance())
        self.init_ui(is_dark)
        self.apply_theme(is_dark)
        self.load_all_glossaries()

        # Wait 2 seconds so the window is up before any update prompt appears.
        QTimer.singleShot(2000, self.check_for_updates)

    # ------------------------------------------------------------------
    # Building the window
    # ------------------------------------------------------------------

    def init_ui(self, is_dark):
        """Create the widgets and lay them out from top to bottom."""
        # Input text area
        self.input_text = FormattedTextEdit()
        self.input_text.setPlaceholderText("ここに原文テキストを貼り付けてください...")

        # Language dropdown and search button, side by side
        self.language_combo = QComboBox()
        for label, code, _ in LANGUAGES:
            self.language_combo.addItem(label, code)
        self.language_combo.setMinimumContentsLength(10)
        self.language_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.language_combo.currentIndexChanged.connect(self.change_language)

        find_terms_btn = QPushButton("用語を検索")
        find_terms_btn.clicked.connect(self.find_terms)

        search_row = QHBoxLayout()
        search_row.addWidget(QLabel("言語:"))
        search_row.addWidget(self.language_combo)
        search_row.addStretch()
        search_row.addWidget(find_terms_btn)

        # Results table
        self.results_table = QTableWidget()
        self.results_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.results_table.setEditTriggers(QTableWidget.NoEditTriggers)   # read-only
        self.results_table.setAlternatingRowColors(True)
        self.results_table.itemDoubleClicked.connect(self.copy_cell)
        self.show_results([])

        # Theme switch, bottom right
        theme_switch = QCheckBox("ナイトモード")
        theme_switch.setChecked(is_dark)
        theme_switch.toggled.connect(self.apply_theme)

        theme_row = QHBoxLayout()
        theme_row.addStretch()
        theme_row.addWidget(theme_switch)

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.addWidget(QLabel("入力テキスト:"))
        main_layout.addWidget(self.input_text)
        main_layout.addLayout(search_row)
        main_layout.addWidget(QLabel("検索結果:"))
        main_layout.addWidget(self.results_table)
        main_layout.addLayout(theme_row)

        self.create_menus()

    def create_menus(self):
        """Create application menus."""
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction("&Open Text File...").triggered.connect(self.open_text_file)
        file_menu.addSeparator()
        file_menu.addAction("&Exit").triggered.connect(self.close)

        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction("&About").triggered.connect(self.show_about_dialog)

    def apply_theme(self, is_dark):
        """Switch between the light and dark themes."""
        self.setStyleSheet(DARK_STYLESHEET if is_dark else LIGHT_STYLESHEET)
        self.input_text.set_dark_mode(is_dark)

    # ------------------------------------------------------------------
    # Glossaries and searching
    # ------------------------------------------------------------------

    def load_all_glossaries(self):
        """Load the newest available copy of each language glossary."""
        # The user data dir goes first so that a downloaded update wins a
        # version tie against the bundled copy.
        candidate_dirs = [user_data_dir() / "glossaries", bundled_glossaries_dir()]

        loaded_any = False
        for _, code, filename in LANGUAGES:
            path, _ = self.glossary_manager.choose_glossary_file(filename, candidate_dirs)
            if path and self.glossary_manager.load_glossary(path, code):
                loaded_any = True

        self.statusBar().showMessage(
            "準備完了" if loaded_any else "辞書が見つかりませんでした"
        )

    def change_language(self):
        """Switch to the glossary for the language chosen in the dropdown."""
        self.glossary_manager.set_current_language(self.language_combo.currentData())
        glossary = self.glossary_manager.current
        self.statusBar().showMessage(
            f"{self.language_combo.currentText()}: "
            f"v{glossary['version']}（{glossary['info']['total_terms']}語）"
        )

    def find_terms(self):
        """Find glossary terms in the input text and list them."""
        text = self.input_text.toPlainText()
        if not text:
            self.statusBar().showMessage("検索するテキストを貼り付けてください。")
            return

        matches = self.glossary_manager.find_terms_in_text(text)
        self.show_results(matches)
        self.statusBar().showMessage(f"{len(matches)} 個の単語が検出されました。")

    def show_results(self, matches):
        """Fill the table: one row per match, one column per CSV column."""
        # No header means no glossary is loaded, so show the basic three.
        columns = self.glossary_manager.current["header"] or list(COLUMN_LABELS)

        table = self.results_table
        table.setRowCount(len(matches))
        table.setColumnCount(len(columns))
        table.setHorizontalHeaderLabels(
            [COLUMN_LABELS.get(name.lower(), name) for name in columns]
        )
        for row, match in enumerate(matches):
            for col, name in enumerate(columns):
                table.setItem(row, col, QTableWidgetItem(match[name]))

        # Fit each column to its contents; the last one takes the leftover width.
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(len(columns) - 1, QHeaderView.Stretch)

    def copy_cell(self, item):
        """Copy a double-clicked cell to the clipboard."""
        QApplication.clipboard().setText(item.text())
        self.statusBar().showMessage(f"クリップボードに保存しました： {item.text()}", 3000)

    # ------------------------------------------------------------------
    # Menu actions
    # ------------------------------------------------------------------

    def open_text_file(self):
        """Open a text file and load its contents into the input text area."""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Open Text File", "", "Text Files (*.txt);;All Files (*)"
        )
        if not file_path:
            return   # the user pressed Cancel

        try:
            text = Path(file_path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            QMessageBox.critical(self, "エラー", f"ファイルが開けませんでした： {e}")
            return

        self.input_text.setPlainText(text)
        self.statusBar().showMessage(f"読み込んだファイル： {file_path}")

    def show_about_dialog(self):
        """Show the about dialog."""
        QMessageBox.about(
            self,
            "SearchGlossaryについて",
            "<h2>SearchGlossary</h2>"
            f"<p>Version {APP_VERSION}</p>"
            "<p>特定の和訳が登録された業界用語をテキストから検索するツールです。</p>"
            "<p>© 2025 Kohei Takara</p>"
        )

    # ------------------------------------------------------------------
    # Updates
    #
    # Each step starts the next one:
    #   check_for_updates -> (background) -> on_updates_checked
    #   -> the user says yes -> (background) -> on_csvs_downloaded
    # ------------------------------------------------------------------

    def run_in_background(self, work, on_done):
        """Run work() on a second thread, then call on_done(result) here."""
        task = BackgroundTask(work, parent=self)
        task.done.connect(on_done)
        task.start()

    def closeEvent(self, event):
        """Let any background task finish before the app exits."""
        # Qt crashes if a thread is destroyed while still running. Hiding the
        # window first means the user doesn't see the wait.
        self.hide()
        for task in self.findChildren(BackgroundTask):
            task.wait()
        super().closeEvent(event)

    def check_for_updates(self):
        """Ask GitHub about updates. Runs once, shortly after startup."""
        versions_in_use = {
            filename: self.glossary_manager.glossaries[code]["version"]
            for _, code, filename in LANGUAGES
        }
        self.run_in_background(
            lambda: self.update_manager.check_for_updates(versions_in_use),
            self.on_updates_checked,
        )

    def on_updates_checked(self, result):
        """
        Offer whatever updates were found, the app first.

        Someone who turns down the app update is still offered glossaries.
        Someone who accepts it isn't: they're off to download the new app,
        which does its own glossary check when it starts.
        """
        if result is None or not self.isVisible():
            return   # the check failed, or the window was closed meanwhile
        app_update, csv_updates = result
        if app_update and self.prompt_app_update(app_update):
            return
        if csv_updates:
            self.prompt_csv_update(csv_updates)

    def prompt_app_update(self, app_update):
        """
        Offer to open the download page for a new version of the app.

        Returns True if the user said yes.
        """
        reply = QMessageBox.question(
            self,
            "アプリのアップデート",
            f"新しいバージョン（v{app_update['version']}）があります。\n"
            f"現在のバージョン: v{APP_VERSION}\n\n"
            "ダウンロードページを開きますか？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes
        )
        if reply == QMessageBox.Yes:
            # Automatic install isn't built yet (goal #4), so send the
            # tester to the GitHub release page in their web browser,
            # where the zip for their OS is waiting.
            QDesktopServices.openUrl(QUrl(app_update["url"]))
            return True
        return False

    def prompt_csv_update(self, csv_updates):
        """Offer to download newer glossaries."""
        reply = QMessageBox.question(
            self,
            "辞書のアップデート",
            "辞書のアップデートがあります。今すぐ辞書をアップデートしますか？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes
        )
        if reply == QMessageBox.Yes:
            self.statusBar().showMessage("辞書をアップデート中...")
            self.run_in_background(
                lambda: self.update_manager.download_csv_updates(csv_updates),
                self.on_csvs_downloaded,
            )

    def on_csvs_downloaded(self, updated_files):
        """Switch to the newly downloaded glossaries."""
        if not self.isVisible():
            return   # the window was closed meanwhile
        self.load_all_glossaries()
        if updated_files:
            QMessageBox.information(
                self,
                "アップデート完了",
                "辞書のアップデートが完了しました。\n"
                f"更新されたファイル: {', '.join(updated_files)}"
            )
        else:
            QMessageBox.warning(self, "エラー", "辞書のアップデートに失敗しました。")


def main():
    """Application entry point."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
