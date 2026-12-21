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
        await asyncio.sleep(0.5)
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
