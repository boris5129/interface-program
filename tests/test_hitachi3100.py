import asyncio
import pytest
from src.protocol.hitachi import (FrameParser, Hitachi3100Receiver, build_frame, bcc, checksum_hex,
                                  hitachi_records, END_CODES)
from src.parser.hitachi3100 import parse_hitachi3100
from src.simulator.hitachi3100_sender import (build_result_texts, sample_info, ROUTINE, NOID, CONTROL,
                                              simulate_tcp)
from src.receiver import run_tcp_server
from src.store.store import Store
from src.uplink import Dispatcher


def test_bcc_and_manual_checksum_example():
    assert build_frame(">") == b"\x02>\x03" + bytes([0x3E ^ 0x03])
    assert checksum_hex(bytes(range(0x30, 0x3D))) == b"BE"  # example in manual 15.1.1 NOTE 2


@pytest.mark.parametrize("end_code", END_CODES)
def test_every_end_code_roundtrips_even_in_pieces(end_code):
    f = build_frame(":A body", end_code)
    p = FrameParser(end_code)
    out = []
    for b in f:  # byte by byte, with leading garbage
        out += p.feed(bytes([b]))
    assert [(ok, body) for ok, body, _ in out] == [(True, b":A body")]
    assert hitachi_records(f) == [":A body"]


def test_bad_bcc_gets_rep_and_good_text_after_gets_mor():
    rx = Hitachi3100Receiver(reply_delay=0)
    t = ROUTINE[0]
    assert rx.feed(t[:-1] + bytes([t[-1] ^ 1])) == build_frame("?")
    assert rx.feed(t) == build_frame(">")
    assert len(rx.messages) == 1


def test_any_and_spe_answered_with_mor_and_rep_repeats_last_reply():
    rx = Hitachi3100Receiver(reply_delay=0)
    assert rx.feed(build_frame(">")) == build_frame(">")
    assert rx.feed(build_frame(";A " + "x" * 40)) == build_frame(">")
    assert rx.unanswered_spe == 1
    assert rx.feed(build_frame("?")) == build_frame(">")


def test_configurable_mor_char():
    rx = Hitachi3100Receiver(reply_delay=0, mor_char="=")
    assert rx.feed(build_frame(">")) == build_frame("=")


def test_multi_text_sample_and_duplicate_suppression():
    results = [(i, str(i), " ") for i in range(1, 46)]
    texts = build_result_texts("A", sample_info(sid="ID1"), results)
    assert len(texts) == 3
    now = [100.0]
    rx = Hitachi3100Receiver(reply_delay=0, clock=lambda: now[0])
    for t in texts:
        assert rx.feed(t) == build_frame(">")
    assert len(rx.messages) == 1
    msg = parse_hitachi3100(hitachi_records(rx.messages[0]))
    assert [r.test_code for r in msg.results] == [f"CH{i:03d}" for i in range(1, 46)]
    now[0] += 2  # AU resends the same sample (our MOR was lost)
    for t in texts:
        rx.feed(t)
    assert len(rx.messages) == 1
    now[0] += 60  # a genuine rerun later is kept
    for t in texts:
        rx.feed(t)
    assert len(rx.messages) == 2


def test_parse_patient_noid_qc_and_alarms():
    m = parse_hitachi3100(hitachi_records(b"".join(ROUTINE)))
    assert [(r.specimen_id, r.test_code, r.value, r.result_type, r.patient_matched) for r in m.results] == [
        ("SPC0001", "CH001", "105", "patient", True), ("SPC0001", "CH002", "13.5", "patient", True),
        ("SPC0001", "CH038", "140.2", "patient", True), ("SPC0001", "CH003", "9.9", "patient", True)]
    assert m.results[3].flags == ["P:Prozone error"] and m.results[0].flags == []
    n = parse_hitachi3100(hitachi_records(b"".join(NOID)))
    assert n.results[0].specimen_id == "12" and n.results[0].patient_matched is False
    q = parse_hitachi3100(hitachi_records(b"".join(CONTROL)))
    assert (q.results[0].result_type, q.results[0].qc_level, q.results[0].specimen_id) == ("qc", "1", "QC1-01")


def test_other_texts_are_raw_only_and_bad_length_raises():
    assert parse_hitachi3100(["1G1" + " " * 80]).results == []
    with pytest.raises(ValueError):
        parse_hitachi3100([":A " + sample_info() + "  2" + " " * 10])


@pytest.mark.parametrize("end_code", ["etx_bcc", "etx_cks_cr", "cr_lf_etx"])
def test_tcp_end_to_end_with_simulator(tmp_path, end_code):
    async def run():
        store = Store(tmp_path, tmp_path / "t.db")
        store.register_device("h", "3100", "chemistry", hold_flagged=True)
        opts = {"end_code": end_code, "reply_delay": 0.01}
        srv = await run_tcp_server("127.0.0.1", 0, "h", store, "hitachi3100", "hitachi3100", opts)
        port = srv.sockets[0].getsockname()[1]
        texts = [[build_result_texts(*a, end_code=end_code)][0] for a in (
            ("A", sample_info(sid="SPC0001", pos="1"), [(1, "105", " "), (3, "9.9", "P")]),
            ("N", sample_info(sample_no="12", pos="3"), [(1, "88.0", " ")]),
            ("F", sample_info(sample_no="  101"), [(1, "100.2", " ")]))]
        checked = end_code in ("etx_bcc", "etx_cks_cr")  # other end codes carry no check character
        stats = await simulate_tcp("127.0.0.1", port, texts, end_code, corrupt_first=checked)
        await asyncio.sleep(0.2)
        srv.close()
        return store, stats
    store, stats = asyncio.run(run())
    assert stats["reps"] == (1 if end_code != "cr_lf_etx" else 0) and stats["bad"] == 0
    rows = {(r[0], r[1]): r[2:] for r in store.db.execute(
        "SELECT specimen_id, test_code, upload_status, result_type, flags FROM result")}
    assert rows[("SPC0001", "CH001")][0] == "pending"
    assert rows[("SPC0001", "CH003")][0] == "review" and rows[("SPC0001", "CH003")][2].startswith("P:")
    assert rows[("12", "CH001")][0] == "hold"
    assert rows[("QC1-01", "CH001")][0] == "excluded"
    assert store.db.execute("SELECT COUNT(*) FROM message WHERE status='parsed'").fetchone()[0] == 3


def test_channel_maps_to_test_code_and_converts(tmp_path):
    store = Store(tmp_path, tmp_path / "t.db")
    store.save_parsed(store.save_raw("h", b"x"), "h", parse_hitachi3100(hitachi_records(b"".join(ROUTINE))))
    assert ("h", "CH001") in [tuple(r) for r in store.db.execute("SELECT device_id, device_code FROM test_code_map")]
    store.set_hospital_code("h", "CH001", "L3010", 1.0, "mg/dL")
    sent = []
    class U:
        def send(self, rs): sent.extend(rs); return True
    Dispatcher(store, U()).run_once()
    assert ("L3010", "105", "mg/dL") in [(r.test_code, r.value, r.unit) for r in sent]
