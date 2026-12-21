"""계정 저장소. 사용자와 작업 이력은 결과 DB와 같은 SQLite 파일에 저장한다. 비밀번호는 솔트+PBKDF2 해시만 저장한다."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime

MIN_PW_LEN = 6
ITERATIONS = 200_000
ROLE_KO = {"admin": "관리자", "tech": "검사자"}


@dataclass(frozen=True)
class User:
    username: str
    role: str  # admin / tech
    name: str = ""
    must_change: bool = False  # 초기/초기화된 비밀번호 -> 로그인 직후 변경 요구

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def label(self) -> str:
        return f"{self.name or self.username} ({self.username}, {ROLE_KO.get(self.role, self.role)})"


class UserError(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 오류 메시지."""


def _hash(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), ITERATIONS).hex()


class UserStore:
    def __init__(self, db: sqlite3.Connection, seed_defaults: bool = True):
        self.db = db
        db.executescript("""
        CREATE TABLE IF NOT EXISTS app_user(username TEXT PRIMARY KEY, name TEXT DEFAULT '', salt TEXT, pw_hash TEXT,
            role TEXT, active INTEGER DEFAULT 1, must_change INTEGER DEFAULT 0, created_at TEXT);
        CREATE TABLE IF NOT EXISTS action_log(id INTEGER PRIMARY KEY, at TEXT, username TEXT, action TEXT, detail TEXT);
        """)
        if seed_defaults and not db.execute("SELECT 1 FROM app_user").fetchone():
            # 최초 실행용 관리자. 첫 로그인 때 비밀번호 변경을 요구한다.
            self._insert("admin", "관리자", "admin1234", "admin", must_change=True)
            db.commit()

    def _insert(self, username, name, password, role, must_change=False):
        salt = secrets.token_hex(16)
        self.db.execute("INSERT INTO app_user(username,name,salt,pw_hash,role,must_change,created_at) VALUES(?,?,?,?,?,?,?)",
                        (username, name, salt, _hash(password, salt), role, int(must_change), datetime.now().isoformat()))

    @staticmethod
    def _check_pw(password: str):
        if len(password) < MIN_PW_LEN:
            raise UserError(f"비밀번호는 {MIN_PW_LEN}자 이상이어야 합니다.")

    # --- 로그인 ---
    def authenticate(self, username: str, password: str) -> User | None:
        r = self.db.execute("SELECT username,name,salt,pw_hash,role,active,must_change FROM app_user WHERE username=?",
                            (username,)).fetchone()
        if not r or not r[5]:
            return None
        if not hmac.compare_digest(_hash(password, r[2]), r[3]):
            return None
        return User(r[0], r[4], r[1], bool(r[6]))

    def change_password(self, username: str, old: str, new: str) -> None:
        if not self.authenticate(username, old):
            raise UserError("현재 비밀번호가 올바르지 않습니다.")
        self._set_password(username, new, must_change=False)

    def _set_password(self, username: str, new: str, must_change: bool):
        self._check_pw(new)
        salt = secrets.token_hex(16)
        self.db.execute("UPDATE app_user SET salt=?, pw_hash=?, must_change=? WHERE username=?",
                        (salt, _hash(new, salt), int(must_change), username))
        self.db.commit()

    # --- 관리 (관리자) ---
    def list_users(self) -> list[User]:
        return [User(u, role, name, bool(mc)) for u, name, role, mc in
                self.db.execute("SELECT username,name,role,must_change FROM app_user WHERE active=1 ORDER BY role, username")]

    def add_user(self, username: str, name: str, password: str, role: str = "tech") -> None:
        username = username.strip()
        if not username or " " in username:
            raise UserError("아이디를 공백 없이 입력하세요.")
        if role not in ROLE_KO:
            raise UserError("권한이 올바르지 않습니다.")
        self._check_pw(password)
        # 삭제한 계정도 이력이 남으므로 아이디는 재사용하지 않는다
        if self.db.execute("SELECT 1 FROM app_user WHERE username=?", (username,)).fetchone():
            raise UserError("이미 사용했던 아이디입니다.")
        self._insert(username, name.strip(), password, role, must_change=True)
        self.db.commit()

    def reset_password(self, username: str, new: str) -> None:
        self._set_password(username, new, must_change=True)

    def delete_user(self, username: str, acting: str) -> None:
        """계정은 비활성화만 한다(작업 이력의 사용자 기록 보존)."""
        if username == acting:
            raise UserError("로그인 중인 본인 계정은 삭제할 수 없습니다.")
        row = self.db.execute("SELECT role FROM app_user WHERE username=? AND active=1", (username,)).fetchone()
        if not row:
            raise UserError("없는 계정입니다.")
        admins = self.db.execute("SELECT COUNT(*) FROM app_user WHERE role='admin' AND active=1").fetchone()[0]
        if row[0] == "admin" and admins <= 1:
            raise UserError("마지막 관리자 계정은 삭제할 수 없습니다.")
        self.db.execute("UPDATE app_user SET active=0 WHERE username=?", (username,))
        self.db.commit()

    # --- 작업 이력 ---
    def log(self, username: str, action: str, detail: str = "") -> None:
        self.db.execute("INSERT INTO action_log(at,username,action,detail) VALUES(?,?,?,?)",
                        (datetime.now().isoformat(timespec="seconds"), username, action, detail))
        self.db.commit()

    def history(self, limit: int = 500) -> list[tuple[str, str, str, str]]:
        return self.db.execute("SELECT at,username,action,detail FROM action_log ORDER BY id DESC LIMIT ?",
                               (limit,)).fetchall()


def memory_store() -> UserStore:
    """--fake/테스트용 메모리 저장소. 개발 편의로 tech 계정을 하나 더 둔다."""
    s = UserStore(sqlite3.connect(":memory:", check_same_thread=False), seed_defaults=False)
    s._insert("admin", "관리자", "admin1234", "admin")
    s._insert("tech", "검사자", "tech1234", "tech")
    s.db.commit()
    return s


_default = memory_store()


def authenticate(username: str, password: str) -> User | None:
    """메모리 저장소 기준 로그인(--fake/테스트용). 실제 실행은 UserStore.authenticate를 쓴다."""
    return _default.authenticate(username, password)
