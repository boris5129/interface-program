from PySide6.QtCore import QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import QColor, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QPushButton, QTableView, QTabWidget, QVBoxLayout, QWidget)

from .auth import User
from .data import (SEND_EXCLUDED, SEND_FAILED, SEND_HOLD, SEND_PENDING, SEND_REVIEW, TYPE_KO, CodeMap, DataSource,
                   ResultRow)
from .export import HEADERS, export_results, row_values

STATE_COLOR = {"연결됨": "#27ae60", "끊김": "#c0392b", "대기": "#7f8c8d", "재연결 중": "#e67e22"}


class ResultsProxy(QSortFilterProxyModel):
    """장비 필터 + 텍스트 검색을 함께 적용."""
    device = ""
    rtype = "환자"  # 종류 열(12) 필터. 빈 값이면 전체

    def filterAcceptsRow(self, row, parent):
        if self.device and self.sourceModel().index(row, 3, parent).data() != self.device:
            return False
        if self.rtype and self.sourceModel().index(row, 12, parent).data() != self.rtype:
            return False
        return super().filterAcceptsRow(row, parent)


class ResultsTab(QWidget):
    def __init__(self, src: DataSource):
        super().__init__()
        self.src = src
        self.model = QStandardItemModel(0, len(HEADERS))
        self.model.setHorizontalHeaderLabels(HEADERS)
        self.proxy = ResultsProxy()
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        self.dev_filter = QComboBox()
        self.type_filter = QComboBox()
        self.type_filter.addItems(["환자 결과", "QC", "보정", "전체"])
        self.type_filter.currentIndexChanged.connect(self._apply_device)
        self.search = QLineEdit(placeholderText="검색 (검체번호, 환자, 검사항목...)")
        self.search.textChanged.connect(self.proxy.setFilterFixedString)
        self.search.textChanged.connect(lambda _: self._update_status())
        self.dev_filter.currentIndexChanged.connect(self._apply_device)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        approve_btn = QPushButton("경고 결과 승인")
        approve_btn.setToolTip("장비 경고 플래그가 붙어 '확인 대기'인 결과를 확인하고 전송 대기로 넘깁니다")
        approve_btn.clicked.connect(self.approve_selected)
        match_btn = QPushButton("환자 매칭")
        match_btn.setToolTip("환자번호 없이 들어온 '매칭 대기' 결과에 환자를 지정합니다")
        match_btn.clicked.connect(self.match_selected)
        send_btn = QPushButton("선택 결과 전송")
        send_btn.clicked.connect(self.send_selected)
        xl_btn = QPushButton("엑셀 내보내기")
        xl_btn.clicked.connect(self.export_excel)
        self.status = QLabel()
        top = QHBoxLayout()
        for w in (QLabel("장비"), self.dev_filter, self.type_filter, self.search, match_btn, approve_btn, send_btn, xl_btn):
            top.addWidget(w)
        top.setStretch(3, 1)
        self.setToolTip('자동: 수신 즉시 병원 EMR로 전송 / 수동: "선택 결과 전송"으로 직접 전송')
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table)
        lay.addWidget(self.status)
        self.reload()

    def reload(self):
        rows = self.src.results()
        self.rows = {r.id: r for r in rows}
        self.model.setRowCount(0)
        devs = sorted({r.device_id for r in rows})
        cur = self.dev_filter.currentText()
        self.dev_filter.blockSignals(True)
        self.dev_filter.clear()
        self.dev_filter.addItems(["전체"] + devs)
        self.dev_filter.setCurrentText(cur if cur in devs else "전체")
        self.dev_filter.blockSignals(False)
        for r in rows:
            vals = row_values(r)
            items = [QStandardItem(v) for v in vals]
            items[0].setData(r.id, Qt.ItemDataRole.UserRole)
            if r.flag in ("H", "L"):
                for i in (5, 8):
                    items[i].setForeground(QColor("#c0392b" if r.flag == "H" else "#2980b9"))
            if r.send_status in (SEND_REVIEW, SEND_HOLD, SEND_FAILED):
                items[10].setForeground(QColor("#e67e22" if r.send_status != SEND_FAILED else "#c0392b"))
            if r.flags:
                items[13].setForeground(QColor("#e67e22"))
            if r.send_status == SEND_EXCLUDED:
                for it in items:
                    it.setForeground(QColor("#7f8c8d"))
            self.model.appendRow(items)
        self.table.resizeColumnsToContents()
        self.table.sortByColumn(9, Qt.SortOrder.DescendingOrder)
        self._apply_device()

    def _apply_device(self):
        dev = self.dev_filter.currentText()
        self.proxy.device = "" if dev in ("", "전체") else dev
        self.proxy.rtype = {"환자 결과": "환자", "QC": "QC", "보정": "보정"}.get(self.type_filter.currentText(), "")
        self.proxy.invalidateFilter()
        self._update_status()

    def _visible(self) -> list[ResultRow]:
        out = []
        for pr in range(self.proxy.rowCount()):
            out.append(self.rows[self.proxy.index(pr, 0).data(Qt.ItemDataRole.UserRole)])
        return out

    def _update_status(self):
        v = self._visible()
        pend = sum(r.send_status == SEND_PENDING for r in v)
        review = sum(r.send_status == SEND_REVIEW for r in v)
        hold = sum(r.send_status == SEND_HOLD for r in v)
        fail = sum(r.send_status == SEND_FAILED for r in v)
        manual = sum(not d.auto_send for d in self.src.devices())
        self.status.setText(f"표시 {len(v)}건 / 전송 대기 {pend}건 / 전송 실패 {fail}건 / 확인 대기 {review}건 / 매칭 대기 {hold}건 (수동 전송 장비 {manual}대)")

    def refresh(self):
        self.src.tick()
        self.reload()

    def _selected_ids(self) -> list[int]:
        return [self.proxy.index(i.row(), 0).data(Qt.ItemDataRole.UserRole)
                for i in self.table.selectionModel().selectedRows()]

    def match_selected(self):
        ids = [i for i in self._selected_ids() if self.rows[i].send_status == SEND_HOLD]
        if not ids:
            QMessageBox.information(self, "환자 매칭", "'매칭 대기' 결과를 선택하세요.")
            return
        dlg = PatientDialog(len(ids), self)
        if dlg.exec():
            self.src.match_patient(ids, dlg.pid.text().strip(), dlg.name.text().strip())
            self.refresh()

    def approve_selected(self):
        ids = [i for i in self._selected_ids() if self.rows[i].send_status == SEND_REVIEW]
        if not ids:
            QMessageBox.information(self, "경고 결과 승인", "'확인 대기' 결과를 선택하세요.")
            return
        self.src.approve(ids)
        self.refresh()

    def send_selected(self):
        ids = self._selected_ids()
        if not ids:
            QMessageBox.information(self, "결과 전송", "전송할 결과를 선택하세요.")
            return
        self.src.send(ids)  # 실패 건 재전송 포함. TODO: 병원 DB Uplink 계층 연결 (대상 미정)
        self.reload()

    def export_excel(self):
        path, _ = QFileDialog.getSaveFileName(self, "엑셀 저장", "results.xlsx", "Excel (*.xlsx)")
        if path:
            export_results(self._visible(), path)
            QMessageBox.information(self, "엑셀 내보내기", f"{len(self._visible())}건 저장했습니다.")


