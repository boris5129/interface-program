from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Patient:
    patient_id: str = ""
    name: str = ""
    birth_date: str = ""
    sex: str = ""


@dataclass
class Order:
    specimen_id: str = ""
    ordered_tests: list[str] = field(default_factory=list)
    collected_at: str = ""


@dataclass
class Result:
    specimen_id: str
    test_code: str
    value: str
    unit: str = ""
    reference_range: str = ""
    flag: str = ""
    result_at: str = ""
    upload_status: str = "pending"  # pending / sent / failed
    result_type: str = "patient"  # patient / qc / calibration
    flags: list[str] = field(default_factory=list)  # instrument warning flags
    operator_id: str = ""
    device_serial: str = ""
    lot_no: str = ""
    qc_level: str = ""
    patient_matched: bool = True


@dataclass
class ParsedMessage:
    patient: Patient | None = None
    orders: list[Order] = field(default_factory=list)
    results: list[Result] = field(default_factory=list)


@dataclass
class RawMessage:
    device_id: str
    raw_bytes: bytes
    received_at: datetime = field(default_factory=datetime.now)
    status: str = "received"  # received / parsed / error / incomplete
