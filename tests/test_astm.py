import asyncio
from src.protocol.astm import AstmReceiver, build_frames, checksum, verify_frame, ENQ, EOT, ACK, NAK, split_records
from src.parser.astm_parser import parse_astm
from src.simulator.astm_sender import SAMPLE, send_records
from src.receiver import run_tcp_server
from src.store.store import Store


def test_checksum_and_frame_roundtrip():
    f = build_frames(["H|\\^&|||Analyzer"])[0]
    ok, text, last = verify_frame(f)
    assert ok and last and text == b"H|\\^&|||Analyzer\r"
    assert checksum(b"1H|\\^&|||Analyzer\r\x03") == f[-4:-2]


def test_bad_checksum_gets_nak_then_retry_ok():
    rx = AstmReceiver()
    assert rx.feed(ENQ) == ACK
    frames = build_frames(SAMPLE)
    f = frames[0]
    bad = f[:-4] + b"00" + f[-2:]
    assert rx.feed(bad) == NAK
    for fr in frames:
        assert rx.feed(fr) == ACK
    rx.feed(EOT)
    assert len(rx.messages) == 1


def test_multiframe_and_six_naks_abort():
    long = [f"C|{i}|" + "x" * 100 for i in range(6)]
    frames = build_frames(["H|\\^&"] + long)
    assert len(frames) > 1
    rx = AstmReceiver(); rx.feed(ENQ)
    for f in frames:
        assert rx.feed(f) == ACK
    assert len(rx.messages) == 1
    rx2 = AstmReceiver(); rx2.feed(ENQ)
    bad = frames[0][:-4] + b"00" + frames[0][-2:]
    for _ in range(6):
        rx2.feed(bad)
    assert rx2.aborted


def test_parse_sample():
    m = parse_astm(SAMPLE)
    assert m.patient.patient_id == "PID12345" and m.patient.sex == "M"
    assert [(r.test_code, r.value, r.unit, r.flag) for r in m.results] == [
        ("GLU", "105", "mg/dL", "N"), ("HGB", "13.5", "g/dL", "N")]
    assert m.orders[0].ordered_tests == ["GLU", "HGB"]


def test_tcp_end_to_end_with_dedup_and_nak(tmp_path):
    async def run():
        store = Store(tmp_path, tmp_path / "t.db")
        srv = await run_tcp_server("127.0.0.1", 0, "sim01", store)
        port = srv.sockets[0].getsockname()[1]
        naks = await send_records("127.0.0.1", port, corrupt_first=True)
        await send_records("127.0.0.1", port)  # resend same results
        await asyncio.sleep(0.2)
        srv.close()
        return store, naks
    store, naks = asyncio.run(run())
    assert naks == 1
    assert store.db.execute("SELECT COUNT(*) FROM message WHERE status='parsed'").fetchone()[0] == 2
    assert store.db.execute("SELECT COUNT(*) FROM result").fetchone()[0] == 2  # dedup
    assert list(tmp_path.glob("sim01_*.log"))


def test_unknown_parser_and_registry():
    from src.parser.registry import get_parser, register
    import pytest
    with pytest.raises(KeyError):
        get_parser("nope")

    @register("t_dev")
    def p(records):
        return parse_astm(records)
    assert get_parser("t_dev") is p


def test_main_starts_from_config(tmp_path):
    from src.main import start
    cfg = tmp_path / "d.yaml"
    cfg.write_text("devices:\n  - id: a\n    transport: {type: tcp_server, host: 127.0.0.1, port: 0}\n    parser: astm_generic\n")

    async def run():
        hs = await start(str(cfg), Store(tmp_path, tmp_path / "t.db"))
        hs[0].close()
        return len(hs)
    assert asyncio.run(run()) == 1


