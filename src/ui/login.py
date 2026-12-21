from PySide6.QtWidgets import QDialog, QFormLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from .auth import User, authenticate


class LoginDialog(QDialog):
    def __init__(self):
        super().__init__()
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
        self.user = authenticate(self.id_edit.text().strip(), self.pw_edit.text())
        if self.user:
            self.accept()
        else:
            self.msg.setText("아이디 또는 비밀번호가 올바르지 않습니다.")
            self.pw_edit.clear()
