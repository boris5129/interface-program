from __future__ import annotations
import sqlite3
from datetime import datetime
from pathlib import Path
from ..models import ParsedMessage, Result


class Store:
    """Raw log file first, then SQLite. Raw data is saved before any parsing."""

    def __init__(self, log_dir: str | Path = "logs", db_path: str | Path = "logs/results.db"):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(db_path), check_same_thread=False)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS message(id INTEGER PRIMARY KEY, device_id TEXT, received_at TEXT,
            raw BLOB, status TEXT, error TEXT);
        CREATE TABLE IF NOT EXISTS device_status(device_id TEXT PRIMARY KEY, state TEXT, detail TEXT,
            updated_at TEXT, last_message_at TEXT);
        CREATE TABLE IF NOT EXISTS patient(id INTEGER PRIMARY KEY, message_id INTEGER, patient_id TEXT,
            name TEXT, birth_date TEXT, sex TEXT);
        CREATE TABLE IF NOT EXISTS result(id INTEGER PRIMARY KEY, message_id INTEGER, device_id TEXT,
            patient_id TEXT, specimen_id TEXT, test_code TEXT, value TEXT, unit TEXT, reference_range TEXT,
            flag TEXT, result_at TEXT, upload_status TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0,
            UNIQUE(device_id, specimen_id, test_code, result_at));
        """)

    def save_raw(self, device_id: str, raw: bytes, status: str = "received") -> int:
        now = datetime.now()
        with open(self.log_dir / f"{device_id}_{now:%Y%m%d}.log", "ab") as fh:
            fh.write(f"# {now.isoformat()} {status}\n".encode() + raw + b"\n")
        cur = self.db.execute("INSERT INTO message(device_id,received_at,raw,status) VALUES(?,?,?,?)",
                              (device_id, now.isoformat(), raw, status))
        self.db.execute(
            "INSERT INTO device_status(device_id,state,detail,updated_at,last_message_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(device_id) DO UPDATE SET last_message_at=excluded.last_message_at",
            (device_id, "disconnected", "", now.isoformat(), now.isoformat()))
        self.db.commit()
        return cur.lastrowid

    def set_status(self, message_id: int, status: str, error: str = "") -> None:
        self.db.execute("UPDATE message SET status=?, error=? WHERE id=?", (status, error, message_id))
        self.db.commit()

    def save_parsed(self, message_id: int, device_id: str, msg: ParsedMessage) -> int:
        """Returns number of new results (duplicates are ignored)."""
        pid = msg.patient.patient_id if msg.patient else ""
        if msg.patient:
            p = msg.patient
            self.db.execute("INSERT INTO patient(message_id,patient_id,name,birth_date,sex) VALUES(?,?,?,?,?)",
                            (message_id, p.patient_id, p.name, p.birth_date, p.sex))
        new = 0
        for r in msg.results:
            cur = self.db.execute(
                "INSERT OR IGNORE INTO result(message_id,device_id,patient_id,specimen_id,test_code,value,unit,"
                "reference_range,flag,result_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (message_id, device_id, pid, r.specimen_id, r.test_code, r.value, r.unit,
                 r.reference_range, r.flag, r.result_at))
            new += cur.rowcount
        self.db.commit()
        return new

    def pending_results(self, ids: list[int] | None = None, max_attempts: int = 5) -> list[tuple[int, Result]]:
        q = ("SELECT id,specimen_id,test_code,value,unit,reference_range,flag,result_at "
             "FROM result WHERE upload_status IN ('pending','failed') AND attempts < ?")
        args: list = [max_attempts]
        if ids is not None:
            q += f" AND id IN ({','.join('?' * len(ids))})"
            args += ids
        return [(r[0], Result(*r[1:])) for r in self.db.execute(q + " ORDER BY id", args)]

    def mark_upload(self, result_id: int, ok: bool) -> None:
        self.db.execute("UPDATE result SET upload_status=?, attempts=attempts+1 WHERE id=?",
                        ("sent" if ok else "failed", result_id))
        self.db.commit()

    def set_device_state(self, device_id: str, state: str, detail: str = "") -> None:
        """state: connected / disconnected / reconnecting. UI reads the device_status table."""
        self.db.execute(
            "INSERT INTO device_status(device_id,state,detail,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(device_id) DO UPDATE SET state=excluded.state, detail=excluded.detail, "
            "updated_at=excluded.updated_at", (device_id, state, detail, datetime.now().isoformat()))
        self.db.commit()