def test_serial_receive_with_fake_port(tmp_path, monkeypatch):
    """Fake pyserial port: feeds ENQ+frames+EOT, records our replies, then raises like an unplugged USB."""
    import serial
    from src.receiver import run_serial
    from src.protocol.astm import build_frames, ENQ, EOT
    sent = [ENQ] + build_frames(SAMPLE) + [EOT]
    opens = []

    class FakePort:
        def __init__(self, *a, **k):
            opens.append(a)
            self.q, self.written = list(sent) if len(opens) == 1 else [], bytearray()

        def read(self, n):
            if self.q:
                return self.q.pop(0)
            if len(opens) == 1:
                raise serial.SerialException("device removed")
            return b""

        def write(self, d): self.written += d
        def close(self): pass

    monkeypatch.setattr(serial, "Serial", FakePort)

    async def run():
        store = Store(tmp_path, tmp_path / "t.db")
        task = asyncio.create_task(run_serial({"port": "COMX"}, "ser01", store, "astm_generic", retry_s=0.05))
        for _ in range(100):  # wait for the reopen instead of a fixed sleep (slow CI runners)
            if len(opens) >= 2 and store.db.execute("SELECT COUNT(*) FROM result").fetchone()[0] == 2:
                break
            await asyncio.sleep(0.1)
        task.cancel()
        return store
    store = asyncio.run(run())
    assert len(opens) >= 2  # reopened after the 'unplug'
    assert store.db.execute("SELECT COUNT(*) FROM result").fetchone()[0] == 2


def test_device_status_tcp_and_serial(tmp_path):
    async def run():
        store = Store(tmp_path, tmp_path / "t.db")
        srv = await run_tcp_server("127.0.0.1", 0, "sim01", store)
        st = lambda: store.db.execute("SELECT state,last_message_at FROM device_status WHERE device_id='sim01'").fetchone()
        assert st()[0] == "disconnected"
        port = srv.sockets[0].getsockname()[1]
        r, w = await asyncio.open_connection("127.0.0.1", port)
        await asyncio.sleep(0.1)
        mid_state = st()[0]
        w.close()
        await asyncio.sleep(0.2)
        srv.close()
        return mid_state, st()
    mid, end = asyncio.run(run())
    assert mid == "connected" and end[0] == "disconnected"


QC_SAMPLE = [
    "H|\\^&|||Chem^1.0",
    "O|1|QC0001||^^^GLU|R||||||Q",
    "R|1|^^^GLU|98|mg/dL|90-110|N||F||op1||20261221090000|SN123",
    "L|1|N",
]
NOPID_SAMPLE = ["H|\\^&", "P|1", "O|1|S9||^^^GLU", "R|1|^^^GLU|90|mg/dL|70-110|N||F", "L|1|N"]


def test_chemistry_qc_excluded_unmatched_held_and_code_map(tmp_path):
    from src.uplink import Dispatcher
    s = Store(tmp_path, tmp_path / "t.db")
    qc = parse_astm(QC_SAMPLE)
    assert qc.results[0].result_type == "qc" and qc.results[0].operator_id == "op1"
    s.save_parsed(s.save_raw("c", b"1"), "c", qc)
    s.save_parsed(s.save_raw("c", b"2"), "c", parse_astm(NOPID_SAMPLE))
    s.save_parsed(s.save_raw("c", b"3"), "c", parse_astm(SAMPLE))
    st = dict(s.db.execute("SELECT specimen_id||test_code, upload_status FROM result").fetchall())
    assert st["QC0001GLU"] == "excluded" and st["S9GLU"] == "hold" and st["SPC0001GLU"] == "pending"
    sent = []
    class U:
        def send(self, rs): sent.extend(rs); return True
    Dispatcher(s, U()).run_once()
    assert {r.specimen_id for r in sent} == {"SPC0001"}  # only matched patient results
    unmapped = [r[0] for r in s.db.execute("SELECT device_code FROM test_code_map WHERE hospital_code IS NULL")]
    assert set(unmapped) == {"GLU", "HGB"}
    assert s.set_hospital_code("c", "GLU", "L3010") == 3
    assert s.db.execute("SELECT DISTINCT hospital_code FROM result WHERE test_code='GLU'").fetchone()[0] == "L3010"


