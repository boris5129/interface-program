"""실제 DB(src/store)를 읽는 DataSource. 수신/파싱은 개발 스레드의 receiver가 담당하고, UI는 읽기 + 전송 요청만 한다."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import yaml

from ..store.store import Store
from ..uplink import Dispatcher, NullUplink, Uplink
from .auth import UserStore
from .data import (SEND_EXCLUDED, SEND_FAILED, SEND_HOLD, SEND_PENDING, SEND_REVIEW, SEND_SENT, CodeMap,
                   DeviceStatus, ResultRow)

STATUS_KO = {"pending": SEND_PENDING, "sent": SEND_SENT, "failed": SEND_FAILED,
             "review": SEND_REVIEW, "hold": SEND_HOLD, "excluded": SEND_EXCLUDED}


def _dt(s: str | None) -> datetime:
    """result_at은 장비가 준 문자열(ASTM: 20261221102900 등). 해석 못 하면 현재 시각 대신 최소값."""
    for fmt in ("%Y%m%d%H%M%S", "%Y%m%d%H%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s or "", fmt)
        except ValueError:
            pass
    return datetime.min


def _state_ko(state: str, detail: str | None) -> str:
    if state == "connected":
        return "연결됨"
    if state == "reconnecting":
        return "재연결 중"
    # disconnected: TCP 서버가 접속을 기다리는 중이면 정상 대기, 그 외는 끊김
    return "대기" if (detail or "") == "listening" else "끊김"


class SqliteSource:
    def __init__(self, store: Store, config_path: str | Path = "config/devices.yaml", uplink: Uplink | None = None):
        self.store = store
        self.config_path = Path(config_path)
        self.uplink = uplink or NullUplink()
        self.dispatcher = Dispatcher(store, self.uplink)
        self.users = UserStore(store.db)
        self.actor = ""
        store.db.execute("CREATE TABLE IF NOT EXISTS result_actor(result_id INTEGER PRIMARY KEY, approved_by TEXT, sent_by TEXT)")
        self._auto: dict[str, bool] = {}  # device_id -> 자동 전송 여부 (기본 자동)

    # --- 조회 ---
    def results(self) -> list[ResultRow]:
        q = """SELECT r.id, r.device_id, r.specimen_id, r.patient_id,
                      COALESCE((SELECT p.name FROM patient p WHERE p.message_id=r.message_id
                                AND p.patient_id=r.patient_id LIMIT 1), ''),
                      r.test_code, r.value, r.unit, r.reference_range, r.flag, r.result_at, r.upload_status,
                      r.result_type, r.flags, r.converted_value, r.converted_unit, r.hospital_code, r.lot_no, r.qc_level,
                      COALESCE(a.approved_by,''), COALESCE(a.sent_by,'')
               FROM result r LEFT JOIN result_actor a ON a.result_id=r.id ORDER BY r.id DESC"""
        return [ResultRow(id=x[0], device_id=x[1], specimen_id=x[2], patient_id=x[3], patient_name=x[4],
                          test_code=x[5], value=x[6] or "", unit=x[7] or "", reference_range=x[8] or "",
                          flag=x[9] or "N", result_at=_dt(x[10]), send_status=STATUS_KO.get(x[11], x[11]),
                          result_type=x[12] or "patient", flags=x[13] or "", converted_value=x[14] or "",
                          converted_unit=x[15] or "", hospital_code=x[16] or "", lot_no=x[17] or "",
                          qc_level=x[18] or "", approved_by=x[19], sent_by=x[20])
                for x in self.store.db.execute(q)]

    def _device_cfgs(self) -> list[dict]:
        if not self.config_path.exists():
            return []
        return (yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}).get("devices", [])

    def devices(self) -> list[DeviceStatus]:
        out = []
        for d in self._device_cfgs():
            t = d.get("transport", {})
            port = t.get("port") if t.get("type") == "serial" else f"TCP :{t.get('port', '')}"
            row = self.store.db.execute("SELECT MAX(received_at) FROM message WHERE device_id=?", (d["id"],)).fetchone()
            last = datetime.fromisoformat(row[0]) if row and row[0] else None
            st = self.store.db.execute(
                "SELECT state, detail, last_message_at FROM device_status WHERE device_id=?", (d["id"],)).fetchone()
            state = "대기"  # receiver가 아직 상태를 기록하지 않은 장비
            if st:
                state = _state_ko(st[0], st[1])
                if st[2]:
                    last = datetime.fromisoformat(st[2])
            out.append(DeviceStatus(d["id"], d.get("name", d["id"]), str(port), state, last,
                                    self._auto.get(d["id"], d.get("uplink_mode", "auto") == "auto")))
        return out

    def _mark(self, col: str, ids: list[int], who: str) -> None:
        for i in ids:
            self.store.db.execute(f"INSERT INTO result_actor(result_id,{col}) VALUES(?,?) "
                                  f"ON CONFLICT(result_id) DO UPDATE SET {col}=excluded.{col}", (i, who))
        self.store.db.commit()

    def approve(self, ids: list[int]) -> int:
        if not ids:
            return 0
        review = [r[0] for r in self.store.db.execute(
            f"SELECT id FROM result WHERE upload_status='review' AND id IN ({','.join('?' * len(ids))})", ids)]
        n = self.store.approve_results(ids)
        self._mark("approved_by", review, self.actor)
        return n

    def match_patient(self, ids: list[int], patient_id: str, name: str) -> int:
        return self.store.match_patient(ids, patient_id, name) if ids else 0

    def code_maps(self) -> list[CodeMap]:
        q = "SELECT device_id, device_code, hospital_code, unit_factor, hospital_unit FROM test_code_map ORDER BY hospital_code IS NOT NULL, device_id, device_code"
        return [CodeMap(a, b, c or "", 1.0 if f is None else f, u or "") for a, b, c, f, u in self.store.db.execute(q)]

    def set_hospital_code(self, device_id, device_code, hospital_code, unit_factor, hospital_unit) -> None:
        self.store.set_hospital_code(device_id, device_code, hospital_code, unit_factor, hospital_unit or None)

    # --- 전송 ---
    def set_auto_send(self, device_id: str, auto: bool) -> None:
        self._auto[device_id] = auto

    def send(self, ids: list[int], by: str | None = None) -> None:
        """수동 전송/재전송. 재시도 한도를 넘긴 실패 건도 운영자 요청이면 다시 시도한다."""
        if not ids or isinstance(self.uplink, NullUplink):
            return  # EMR 연동 전: 결과는 '전송 대기'로 남긴다
        self.store.db.executemany("UPDATE result SET attempts=0 WHERE id=? AND upload_status='failed'",
                                  [(i,) for i in ids])
        self.store.db.commit()
        self._run(ids, by or self.actor)

    def _run(self, ids: list[int], who: str) -> None:
        before = {r[0] for r in self.store.db.execute(
            f"SELECT id FROM result WHERE upload_status='sent' AND id IN ({','.join('?' * len(ids))})", ids)}
        self.dispatcher.run_once(ids)
        sent = [r[0] for r in self.store.db.execute(
            f"SELECT id FROM result WHERE upload_status='sent' AND id IN ({','.join('?' * len(ids))})", ids)]
        self._mark("sent_by", [i for i in sent if i not in before], who)

    def tick(self) -> None:
        if isinstance(self.uplink, NullUplink):
            return
        auto = [d.device_id for d in self.devices() if d.auto_send]
        if not auto:
            return
        marks = ",".join("?" * len(auto))
        ids = [r[0] for r in self.store.db.execute(
            f"SELECT id FROM result WHERE upload_status='pending' AND device_id IN ({marks})", auto)]
        if ids:
            self._run(ids, "자동")
