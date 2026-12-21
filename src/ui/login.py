from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QVBoxLayout)

from .auth import MIN_PW_LEN, User, UserError, UserStore


class LoginDialog(QDialog):
    def __init__(self, users: UserStore):
        super().__init__()
        self.users = users
        self.setWindowTitle("장비연동 프로그램 로그인")
        self.user: User | None = None
        self.id_edit = QLineEdit()
        self.pw_edit = QLineEdit()
        self.pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.msg = QLabel()
        self.msg.setStyleSheet("color:#c0392b")
        btn = QPushButton("로그인")
        btn.setDefault(True)
        btn.clicked.connect(self.try_login)
        form = QFormLayout()
        form.addRow("아이디", self.id_edit)
        form.addRow("비밀번호", self.pw_edit)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.msg)
        lay.addWidget(btn)

    def try_login(self):
        user = self.users.authenticate(self.id_edit.text().strip(), self.pw_edit.text())
        if not user:
            self.msg.setText("아이디 또는 비밀번호가 올바르지 않습니다.")
            self.pw_edit.clear()
            return
        if user.must_change:  # 초기/초기화된 비밀번호는 바로 변경해야 들어갈 수 있다
            QMessageBox.information(self, "비밀번호 변경", "처음 로그인하거나 비밀번호가 초기화되었습니다. 새 비밀번호를 정해 주세요.")
            if not ChangePasswordDialog(self.users, user.username, self, ask_old=False,
                                        old=self.pw_edit.text()).exec():
                self.pw_edit.clear()
                return
            user = self._reload(user)
        self.user = user
        self.users.log(user.username, "로그인")
        self.accept()

    def _reload(self, user: User) -> User:
        return next(u for u in self.users.list_users() if u.username == user.username)


class ChangePasswordDialog(QDialog):
    def __init__(self, users: UserStore, username: str, parent=None, ask_old: bool = True, old: str = ""):
        super().__init__(parent)
        self.users, self.username, self.old = users, username, old
        self.setWindowTitle("비밀번호 변경")
        self.old_edit = QLineEdit()
        self.new_edit = QLineEdit()
        self.new2_edit = QLineEdit()
        form = QFormLayout(self)
        for e in (self.old_edit, self.new_edit, self.new2_edit):
            e.setEchoMode(QLineEdit.EchoMode.Password)
        if ask_old:
            form.addRow("현재 비밀번호", self.old_edit)
        form.addRow(f"새 비밀번호 ({MIN_PW_LEN}자 이상)", self.new_edit)
        form.addRow("새 비밀번호 확인", self.new2_edit)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self.ask_old = ask_old

    def _ok(self):
        if self.new_edit.text() != self.new2_edit.text():
            QMessageBox.warning(self, "비밀번호 변경", "새 비밀번호가 서로 다릅니다.")
            return
        try:
            self.users.change_password(self.username, self.old_edit.text() if self.ask_old else self.old,
                                       self.new_edit.text())
        except UserError as e:
            QMessageBox.warning(self, "비밀번호 변경", str(e))
            return
        self.accept()
