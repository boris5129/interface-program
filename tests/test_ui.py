import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from openpyxl import load_workbook
from PySide6.QtWidgets import QApplication

from src.ui.auth import authenticate
from src.ui.data import SEND_SENT, FakeDataSource
from src.ui.export import HEADERS, export_results
from src.ui.main_window import MainWindow


def test_auth():
    assert authenticate("admin", "admin1234").is_admin
    assert not authenticate("tech", "tech1234").is_admin
    assert authenticate("tech", "wrong") is None
    assert authenticate("nobody", "x") is None


def test_export(tmp_path):
    rows = FakeDataSource(10).results()
    p = tmp_path / "r.xlsx"
    export_results(rows, str(p))
    ws = load_workbook(p).active
    assert [c.value for c in ws[1]] == HEADERS
    assert ws.max_row == 11


def test_window_filter_and_send():
    app = QApplication.instance() or QApplication([])
    src = FakeDataSource(30)
    win = MainWindow(authenticate("tech", "tech1234"), src)
    tab = win.results_tab
    assert len(tab._visible()) == 30
    tab.dev_filter.setCurrentText("hema01")
    assert all(r.device_id == "hema01" for r in tab._visible())
    tab.dev_filter.setCurrentText("전체")
    tab.search.setText("GLU")
    assert tab._visible() and all(r.test_code == "GLU" for r in tab._visible())
    tab.search.setText("")
    tab.table.selectRow(0)
    sid = tab.proxy.index(0, 0).data(256)
    src.send([sid])
    tab.reload()
    assert tab.rows[sid].send_status == SEND_SENT


def test_auto_and_manual_send():
    from src.ui.data import SEND_PENDING
    app = QApplication.instance() or QApplication([])
    src = FakeDataSource(30)
    win = MainWindow(authenticate("tech", "tech1234"), src)
    tab = win.results_tab
    tab.mode.setCurrentIndex(1)  # 수동
    assert not src.auto_send
    src._rows[0].send_status = SEND_PENDING
    tab.refresh()
    assert src._rows[0].send_status == SEND_PENDING
    tab.mode.setCurrentIndex(0)  # 자동
    assert all(r.send_status == SEND_SENT for r in src.results())
