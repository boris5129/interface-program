"""실행: python -m src.ui.app  (가짜 데이터 모드)"""
import sys

from PySide6.QtWidgets import QApplication

from .data import FakeDataSource
from .login import LoginDialog
from .main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    dlg = LoginDialog()
    if not dlg.exec():
        return 0
    win = MainWindow(dlg.user, FakeDataSource())
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
