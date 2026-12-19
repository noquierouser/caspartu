"""Headless screenshot of the window to review the top bar. Usage: shot.py output.png"""
import os
import sys

os.environ["CASPARTU_LANG"] = "en"
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from caspartu import window as window_module
from caspartu.app import build_profile

app = QApplication(sys.argv)
profile = build_profile(app, private=True)
win = window_module.MainWindow(profile)
win.resize(1100, 200)
win.restore_tabs([
    {"url": "https://www.canva.com/design/DAFrM7qUnpo/z/edit", "title": "Untitled design - Instagram Post"},
    {"url": "https://www.canva.com/design/DAHXPnY4EzU/z/edit", "title": "Town hall presentation 2026 with a very long title"},
])
win.tabs.setCurrentIndex(1)
new = win._add_tab("editor", background=True)
new.page().tab_label.set_loading(True)
win.show()


def shoot():
    win.grab().save(sys.argv[1])
    print("grips", [(g.geometry().x(), g.geometry().y(), g.width(), g.height()) for g in win.grips][:4])
    print("tabbar", win.tabs.bar.geometry(), "plus", win.plus_button.geometry())
    print("left", win.left_corner.geometry(), "menu", win.menu_button.geometry(), "right", win.right_corner.geometry(), flush=True)
    sys.stdout.flush()
    os._exit(0)


QTimer.singleShot(2500, shoot)
app.exec()
