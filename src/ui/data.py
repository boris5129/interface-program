"""UI가 읽는 데이터 계층. 지금은 가짜 데이터, 개발 스레드의 Store가 확정되면 SqliteSource로 교체한다."""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

SEND_PENDING, SEND_SENT, SEND_FAILED = "전송 대기", "전송 완료", "전송 실패"


@dataclass
class ResultRow:
    """5.5장 Result + Patient + 전송상태."""
    id: int
    device_id: str
    specimen_id: str
    patient_id: str
    patient_name: str
    test_code: str
    value: str
    unit: str
    reference_range: str
    flag: str  # H / L / N
    result_at: datetime
    send_status: str = SEND_PENDING


@dataclass
class DeviceStatus:
    device_id: str
    name: str
    port: str
    state: str  # 연결됨 / 끊김 / 대기
    last_received: datetime | None
    auto_send: bool = True  # 문서의 uplink_mode: auto | manual (장비별)


class DataSource(Protocol):
    def results(self) -> list[ResultRow]: ...
    def devices(self) -> list[DeviceStatus]: ...
    def send(self, ids: list[int]) -> None: ...
    def set_auto_send(self, device_id: str, auto: bool) -> None: ...
    def tick(self) -> None: ...  # 새 결과 수신/자동 전송 처리


class FakeDataSource:
    TESTS = [("GLU", "mg/dL", 70, 110), ("HGB", "g/dL", 12.0, 16.0), ("WBC", "10^3/uL", 4.0, 10.0),
             ("PLT", "10^3/uL", 150, 400), ("CRP", "mg/L", 0, 5)]
    NAMES = ["홍길동", "김민수", "이영희", "박지훈", "최서연", "정우성"]

    def __init__(self, n: int = 60, seed: int = 1):
        rnd = random.Random(seed)
        now = datetime.now().replace(second=0, microsecond=0)
        self._rows: list[ResultRow] = []
        for i in range(n):
            code, unit, lo, hi = rnd.choice(self.TESTS)
            v = round(rnd.uniform(lo * 0.7, hi * 1.3), 1)
            flag = "L" if v < lo else "H" if v > hi else "N"
            self._rows.append(ResultRow(
                i + 1, rnd.choice(["hema01", "chem01"]), f"SPC{1000 + i // 3:04d}",
                f"PID{rnd.randint(10000, 10005)}", rnd.choice(self.NAMES), code, str(v), unit,
                f"{lo}-{hi}", flag, now - timedelta(minutes=7 * (n - i)),
                rnd.choice([SEND_PENDING, SEND_PENDING, SEND_SENT])))
        self._devs = [
            DeviceStatus("hema01", "혈액분석기 1호기", "COM3", "연결됨", now - timedelta(minutes=3)),
            DeviceStatus("chem01", "생화학분석기", "COM4", "끊김", now - timedelta(hours=2)),
            DeviceStatus("monitor01", "ICU 환자 모니터", "TCP :5000", "대기", None)]

    def results(self): return list(self._rows)
    def devices(self): return list(self._devs)

    def send(self, ids):
        for r in self._rows:
            if r.id in ids:
                r.send_status = SEND_SENT

    def set_auto_send(self, device_id, auto):
        for d in self._devs:
            if d.device_id == device_id:
                d.auto_send = auto

    def tick(self):
        """자동 장비의 전송 대기 건을 EMR로 보낸 것으로 처리 (실제 Uplink 연결 전 가짜 동작)."""
        auto = {d.device_id for d in self._devs if d.auto_send}
        self.send([r.id for r in self._rows if r.send_status == SEND_PENDING and r.device_id in auto])
