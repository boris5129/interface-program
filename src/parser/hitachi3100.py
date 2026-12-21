"""Parser for Hitachi 3100 result texts. One record per text: frame char + Fu(2) + sample info(37)
+ channel count(3) + 10 chars per channel (channel no 3, value 6, data alarm 1).
Only patient (A/D/N/Q, lower-case batch variants) and control/QC (F) results are parsed; calibration (G/H),
absorbance (I/K/M/S) and other texts are kept as raw only (empty ParsedMessage)."""
from __future__ import annotations
from datetime import datetime
from ..models import ParsedMessage, Result
from .registry import register

ALARM_NAMES = {
    "A": "ADC abnormal", "Q": "Cell blank abnormal", "V": "Sample short", "T": "Reagent short",
    "Z": "Absorbance over", "P": "Prozone error", "I": "Abs. limit over at all points",
    "J": "Abs. limit over at 2nd and subsequent points", "K": "Abs. limit over at 3rd or 4th and subsequent points",
    "W": "Linearity abnormal at 9 points or more", "F": "Linearity abnormal at 8 points or less",
    "H": "Standard 1 absorbance abnormal", "U": "Duplicate error", "S": "Standard error",
    "Y": "Sensitivity error", "B": "Calibration error", "G": "SD error", "N": "ISE noise error",
    "L": "ISE level error", "E": "ISE slope error", "R": "ISE slope warning",
    "D": "ISE internal standard concentration abnormal", "&": "Sample value abnormal",
    "C": "Test-to-test compensation error", "M": "Test-to-test compensation disabled",
    "$": "Technical limit over (upper/lower)", "%": "Calculated test error", "O": "Overflow",
    "X": "Calculation disabled",
}
PATIENT_ID = set("ADad")      # routine / stat, ID provided
PATIENT_NOID = set("NQnq")    # routine / stat, sample-number mode
STAT = set("DQdq")
CONTROL = set("Ff")
HDR = 43  # frame(1) + Fu(2) + sample info(37) + channel count(3)


def channel_code(ch: int) -> str:
    return f"CH{ch:03d}"


@register("hitachi3100")
def parse_hitachi3100(records: list[str]) -> ParsedMessage:
    msg = ParsedMessage()
    now = datetime.now().isoformat(timespec="seconds")  # the 3100 sends no date/time with results
    for rec in records:
        if len(rec) < HDR or rec[0] not in "12:":
            raise ValueError(f"bad result text (len {len(rec)}, frame {rec[:1]!r})")
        fu = rec[1]
        if fu not in PATIENT_ID | PATIENT_NOID | CONTROL:
            continue  # calibration / absorbance / etc.: raw only
        sample_no, pos, sid = rec[3:8], rec[9:12].strip(), rec[12:25].strip()
        try:
            n = int(rec[40:43])
        except ValueError:
            raise ValueError(f"bad channel count {rec[40:43]!r}")
        data = rec[HDR:]
        if len(data) != 10 * n:
            raise ValueError(f"channel count {n} does not match data length {len(data)}")
        if fu in CONTROL:
            ctrl, seq = sample_no[2:3].strip(), sample_no[3:5].strip()
            rtype, specimen, level, matched = "qc", f"QC{ctrl}-{seq}", ctrl, True
        else:
            rtype, level = "patient", ""
            if fu in PATIENT_ID:
                specimen, matched = sid, bool(sid)   # barcode ID; no patient name/id is sent
            else:
                no = sample_no.strip()
                specimen, matched = (f"STAT{no}" if fu in STAT else no), False  # sample-number mode: match by hand
        for i in range(n):
            c = data[i * 10:(i + 1) * 10]
            if not c[:3].strip():
                continue  # blank placeholder
            ch, value, alarm = int(c[:3]), c[3:9].strip(), c[9]
            msg.results.append(Result(
                specimen_id=specimen, test_code=channel_code(ch), value=value, result_at=now,
                result_type=rtype, qc_level=level, patient_matched=matched,
                flags=[f"{alarm}:{ALARM_NAMES.get(alarm, 'unknown alarm')}"] if alarm.strip() else []))
    return msg
