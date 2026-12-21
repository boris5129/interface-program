"""실행: python -m src.ui.app    (실제 DB) / python -m src.ui.app --fake (가짜 데이터)"""
import sys

from PySide6.QtWidgets import QApplication

from .data import FakeDataSource
from .login import LoginDialog
from .main_window import MainWindow


def make_source(argv: list[str]):
    """--fake: 가짜 데이터, 기본: logs/results.db + config/devices.yaml"""
    if "--fake" in argv:
        return FakeDataSource()
    from ..store.store import Store
    from .sqlite_source import SqliteSource
    return SqliteSource(Store())


def main() -> int:
    app = QApplication(sys.argv)
    src = make_source(sys.argv)
    while True:  # 로그아웃하면 로그인 창으로 돌아온다
        dlg = LoginDialog(src.users)
        if not dlg.exec():
            return 0
        win = MainWindow(dlg.user, src)
        win.show()
        app.exec()
        if not win.logout_requested:
            return 0


if __name__ == "__main__":
    sys.exit(main())
