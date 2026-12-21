import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.models import ParsedMessage, Patient, Result
from src.store.store import Store
from src.ui.sqlite_source import SqliteSource
from src.uplink import NullUplink


class OkUplink:
    def send(self, results):
        return True


def _store(tmp_path):
    st = Store(tmp_path / "logs", tmp_path / "r.db")
    mid = st.save_raw("sim01", b"raw")
    st.save_parsed(mid, "sim01", ParsedMessage(
        Patient("PID1", "홍길동", "19800101", "M"),
        results=[Result("SPC1", "GLU", "105", "mg/dL", "70-110", "N", "20261221102900"),
                 Result("SPC1", "HGB", "9.0", "g/dL", "12-16", "L", "20261221102900")]))
    return st


def _cfg(tmp_path):
    p = tmp_path / "devices.yaml"
    p.write_text("devices:\n  - id: sim01\n    name: sim\n    transport: {type: tcp_server, port: 5000}\n", encoding="utf-8")
    return p


def test_reads_results_and_devices(tmp_path):
    src = SqliteSource(_store(tmp_path), _cfg(tmp_path))
    rows = src.results()
    assert len(rows) == 2 and rows[0].patient_name == "홍길동" and rows[0].send_status == "전송 대기"
    assert rows[0].result_at.year == 2026
    d = src.devices()[0]
    assert d.device_id == "sim01" and d.last_received is not None and d.auto_send


def test_null_uplink_keeps_pending(tmp_path):
    src = SqliteSource(_store(tmp_path), _cfg(tmp_path), NullUplink())
    src.tick()
    src.send([1, 2])
    assert {r.send_status for r in src.results()} == {"전송 대기"}


def test_auto_and_manual(tmp_path):
    src = SqliteSource(_store(tmp_path), _cfg(tmp_path), OkUplink())
    src.set_auto_send("sim01", False)
    src.tick()
    assert {r.send_status for r in src.results()} == {"전송 대기"}
    src.send([1])
    assert {r.id: r.send_status for r in src.results()} == {1: "전송 완료", 2: "전송 대기"}
    src.set_auto_send("sim01", True)
    src.tick()
    assert {r.send_status for r in src.results()} == {"전송 완료"}


def test_device_state_from_device_status(tmp_path):
    st = _store(tmp_path)
    src = SqliteSource(st, _cfg(tmp_path))
    for state, detail, want in [("connected", "", "연결됨"), ("reconnecting", "COM3", "재연결 중"),
                                ("disconnected", "listening", "대기"), ("disconnected", "closed", "끊김")]:
        st.set_device_state("sim01", state, detail)
        assert src.devices()[0].state == want


def test_biochem_statuses_approve_and_mapping(tmp_path):
    from PySide6.QtWidgets import QApplication

    from src.ui.main_window import MainWindow
    from src.ui.auth import authenticate
    st = Store(tmp_path / "logs", tmp_path / "r.db")
    st.register_device("sim01", "chem", "chemistry", hold_flagged=True)
    mid = st.save_raw("sim01", b"raw")
    st.save_parsed(mid, "sim01", ParsedMessage(Patient("PID1", "홍길동"), results=[
        Result("S1", "GLU", "5.0", "mmol/L", "3.9-6.1", "N", "20261221100000", flags=["R"]),
        Result("S1", "ALT", "30", "U/L", "", "N", "20261221100000", patient_matched=False),
        Result("Q1", "GLU", "100", "mg/dL", "", "N", "20261221100000", result_type="qc", lot_no="L1", qc_level="1")]))
    src = SqliteSource(st, _cfg(tmp_path), OkUplink())
    by = {(r.specimen_id, r.test_code): r for r in src.results()}
    assert by[("S1", "GLU")].send_status == "확인 대기" and by[("S1", "GLU")].flags == "R"
    assert by[("S1", "ALT")].send_status == "매칭 대기"
    assert by[("Q1", "GLU")].send_status == "전송 제외" and by[("Q1", "GLU")].result_type == "qc"
    # 미매핑 코드 목록 -> 매핑 저장 -> 환산값 반영
    assert {m.device_code for m in src.code_maps() if not m.hospital_code} == {"GLU", "ALT"}
    src.set_hospital_code("sim01", "GLU", "L3001", 18.0, "mg/dL")
    glu = {(r.specimen_id): r for r in src.results() if r.test_code == "GLU" and r.result_type == "patient"}["S1"]
    assert (glu.hospital_code, glu.converted_value, glu.converted_unit) == ("L3001", "90", "mg/dL")
    # 승인 전에는 자동 전송되지 않고, 승인 후 전송
    src.tick()
    assert glu.send_status == "확인 대기"
    assert src.approve([glu.id]) == 1
    src.tick()
    assert {r.id: r.send_status for r in src.results()}[glu.id] == "전송 완료"
    # 환자 수동 매칭: 매칭 대기 -> 전송 대기, 이름 조회 가능
    alt = {r.test_code: r for r in src.results() if r.specimen_id == "S1"}["ALT"]
    assert src.match_patient([alt.id], "PID9", "김철수") == 1
    alt = {r.test_code: r for r in src.results() if r.specimen_id == "S1"}["ALT"]
    assert (alt.patient_id, alt.patient_name, alt.send_status) == ("PID9", "김철수", "전송 대기")
    # 화면: 종류 필터 기본 '환자', 관리자만 매핑 탭
    app = QApplication.instance() or QApplication([])
    win = MainWindow(authenticate("admin", "admin1234"), src)
    assert {r.result_type for r in win.results_tab._visible()} == {"patient"}
    win.results_tab.type_filter.setCurrentText("QC")
    assert [r.result_type for r in win.results_tab._visible()] == ["qc"]
    assert win.tabs.count() == 5  # 결과, 장비, 매핑, 사용자, 이력
    assert MainWindow(authenticate("tech", "tech1234"), src).tabs.count() == 2
