from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from .data import TYPE_KO, ResultRow

HEADERS = ["검체번호", "환자번호", "환자명", "장비", "검사항목", "결과", "단위", "참고치", "플래그", "결과시각", "전송상태", "환산값", "종류", "경고", "승인자", "전송자"]


def row_values(r: ResultRow) -> list[str]:
    conv = f"{r.converted_value} {r.converted_unit}".strip()
    return [r.specimen_id, r.patient_id, r.patient_name, r.device_id, r.test_code, r.value, r.unit,
            r.reference_range, r.flag, r.result_at.strftime("%Y-%m-%d %H:%M") if r.result_at.year > 1 else "",
            r.send_status, conv, TYPE_KO.get(r.result_type, r.result_type), r.flags,
            r.approved_by, r.sent_by]


def export_results(rows: list[ResultRow], path: str) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "결과"
    ws.append(HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDEBF7")
    for r in rows:
        ws.append(row_values(r))
    ws.freeze_panes = "A2"
    for i, w in enumerate([12, 12, 10, 10, 10, 8, 10, 12, 8, 17, 10, 14, 8, 14, 10, 10], 1):
        ws.column_dimensions[chr(64 + i)].width = w
    wb.save(path)
