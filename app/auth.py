import base64
import hashlib
import hmac
import json
import os
import secrets
import time

from .config import DATA

AUTH_FILE = DATA / "acesso.json"
SESSION_DAYS = 30
WINDOW = 15 * 60
_fails: dict[str, list] = {}


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def set_password(user: str, password: str) -> None:
    salt = os.urandom(16)
    AUTH_FILE.write_text(json.dumps({"user": user, "salt": salt.hex(), "hash": _hash(password, salt).hex(),
                                     "secret": secrets.token_hex(32)}))
    AUTH_FILE.chmod(0o600)


def config() -> dict | None:
    return json.loads(AUTH_FILE.read_text()) if AUTH_FILE.exists() else None


def blocked(ip: str) -> bool:
    now = time.time()
    for key in list(_fails):
        _fails[key] = [t for t in _fails[key] if now - t < WINDOW]
        if not _fails[key]:
            del _fails[key]
    return len(_fails.get(ip, [])) >= 5 or sum(map(len, _fails.values())) >= 40


def login(ip: str, user: str, password: str) -> str | None:
    cfg = config()
    if not cfg:
        return None
    ok = hmac.compare_digest(_hash(password, bytes.fromhex(cfg["salt"])), bytes.fromhex(cfg["hash"]))
    ok &= hmac.compare_digest(user.encode(), cfg["user"].encode())
    if not ok:
        _fails.setdefault(ip, []).append(time.time())
        return None
    _fails.pop(ip, None)
    payload = str(int(time.time()) + SESSION_DAYS * 86400)
    return payload + "." + _sign(cfg, payload)


def _sign(cfg, payload):
    return base64.urlsafe_b64encode(hmac.new(bytes.fromhex(cfg["secret"]), payload.encode(), "sha256").digest()).decode()


def valid(token: str) -> bool:
    cfg = config()
    if not cfg or "." not in token:
        return False
    payload, sig = token.split(".", 1)
    return (payload.isdigit() and int(payload) > time.time()
            and hmac.compare_digest(sig.encode(), _sign(cfg, payload).encode()))
