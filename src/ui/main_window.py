from PySide6.QtCore import QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import QColor, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QInputDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QPushButton, QTableView, QTabWidget, QVBoxLayout, QWidget)

from .auth import User
from .data import (SEND_EXCLUDED, SEND_FAILED, SEND_HOLD, SEND_PENDING, SEND_REVIEW, SEND_SENT, TYPE_KO, CodeMap, DataSource,
                   ResultRow)
from .auth import ROLE_KO, UserError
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
        self._loading = False
        self.checked: set[int] = set()  # 체크한 결과 id (5초 새로고침에도 유지)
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
        send_btn = QPushButton("체크한 건 전송/재전송")
        send_btn.setToolTip("체크한 결과 중 전송 대기·전송 실패 건을 보냅니다 (체크가 없으면 선택한 행)")
        send_btn.clicked.connect(self.send_selected)
        all_btn = QPushButton("전체 선택")
        all_btn.setToolTip("현재 필터에 보이는 결과를 모두 체크")
        all_btn.clicked.connect(lambda: self.check_visible(unsent_only=False))
        unsent_btn = QPushButton("미전송 선택")
        unsent_btn.setToolTip("현재 필터에서 전송 대기·실패·확인 대기 건만 체크")
        unsent_btn.clicked.connect(lambda: self.check_visible(unsent_only=True))
        none_btn = QPushButton("선택 해제")
        none_btn.clicked.connect(self.clear_checks)
        self.model.itemChanged.connect(self._item_changed)
        xl_btn = QPushButton("엑셀 내보내기")
        xl_btn.clicked.connect(self.export_excel)
        self.status = QLabel()
        top = QHBoxLayout()
        for w in (QLabel("장비"), self.dev_filter, self.type_filter, self.search, xl_btn):
            top.addWidget(w)
        top.setStretch(3, 1)
        act = QHBoxLayout()
        for w in (all_btn, unsent_btn, none_btn, match_btn, approve_btn, send_btn):
            act.addWidget(w)
        act.addStretch(1)
        self.setToolTip('자동: 수신 즉시 병원 EMR로 전송 / 수동: 체크 후 "체크한 건 전송/재전송"')
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(act)
        lay.addWidget(self.table)
        lay.addWidget(self.status)
        self.reload()

    def reload(self):
        rows = self.src.results()
        self.rows = {r.id: r for r in rows}
        self._loading = True  # 목록 채우는 동안은 체크 변경 신호 무시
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
            items[0].setCheckable(True)
            items[0].setCheckState(Qt.CheckState.Checked if r.id in self.checked else Qt.CheckState.Unchecked)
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
        self._loading = False
        self.checked &= set(self.rows)  # 사라진 결과는 체크에서 제외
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
        self.status.setText(f"표시 {len(v)}건 / 전송 대기 {pend}건 / 전송 실패 {fail}건 / 확인 대기 {review}건 / 매칭 대기 {hold}건 (수동 전송 장비 {manual}대) / 체크 {len(self.checked & {r.id for r in v})}건")

    def refresh(self):
        self.src.tick()
        self.reload()

    def _item_changed(self, item: QStandardItem):
        if item.column() == 0 and not self._loading:
            rid = item.data(Qt.ItemDataRole.UserRole)
            (self.checked.add if item.checkState() == Qt.CheckState.Checked else self.checked.discard)(rid)
            self._update_status()

    def _set_checks(self, ids: set[int]):
        self.checked = set(ids)
        self.reload()

    def check_visible(self, unsent_only: bool):
        """현재 필터에 보이는 결과를 체크. unsent_only면 전송 대기·실패·확인 대기 건만."""
        unsent = (SEND_PENDING, SEND_FAILED, SEND_REVIEW)
        vis = [r.id for r in self._visible() if not unsent_only or r.send_status in unsent]
        self._set_checks(self.checked | set(vis))

    def clear_checks(self):
        self._set_checks(set())

    def _target_ids(self) -> list[int]:
        """체크한 결과. 체크가 없으면 표에서 선택한 행."""
        vis = {r.id for r in self._visible()}  # 필터로 가려진 체크 건은 제외
        if self.checked & vis:
            return sorted(self.checked & vis)
        return [self.proxy.index(i.row(), 0).data(Qt.ItemDataRole.UserRole)
                for i in self.table.selectionModel().selectedRows()]

    def _audit(self, action: str, detail: str):
        self.src.users.log(self.src.actor or "-", action, detail)

    def match_selected(self):
        ids = [i for i in self._target_ids() if self.rows[i].send_status == SEND_HOLD]
        if not ids:
            QMessageBox.information(self, "환자 매칭", "'매칭 대기' 결과를 체크하거나 선택하세요.")
            return
        dlg = PatientDialog(len(ids), self)
        if dlg.exec():
            n = self.src.match_patient(ids, dlg.pid.text().strip(), dlg.name.text().strip())
            self._audit("환자 매칭", f"{n}건 -> {dlg.pid.text().strip()}")
            self.checked -= set(ids)
            self.refresh()

    def approve_selected(self):
        ids = [i for i in self._target_ids() if self.rows[i].send_status == SEND_REVIEW]
        if not ids:
            QMessageBox.information(self, "경고 결과 승인", "'확인 대기' 결과를 체크하거나 선택하세요.")
            return
        n = self.src.approve(ids)
        self._audit("경고 승인", f"{n}건 id={ids[:20]}")
        self.checked -= set(ids)
        self.refresh()

    def send_selected(self):
        """체크한 결과 일괄 전송/재전송. QC·매칭 대기·확인 대기는 보내지 않고 사유를 알려 준다."""
        ids = self._target_ids()
        if not ids:
            QMessageBox.information(self, "결과 전송", "전송할 결과를 체크하거나 선택하세요.")
            return
        rows = [self.rows[i] for i in ids if i in self.rows]
        ok = [r for r in rows if r.send_status in (SEND_PENDING, SEND_FAILED)]
        skip = {"QC·보정 (전송 대상 아님)": sum(r.send_status == SEND_EXCLUDED for r in rows),
                "매칭 대기 (환자 매칭 먼저)": sum(r.send_status == SEND_HOLD for r in rows),
                "확인 대기 (경고 승인 먼저)": sum(r.send_status == SEND_REVIEW for r in rows),
                "이미 전송 완료": sum(r.send_status == SEND_SENT for r in rows)}
        note = "\n".join(f"- {k}: {v}건" for k, v in skip.items() if v)
        if not ok:
            QMessageBox.information(self, "결과 전송", "보낼 수 있는 결과가 없습니다.\n" + note)
            return
        self.src.send([r.id for r in ok])
        after = {r.id: r.send_status for r in self.src.results()}
        done = sum(after.get(r.id) == SEND_SENT for r in ok)
        failed = sum(after.get(r.id) == SEND_FAILED for r in ok)
        waiting = len(ok) - done - failed
        self._audit("전송", f"요청 {len(ok)}건 성공 {done} 실패 {failed} 대기 {waiting}")
        self.checked -= {r.id for r in ok if after.get(r.id) == SEND_SENT}
        self.reload()
        msg = f"전송 요청 {len(ok)}건: 성공 {done}건, 실패 {failed}건"
        if waiting:
            msg += f", 전송 대기 유지 {waiting}건 (EMR 연동 전이면 대기로 남습니다)"
        if note:
            msg += "\n\n제외된 건:\n" + note
        QMessageBox.information(self, "결과 전송", msg)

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


