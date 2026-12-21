"""임시 로그인. 계정 방식(자체/병원 연동)이 정해지면 교체. 가짜 계정: admin/admin1234, tech/tech1234"""
import hashlib
import hmac
from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    username: str
    role: str  # admin / tech

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def _hash(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 100_000).hex()


_USERS = {
    "admin": ("salt-a", _hash("admin1234", "salt-a"), "admin"),
    "tech": ("salt-t", _hash("tech1234", "salt-t"), "tech"),
}


def authenticate(username: str, password: str) -> User | None:
    rec = _USERS.get(username)
    if not rec:
        return None
    salt, digest, role = rec
    return User(username, role) if hmac.compare_digest(_hash(password, salt), digest) else None