class DevicesTab(QWidget):
    def __init__(self, src: DataSource):
        super().__init__()
        self.src = src
        self.table = QTableView()
        self.model = QStandardItemModel(0, 6)
        self.model.setHorizontalHeaderLabels(["장비", "이름", "포트", "상태", "마지막 수신", "전송 방식"])
        self.table.setSortingEnabled(True)
        self.table.doubleClicked.connect(self._toggle_mode)
        self.table.setModel(self.model)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        QVBoxLayout(self).addWidget(self.table)
        self.reload()

    def reload(self):
        self.model.setRowCount(0)
        for d in self.src.devices():
            last = d.last_received.strftime("%Y-%m-%d %H:%M") if d.last_received else "-"
            items = [QStandardItem(v) for v in (d.device_id, d.name, d.port, d.state, last,
                                                "자동" if d.auto_send else "수동")]
            items[3].setForeground(QColor(STATE_COLOR.get(d.state, "#000")))
            self.model.appendRow(items)


    def _toggle_mode(self, index):
        """전송 방식 칸을 더블클릭하면 해당 장비의 자동/수동 전환."""
        if index.column() != 5:
            return
        dev_id = self.model.item(index.row(), 0).text()
        d = next(d for d in self.src.devices() if d.device_id == dev_id)
        self.src.set_auto_send(dev_id, not d.auto_send)
        self.reload()