class UsersTab(QWidget):
    """사용자 관리 (관리자): 검사자 계정 추가, 비밀번호 초기화, 삭제."""
    def __init__(self, users, me: str):
        super().__init__()
        self.users, self.me = users, me
        self.model = QStandardItemModel(0, 4)
        self.model.setHorizontalHeaderLabels(["아이디", "이름", "권한", "비밀번호 변경 필요"])
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        add = QPushButton("계정 추가")
        add.clicked.connect(self.add_user)
        reset = QPushButton("비밀번호 초기화")
        reset.clicked.connect(self.reset_password)
        dele = QPushButton("계정 삭제")
        dele.clicked.connect(self.delete_user)
        row = QHBoxLayout()
        for w in (add, reset, dele):
            row.addWidget(w)
        row.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addLayout(row)
        lay.addWidget(self.table)
        self.reload()

    def reload(self):
        self.model.setRowCount(0)
        for u in self.users.list_users():
            self.model.appendRow([QStandardItem(x) for x in (u.username, u.name, ROLE_KO.get(u.role, u.role),
                                                             "예" if u.must_change else "")])

    def _selected(self) -> str | None:
        rows = self.table.selectionModel().selectedRows()
        return self.model.item(rows[0].row(), 0).text() if rows else None

    def _ask(self, title: str, label: str, password=False) -> str | None:
        text, ok = QInputDialog.getText(self, title, label,
                                        QLineEdit.EchoMode.Password if password else QLineEdit.EchoMode.Normal)
        return text if ok else None

    def add_user(self):
        uid = self._ask("계정 추가", "아이디")
        if uid is None:
            return
        name = self._ask("계정 추가", "이름") or ""
        pw = self._ask("계정 추가", "초기 비밀번호 (첫 로그인 때 본인이 변경)", password=True)
        if pw is None:
            return
        role = "admin" if QMessageBox.question(self, "계정 추가", "관리자 권한으로 만들까요?\n(아니오: 검사자)") == QMessageBox.StandardButton.Yes else "tech"
        try:
            self.users.add_user(uid, name, pw, role)
        except UserError as e:
            QMessageBox.warning(self, "계정 추가", str(e))
            return
        self.users.log(self.me, "계정 추가", f"{uid} ({ROLE_KO[role]})")
        self.reload()

    def reset_password(self):
        uid = self._selected()
        if not uid:
            QMessageBox.information(self, "비밀번호 초기화", "계정을 선택하세요.")
            return
        pw = self._ask("비밀번호 초기화", f"{uid}의 임시 비밀번호", password=True)
        if pw is None:
            return
        try:
            self.users.reset_password(uid, pw)
        except UserError as e:
            QMessageBox.warning(self, "비밀번호 초기화", str(e))
            return
        self.users.log(self.me, "비밀번호 초기화", uid)
        self.reload()

    def delete_user(self):
        uid = self._selected()
        if not uid:
            QMessageBox.information(self, "계정 삭제", "계정을 선택하세요.")
            return
        if QMessageBox.question(self, "계정 삭제", f"{uid} 계정을 삭제할까요?\n(작업 이력은 남습니다)") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.users.delete_user(uid, self.me)
        except UserError as e:
            QMessageBox.warning(self, "계정 삭제", str(e))
            return
        self.users.log(self.me, "계정 삭제", uid)
        self.reload()