def test_migration_adds_columns_to_old_db(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE result(id INTEGER PRIMARY KEY, message_id INTEGER, device_id TEXT, patient_id TEXT, "
              "specimen_id TEXT, test_code TEXT, value TEXT, unit TEXT, reference_range TEXT, flag TEXT, "
              "result_at TEXT, upload_status TEXT DEFAULT 'pending')")
    c.commit(); c.close()
    s = Store(tmp_path, db)
    cols = {r[1] for r in s.db.execute("PRAGMA table_info(result)")}
    assert {"result_type", "attempts", "hospital_code"} <= cols


FLAG_SAMPLE = ["H|\\^&", "P|1||P1||Kim", "O|1|S5||^^^GLU", "R|1|^^^GLU|5.5|mmol/L|3.9-6.1|N|DIL", "L|1|N"]


def test_flagged_hold_approve_and_unit_conversion(tmp_path):
    from src.uplink import Dispatcher
    s = Store(tmp_path, tmp_path / "t.db")
    s.register_device("c", "chem", "chemistry", hold_flagged=True)
    s.set_hospital_code("c", "GLU", "L3010", unit_factor=18.016, hospital_unit="mg/dL")
    m = parse_astm(FLAG_SAMPLE)
    assert m.results[0].flags == ["DIL"]
    s.save_parsed(s.save_raw("c", b"1"), "c", m)
    sent = []
    class U:
        def send(self, rs): sent.extend(rs); return True
    d = Dispatcher(s, U())
    assert d.run_once() == {"sent": 0, "failed": 0}  # held for review
    rid = s.db.execute("SELECT id FROM result").fetchone()[0]
    assert s.db.execute("SELECT upload_status FROM result").fetchone()[0] == "review"
    assert s.approve_results([rid]) == 1
    assert d.run_once()["sent"] == 1
    r = sent[0]
    assert (r.test_code, r.value, r.unit) == ("L3010", "99.088", "mg/dL")  # 5.5 * 18.016
    assert s.db.execute("SELECT value, unit FROM result").fetchone() == ("5.5", "mmol/L")  # raw kept


def test_convert_passthrough_and_backfill(tmp_path):
    from src.store.store import convert_value
    assert convert_value("<5", "mg/dL", 2.0, "x") == ("<5", "x")
    assert convert_value("10", "a", 1.0, None) == ("10", "a")
    s = Store(tmp_path, tmp_path / "t.db")
    s.save_parsed(s.save_raw("c", b"1"), "c", parse_astm(FLAG_SAMPLE))
    assert s.set_hospital_code("c", "GLU", "L3010", 2.0, "u") == 1
    assert s.db.execute("SELECT converted_value, converted_unit FROM result").fetchone() == ("11", "u")


def test_match_patient_releases_hold(tmp_path):
    from src.uplink import Dispatcher
    s = Store(tmp_path, tmp_path / "t.db")
    s.register_device("c", "chem", "chemistry", hold_flagged=True)
    s.save_parsed(s.save_raw("c", b"1"), "c", parse_astm(NOPID_SAMPLE))
    s.save_parsed(s.save_raw("c", b"2"), "c", parse_astm(FLAG_SAMPLE))  # matched already
    ids = [r[0] for r in s.db.execute("SELECT id FROM result WHERE upload_status='hold'")]
    assert len(ids) == 1
    assert s.match_patient(ids, "") == 0
    assert s.match_patient(ids, "P777", "Lee") == 1
    assert s.match_patient(ids, "P888") == 0  # no longer on hold
    row = s.db.execute("SELECT patient_id, patient_matched, upload_status FROM result WHERE id=?", ids).fetchone()
    assert row == ("P777", 1, "pending")
    assert s.db.execute("SELECT name FROM patient WHERE patient_id='P777'").fetchone()[0] == "Lee"
    # flagged result on a hold_flagged device goes to review instead of pending
    s.save_parsed(s.save_raw("c", b"3"), "c", parse_astm(["H|\\^&", "O|1|S7||^^^GLU", "R|1|^^^GLU|5|u|1-9|N|DIL", "L|1|N"]))
    rid = s.db.execute("SELECT id FROM result WHERE specimen_id='S7'").fetchone()[0]
    assert s.match_patient([rid], "P1") == 1
    assert s.db.execute("SELECT upload_status FROM result WHERE id=?", (rid,)).fetchone()[0] == "review"
