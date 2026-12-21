from __future__ import annotations
import sqlite3
from datetime import datetime
from pathlib import Path
from ..models import ParsedMessage, Result


def convert_value(value: str, unit: str, factor: float | None, hospital_unit: str | None):
    """Return (converted_value, converted_unit). Non-numeric values (e.g. 'Positive', '<5') are passed through."""
    f = 1.0 if factor is None else factor
    unit_out = hospital_unit or unit
    if f == 1.0:
        return value, unit_out
    try:
        v = float(value)
    except (TypeError, ValueError):
        return value, unit_out
    return f"{v * f:.6g}", unit_out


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
        CREATE TABLE IF NOT EXISTS device(device_id TEXT PRIMARY KEY, name TEXT, category TEXT);
        CREATE TABLE IF NOT EXISTS test_code_map(device_id TEXT, device_code TEXT, hospital_code TEXT,
            unit_factor REAL DEFAULT 1.0, first_seen_at TEXT, PRIMARY KEY(device_id, device_code));
        CREATE TABLE IF NOT EXISTS patient(id INTEGER PRIMARY KEY, message_id INTEGER, patient_id TEXT,
            name TEXT, birth_date TEXT, sex TEXT);
        CREATE TABLE IF NOT EXISTS result(id INTEGER PRIMARY KEY, message_id INTEGER, device_id TEXT,
            patient_id TEXT, specimen_id TEXT, test_code TEXT, value TEXT, unit TEXT, reference_range TEXT,
            flag TEXT, result_at TEXT, upload_status TEXT DEFAULT 'pending',
            UNIQUE(device_id, specimen_id, test_code, result_at));
        """)
        self._migrate()

    # columns added after v1; ALTER so existing DBs keep working
    _RESULT_COLS = {"result_type": "TEXT DEFAULT 'patient'", "flags": "TEXT DEFAULT ''",
                    "operator_id": "TEXT DEFAULT ''", "device_serial": "TEXT DEFAULT ''",
                    "lot_no": "TEXT DEFAULT ''", "qc_level": "TEXT DEFAULT ''",
                    "patient_matched": "INTEGER DEFAULT 1", "hospital_code": "TEXT", "converted_value": "TEXT", "converted_unit": "TEXT",
                    "attempts": "INTEGER DEFAULT 0"}

    def _migrate(self) -> None:
        have = {r[1] for r in self.db.execute("PRAGMA table_info(result)")}
        for col, ddl in self._RESULT_COLS.items():
            if col not in have:
                self.db.execute(f"ALTER TABLE result ADD COLUMN {col} {ddl}")
        for tbl, col, ddl in (("device", "hold_flagged", "INTEGER DEFAULT 0"),
                              ("test_code_map", "hospital_unit", "TEXT")):
            if col not in {r[1] for r in self.db.execute(f"PRAGMA table_info({tbl})")}:
                self.db.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {ddl}")
        self.db.execute("CREATE INDEX IF NOT EXISTS ix_result_type ON result(result_type, device_id, result_at)")
        self.db.commit()

    def register_device(self, device_id: str, name: str = "", category: str = "", hold_flagged: bool = False) -> None:
        """hold_flagged: results carrying instrument warning flags wait for manual confirmation (status 'review')."""
        self.db.execute("INSERT INTO device(device_id,name,category,hold_flagged) VALUES(?,?,?,?) "
                        "ON CONFLICT(device_id) DO UPDATE SET name=excluded.name, category=excluded.category, "
                        "hold_flagged=excluded.hold_flagged", (device_id, name, category, int(hold_flagged)))
        self.db.commit()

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
        now = datetime.now().isoformat()
        for r in msg.results:
            # first time a device code is seen it is listed (hospital_code empty) for the admin to fill in
            self.db.execute("INSERT OR IGNORE INTO test_code_map(device_id,device_code,first_seen_at) VALUES(?,?,?)",
                            (device_id, r.test_code, now))
            hosp, factor, h_unit = self.db.execute(
                "SELECT hospital_code, unit_factor, hospital_unit FROM test_code_map WHERE device_id=? AND device_code=?",
                (device_id, r.test_code)).fetchone()
            conv_val, conv_unit = convert_value(r.value, r.unit, factor, h_unit) if hosp else (None, None)
            row = self.db.execute("SELECT hold_flagged FROM device WHERE device_id=?", (device_id,)).fetchone()
            hold_flagged = bool(row and row[0])
            # QC/calibration are stored but never uploaded; unmatched patients wait for manual matching
            if r.result_type != "patient":
                status = "excluded"
            elif not r.patient_matched:
                status = "hold"
            elif hold_flagged and r.flags:
                status = "review"
            else:
                status = r.upload_status
            cur = self.db.execute(
                "INSERT OR IGNORE INTO result(message_id,device_id,patient_id,specimen_id,test_code,value,unit,"
                "reference_range,flag,result_at,upload_status,result_type,flags,operator_id,device_serial,lot_no,"
                "qc_level,patient_matched,hospital_code,converted_value,converted_unit) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (message_id, device_id, pid, r.specimen_id, r.test_code, r.value, r.unit,
                 r.reference_range, r.flag, r.result_at, status, r.result_type, ",".join(r.flags),
                 r.operator_id, r.device_serial, r.lot_no, r.qc_level, int(r.patient_matched), hosp, conv_val, conv_unit))
            new += cur.rowcount
        self.db.commit()
        return new

    def pending_results(self, ids: list[int] | None = None, max_attempts: int = 5) -> list[tuple[int, Result]]:
        q = ("SELECT id,specimen_id,COALESCE(hospital_code,test_code),COALESCE(converted_value,value),"
             "COALESCE(converted_unit,unit),reference_range,flag,result_at "
             "FROM result WHERE upload_status IN ('pending','failed') AND result_type='patient' AND attempts < ?")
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

    def set_hospital_code(self, device_id: str, device_code: str, hospital_code: str, unit_factor: float = 1.0,
                          hospital_unit: str | None = None) -> int:
        """Admin fills in the mapping; back-fills stored results (code and converted value). Returns updated rows."""
        self.db.execute("INSERT INTO test_code_map(device_id,device_code,hospital_code,unit_factor,hospital_unit) "
                        "VALUES(?,?,?,?,?) ON CONFLICT(device_id,device_code) DO UPDATE SET "
                        "hospital_code=excluded.hospital_code, unit_factor=excluded.unit_factor, "
                        "hospital_unit=excluded.hospital_unit",
                        (device_id, device_code, hospital_code, unit_factor, hospital_unit))
        rows = self.db.execute("SELECT id,value,unit FROM result WHERE device_id=? AND test_code=?",
                               (device_id, device_code)).fetchall()
        for rid, val, unit in rows:
            cv, cu = convert_value(val, unit, unit_factor, hospital_unit)
            self.db.execute("UPDATE result SET hospital_code=?, converted_value=?, converted_unit=? WHERE id=?",
                            (hospital_code, cv, cu, rid))
        self.db.commit()
        return len(rows)

    def approve_results(self, ids: list[int]) -> int:
        """Operator confirmed flagged results ('review' -> 'pending'), they then follow the normal upload path."""
        cur = self.db.execute(
            f"UPDATE result SET upload_status='pending' WHERE upload_status='review' AND id IN ({','.join('?' * len(ids))})",
            ids)
        self.db.commit()
        return cur.rowcount

    def match_patient(self, result_ids: list[int], patient_id: str, name: str = "",
                      birth_date: str = "", sex: str = "") -> int:
        """Manually assign a patient to unmatched results (status 'hold').
        Sets patient_id and patient_matched=1, adds a patient row per source message (the UI joins on it),
        and releases the hold: 'pending' normally, or 'review' when the device holds flagged results and the
        result has flags. Returns the number of released results. Rows not in 'hold' are left untouched."""
        if not patient_id.strip() or not result_ids:
            return 0
        marks = ",".join("?" * len(result_ids))
        rows = self.db.execute(
            f"SELECT r.id, r.message_id, r.flags, COALESCE(d.hold_flagged,0) FROM result r "
            f"LEFT JOIN device d ON d.device_id=r.device_id "
            f"WHERE r.upload_status='hold' AND r.result_type='patient' AND r.id IN ({marks})", result_ids).fetchall()
        for mid in {r[1] for r in rows}:
            self.db.execute("INSERT INTO patient(message_id,patient_id,name,birth_date,sex) VALUES(?,?,?,?,?)",
                            (mid, patient_id, name, birth_date, sex))
        for rid, _, flags, hold_flagged in rows:
            status = "review" if (hold_flagged and flags) else "pending"
            self.db.execute("UPDATE result SET patient_id=?, patient_matched=1, upload_status=? WHERE id=?",
                            (patient_id, status, rid))
        self.db.commit()
        return len(rows)
