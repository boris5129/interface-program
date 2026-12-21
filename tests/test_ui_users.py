import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sqlite3

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from src.models import ParsedMessage, Patient, Result
from src.store.store import Store
from src.ui.auth import UserError, UserStore
from src.ui.main_window import MainWindow
from src.ui.sqlite_source import SqliteSource


class OkUplink:
    def send(self, results):
        return True


def _users():
    return UserStore(sqlite3.connect(":memory:"))


def test_default_admin_must_change_and_hash_only():
    u = _users()
    adm = u.authenticate("admin", "admin1234")
    assert adm and adm.is_admin and adm.must_change
    assert "admin1234" not in str(u.db.execute("SELECT * FROM app_user").fetchall())  # 평문 저장 안 함
    with pytest.raises(UserError):
        u.change_password("admin", "wrong", "newpass1")
    u.change_password("admin", "admin1234", "newpass1")
    assert u.authenticate("admin", "admin1234") is None
    assert not u.authenticate("admin", "newpass1").must_change


def test_add_delete_reset():
    u = _users()
    u.add_user("kim", "김검사", "temp1234", "tech")
    kim = u.authenticate("kim", "temp1234")
    assert kim and not kim.is_admin and kim.must_change
    with pytest.raises(UserError):
        u.add_user("kim", "", "xxxxxx")  # 중복
    with pytest.raises(UserError):
        u.add_user("lee", "", "123")  # 짧은 비밀번호
    u.reset_password("kim", "reset123")
    assert u.authenticate("kim", "reset123").must_change
    u.delete_user("kim", "admin")
    assert u.authenticate("kim", "reset123") is None
    with pytest.raises(UserError):
        u.add_user("kim", "", "xxxxxx")  # 삭제한 아이디도 재사용 불가(이력 보존)
    with pytest.raises(UserError):
        u.delete_user("admin", "admin")  # 본인/마지막 관리자


def _src(tmp_path, n=4):
    st = Store(tmp_path / "logs", tmp_path / "r.db")
    mid = st.save_raw("sim01", b"raw")
    st.save_parsed(mid, "sim01", ParsedMessage(Patient("P1", "홍길동"), results=[
        Result("S1", f"T{i}", "1", "u", "", "N", "20261221100000") for i in range(n)]
        + [Result("Q", "T0", "1", "u", "", "N", "20261221100000", result_type="qc"),
           Result("S2", "T0", "1", "u", "", "N", "20261221100000", patient_matched=False)]))
    cfg = tmp_path / "d.yaml"
    cfg.write_text("devices:\n  - id: sim01\n    transport: {type: tcp_server, port: 5000}\n", encoding="utf-8")
    return SqliteSource(st, cfg, OkUplink())


def test_checkbox_batch_send_records_actor(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    src = _src(tmp_path)
    src.set_auto_send("sim01", False)
    src.users.add_user("kim", "김검사", "temp1234", "tech")
    win = MainWindow(src.users.authenticate("kim", "temp1234"), src)
    tab = win.results_tab
    tab.type_filter.setCurrentText("전체")
    tab.check_visible(unsent_only=False)  # QC, 매칭 대기 포함 전부 체크
    assert len(tab.checked) == 6
    tab.send_selected()
    rows = src.results()
    sent = [r for r in rows if r.send_status == "전송 완료"]
    assert len(sent) == 4 and {r.sent_by for r in sent} == {"kim"}  # QC·매칭 대기는 제외
    assert {r.send_status for r in rows if r.id not in {s.id for s in sent}} == {"매칭 대기", "전송 제외"}
    assert any(h[1] == "kim" and h[2] == "전송" for h in src.users.history())
    # 엑셀에도 같은 열
    from src.ui.export import HEADERS, row_values
    assert HEADERS[-2:] == ["승인자", "전송자"] and row_values(sent[0])[-1] == "kim"


def test_auto_send_marks_auto_and_check_survives_refresh(tmp_path):
    QApplication.instance() or QApplication([])
    src = _src(tmp_path)  # 자동 전송 기본
    win = MainWindow(src.users.authenticate("admin", "admin1234"), src)
    tab = win.results_tab
    tab.refresh()
    assert {r.sent_by for r in src.results() if r.send_status == "전송 완료"} == {"자동"}
    first = next(iter(tab.rows))
    tab.checked = {first}
    tab.refresh()
    assert tab.checked == {first}


def test_logout_flag_and_tabs(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    src = _src(tmp_path)
    src.users.add_user("kim", "", "temp1234", "tech")
    assert MainWindow(src.users.authenticate("kim", "temp1234"), src).tabs.count() == 2
    win = MainWindow(src.users.authenticate("admin", "admin1234"), src)
    win.logout()
    assert win.logout_requested and src.actor == ""
    assert src.users.history()[0][2] == "로그아웃"
