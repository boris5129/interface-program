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


def test_per_device_mode_and_many_devices():
    from src.ui.data import SEND_PENDING, DeviceStatus
    app = QApplication.instance() or QApplication([])
    src = FakeDataSource(30)
    src.set_auto_send("hema01", False)
    for r in src._rows:
        r.send_status = SEND_PENDING
    for i in range(40):  # 장비가 계속 추가되어도 화면이 따라가는지
        src._devs.append(DeviceStatus(f"dev{i:02d}", f"장비{i}", f"COM{10 + i}", "대기", None))
    win = MainWindow(authenticate("admin", "admin1234"), src)
    win.results_tab.refresh()
    for r in src.results():
        assert (r.send_status == SEND_SENT) == (r.device_id != "hema01")
    assert win.devices_tab.model.rowCount() == 43
    win.devices_tab._toggle_mode(win.devices_tab.model.index(0, 5))
    assert src.devices()[0].auto_send is True
