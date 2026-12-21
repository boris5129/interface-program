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
