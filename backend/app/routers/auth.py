import ipaddress, json, threading, time
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from ..auth import authenticate
from ..config.settings import DATA_DIR
from ..dependencies import current_user, admin_user
from ..session import Session, sessions

router = APIRouter(prefix="/api", tags=["auth"])
LOGIN_LOG_PATH = DATA_DIR / "login_log.jsonl"
_WINDOW, _MAX = 300, 5            # per account: 5 failures within 5 minutes -> locked for the rest of the window
_failed: dict[str, list[float]] = {}  # account key -> recent failure timestamps
_failed_lock = threading.Lock()
_PROXIES = {"127.0.0.1", "::1"}       # nginx on this machine; only it may supply X-Real-IP

class LoginBody(BaseModel):
    name: str
    password: str

def _ip(r: Request) -> str:
    """Real client address. Trust X-Real-IP only when the request comes from local nginx."""
    peer = r.client.host if r.client else "unknown"
    if peer in _PROXIES:
        forwarded = (r.headers.get("x-real-ip") or "").strip()
        try:
            return str(ipaddress.ip_address(forwarded))
        except ValueError:
            pass
    return peer


def _account_key(name: str) -> str:
    return name.strip().lower()[:128]


def _recent_failures(key: str, now: float) -> list[float]:
    """Caller holds _failed_lock. Also drops expired entries so the dict cannot grow without bound."""
    for k in [k for k, ts in _failed.items() if not ts or now - ts[-1] >= _WINDOW]:
        _failed.pop(k, None)
    return [t for t in _failed.get(key, []) if now - t < _WINDOW]

def _log(name: str, ip: str, ok: bool) -> None:
    e = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name, "ip": ip, "ok": ok}
    with LOGIN_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(e, ensure_ascii=False) + "\n")

@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    ip = _ip(request)
    key = _account_key(body.name)
    now = time.time()
    with _failed_lock:
        if len(_recent_failures(key, now)) >= _MAX:
            raise HTTPException(429, "Too many failed attempts for this account, try again in a few minutes")
    result = authenticate(body.name, body.password)
    if not result.ok:
        with _failed_lock:
            _failed[key] = _recent_failures(key, now) + [now]
        _log(body.name, ip, False)
        raise HTTPException(401, result.error)
    with _failed_lock:
        _failed.pop(key, None)
    _log(result.name, ip, True)
    token = sessions.create(result.name, result.role)
    # secure=True 要等 HTTPS 設好才能開，不然 http 下瀏覽器會整個丟掉這個 cookie 導致登入失敗
    response.set_cookie("cfd_session", token, httponly=True, samesite="lax", secure=True)
    return {"name": result.name, "role": result.role}

@router.post("/logout")
def logout(response: Response, cfd_session: str | None = Cookie(default=None)):
    sessions.delete(cfd_session)
    response.delete_cookie("cfd_session")
    return {"ok": True}

@router.get("/me")
def me(user: Session = Depends(current_user)):
    return {"name": user.name, "role": user.role}

@router.get("/login-log")
def login_log(user: Session = Depends(admin_user), limit: int = 100):
    if not LOGIN_LOG_PATH.exists():
        return []
    lines = LOGIN_LOG_PATH.read_text(encoding="utf-8").splitlines()
    return [json.loads(l) for l in lines[-limit:]][::-1]
