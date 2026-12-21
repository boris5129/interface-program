from __future__ import annotations
from ..models import Order, ParsedMessage, Patient, Result
from .registry import register


@register("astm_generic")
def parse_astm(records: list[str]) -> ParsedMessage:
    """Parse E1394 records. Delimiters are read from the H record, not hardcoded."""
    if not records or not records[0].startswith("H") or len(records[0]) < 5:
        raise ValueError("missing H record")
    fd = records[0][1]
    comp = records[0][3] if len(records[0]) > 3 else "^"
    rep = records[0][2]
    msg = ParsedMessage()
    cur_specimen, cur_type = "", "patient"
    for rec in records[1:]:
        f = rec.split(fd)
        t = f[0][:1]
        g = lambda i: f[i] if i < len(f) else ""
        if t == "P":
            msg.patient = Patient(patient_id=g(3), name=g(5).replace(comp, " ").strip(),
                                  birth_date=g(7), sex=g(8))
        elif t == "O":
            cur_specimen = g(2)
            # O.12 action code: Q = QC specimen, C = calibration (E1394)
            cur_type = {"Q": "qc", "C": "calibration"}.get(g(11).upper(), "patient")
            tests = [x.split(comp)[3] if len(x.split(comp)) > 3 else x for x in g(4).split(rep) if x]
            msg.orders.append(Order(specimen_id=cur_specimen, ordered_tests=tests, collected_at=g(6)))
        elif t == "R":
            code = g(2).split(comp)
            msg.results.append(Result(
                specimen_id=cur_specimen, test_code=code[3] if len(code) > 3 else g(2),
                value=g(3), unit=g(4), reference_range=g(5), flag=g(6),
                result_at=g(12), result_type=cur_type, operator_id=g(10), device_serial=g(13),
                flags=[x for x in g(7).split(rep) if x],
                patient_matched=bool(msg.patient and msg.patient.patient_id) or cur_type != "patient"))
        elif t == "L":
            break
    return msg