class PatientDialog(QDialog):
    def __init__(self, n: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"환자 매칭 ({n}건)")
        self.pid = QLineEdit()
        self.name = QLineEdit()
        form = QFormLayout(self)
        form.addRow("환자번호", self.pid)
        form.addRow("환자명", self.name)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _ok(self):
        if not self.pid.text().strip():
            QMessageBox.warning(self, "환자 매칭", "환자번호를 입력하세요.")
            return
        self.accept()


class MappingDialog(QDialog):
    def __init__(self, m: CodeMap, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"검사코드 매핑 - {m.device_id} / {m.device_code}")
        self.code = QLineEdit(m.hospital_code)
        self.unit = QLineEdit(m.hospital_unit)
        self.factor = QDoubleSpinBox()
        self.factor.setDecimals(6)
        self.factor.setRange(0.000001, 1_000_000)
        self.factor.setValue(m.unit_factor or 1.0)
        form = QFormLayout(self)
        form.addRow("병원 검사코드", self.code)
        form.addRow("병원 단위", self.unit)
        form.addRow("단위 변환 배수", self.factor)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _ok(self):
        if not self.code.text().strip():
            QMessageBox.warning(self, "검사코드 매핑", "병원 검사코드를 입력하세요.")
            return
        self.accept()


class MappingTab(QWidget):
    """장비 검사코드 -> 병원 검사코드 매핑 (관리자). 미매핑 코드는 맨 위에 주황색으로 표시. 더블클릭으로 편집."""
    HEAD = ["장비", "장비 코드", "병원 코드", "병원 단위", "변환 배수"]

    def __init__(self, src: DataSource):
        super().__init__()
        self.src = src
        self.maps: list[CodeMap] = []
        self.model = QStandardItemModel(0, len(self.HEAD))
        self.model.setHorizontalHeaderLabels(self.HEAD)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(lambda idx: self.edit_row(idx.row()))
        self.info = QLabel()
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("장비에서 처음 들어온 검사코드는 병원 코드가 비어 있습니다. 더블클릭해 병원 코드와 단위 변환을 입력하세요."))
        lay.addWidget(self.table)
        lay.addWidget(self.info)
        self.reload()

    def reload(self):
        self.maps = self.src.code_maps()
        self.model.setRowCount(0)
        for m in self.maps:
            items = [QStandardItem(v) for v in (m.device_id, m.device_code, m.hospital_code or "(미매핑)",
                                                m.hospital_unit, f"{m.unit_factor:g}")]
            if not m.hospital_code:
                for it in items:
                    it.setForeground(QColor("#e67e22"))
            self.model.appendRow(items)
        self.info.setText(f"미매핑 {sum(not m.hospital_code for m in self.maps)}건 / 전체 {len(self.maps)}건")

    def edit_row(self, row: int):
        m = self.maps[row]
        dlg = MappingDialog(m, self)
        if dlg.exec():
            self.src.set_hospital_code(m.device_id, m.device_code, dlg.code.text().strip(),
                                       dlg.factor.value(), dlg.unit.text().strip())
            self.reload()


class MainWindow(QMainWindow):
    def __init__(self, user: User, src: DataSource):
        super().__init__()
        self.setWindowTitle(f"장비연동 프로그램 - {user.username} ({'관리자' if user.is_admin else '검사자'})")
        self.resize(1100, 650)
        self.tabs = QTabWidget()
        self.results_tab = ResultsTab(src)
        self.devices_tab = DevicesTab(src)
        self.tabs.addTab(self.results_tab, "수신 결과")
        self.tabs.addTab(self.devices_tab, "장비 상태")
        self.mapping_tab = MappingTab(src)
        if user.is_admin:  # 코드 매핑은 관리자만
            self.tabs.addTab(self.mapping_tab, "검사코드 매핑")
        self.setCentralWidget(self.tabs)
        self.timer = QTimer(self)  # 장비 상태 주기 갱신
        self.timer.timeout.connect(self.devices_tab.reload)
        self.timer.timeout.connect(self.results_tab.refresh)
        self.timer.timeout.connect(self.mapping_tab.reload)
        self.timer.start(5000)
