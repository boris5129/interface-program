from PySide6.QtCore import QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import QColor, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QPushButton, QTableView, QTabWidget, QVBoxLayout, QWidget)

from .auth import User
from .data import SEND_FAILED, SEND_PENDING, DataSource, ResultRow
from .export import HEADERS, export_results

STATE_COLOR = {"연결됨": "#27ae60", "끊김": "#c0392b", "대기": "#7f8c8d", "재연결 중": "#e67e22"}


class ResultsProxy(QSortFilterProxyModel):
    """장비 필터 + 텍스트 검색을 함께 적용."""
    device = ""

    def filterAcceptsRow(self, row, parent):
        if self.device and self.sourceModel().index(row, 3, parent).data() != self.device:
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
        send_btn = QPushButton("선택 결과 전송")
        send_btn.clicked.connect(self.send_selected)
        xl_btn = QPushButton("엑셀 내보내기")
        xl_btn.clicked.connect(self.export_excel)
        self.status = QLabel()
        top = QHBoxLayout()
        for w in (QLabel("장비"), self.dev_filter, self.search, send_btn, xl_btn):
            top.addWidget(w)
        top.setStretch(2, 1)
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
            vals = [r.specimen_id, r.patient_id, r.patient_name, r.device_id, r.test_code, r.value, r.unit,
                    r.reference_range, r.flag, r.result_at.strftime("%Y-%m-%d %H:%M"), r.send_status]
            items = [QStandardItem(v) for v in vals]
            items[0].setData(r.id, Qt.ItemDataRole.UserRole)
            if r.flag in "HL":
                for i in (5, 8):
                    items[i].setForeground(QColor("#c0392b" if r.flag == "H" else "#2980b9"))
            self.model.appendRow(items)
        self.table.resizeColumnsToContents()
        self.table.sortByColumn(9, Qt.SortOrder.DescendingOrder)
        self._apply_device()

    def _apply_device(self):
        dev = self.dev_filter.currentText()
        self.proxy.device = "" if dev in ("", "전체") else dev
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
        fail = sum(r.send_status == SEND_FAILED for r in v)
        manual = sum(not d.auto_send for d in self.src.devices())
        self.status.setText(f"표시 {len(v)}건 / 전송 대기 {pend}건 / 전송 실패 {fail}건 (수동 전송 장비 {manual}대)")

    def refresh(self):
        self.src.tick()
        self.reload()

    def send_selected(self):
        ids = [self.proxy.index(i.row(), 0).data(Qt.ItemDataRole.UserRole)
               for i in self.table.selectionModel().selectedRows()]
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
        self.setCentralWidget(self.tabs)
        self.timer = QTimer(self)  # 장비 상태 주기 갱신
        self.timer.timeout.connect(self.devices_tab.reload)
        self.timer.timeout.connect(self.results_tab.refresh)
        self.timer.start(5000)