class HistoryTab(QWidget):
    """작업 이력 (관리자): 로그인·전송·승인·매칭 등 누가 언제 무엇을 했는지."""
    def __init__(self, users):
        super().__init__()
        self.users = users
        self.model = QStandardItemModel(0, 4)
        self.model.setHorizontalHeaderLabels(["시각", "아이디", "작업", "내용"])
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        QVBoxLayout(self).addWidget(self.table)
        self.reload()

    def reload(self):
        self.model.setRowCount(0)
        for row in self.users.history():
            self.model.appendRow([QStandardItem(str(x)) for x in row])
        self.table.resizeColumnsToContents()


class MainWindow(QMainWindow):
    def __init__(self, user: User, src: DataSource):
        super().__init__()
        self.user, self.src = user, src
        src.actor = user.username  # 승인/전송 기록에 남는 아이디
        self.logout_requested = False
        self.setWindowTitle("장비연동 프로그램")
        self.resize(1200, 680)
        self.tabs = QTabWidget()
        self.results_tab = ResultsTab(src)
        self.devices_tab = DevicesTab(src)
        self.tabs.addTab(self.results_tab, "수신 결과")
        self.tabs.addTab(self.devices_tab, "장비 상태")
        self.mapping_tab = MappingTab(src)
        self.users_tab = UsersTab(src.users, user.username)
        self.history_tab = HistoryTab(src.users)
        if user.is_admin:  # 코드 매핑·사용자 관리·이력은 관리자만
            self.tabs.addTab(self.mapping_tab, "검사코드 매핑")
            self.tabs.addTab(self.users_tab, "사용자 관리")
            self.tabs.addTab(self.history_tab, "작업 이력")
        self.setCentralWidget(self.tabs)
        bar = self.addToolBar("사용자")
        bar.setMovable(False)
        bar.addWidget(QLabel(f"  로그인: {user.label}  "))
        bar.addAction("비밀번호 변경", self.change_password)
        bar.addAction("로그아웃", self.logout)
        self.timer = QTimer(self)  # 장비 상태 주기 갱신
        self.timer.timeout.connect(self.devices_tab.reload)
        self.timer.timeout.connect(self.results_tab.refresh)
        self.timer.timeout.connect(self.mapping_tab.reload)
        self.timer.start(5000)

    def change_password(self):
        from .login import ChangePasswordDialog
        if ChangePasswordDialog(self.src.users, self.user.username, self).exec():
            self.src.users.log(self.user.username, "비밀번호 변경")
            QMessageBox.information(self, "비밀번호 변경", "비밀번호를 변경했습니다.")

    def logout(self):
        if QMessageBox.question(self, "로그아웃", "로그아웃할까요?") != QMessageBox.StandardButton.Yes:
            return
        self.src.users.log(self.user.username, "로그아웃")
        self.logout_requested = True
        self.src.actor = ""
        self.timer.stop()
        self.close()
