"""Licence keys that work without the internet.

A key is signed text: who it is for, its last day, and the computer if it is for one only. The
program holds just the public half, which can check a key but not make one. The other half stays
with the owner (installer/licence.py). With no public half here the program is free to use.
"""

import base64
import binascii
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, Form, HTTPException, Request

PUBLIC = ""  # written by: python installer/licence.py start
TRIAL = 30  # days
MARK = "P2C"
SIGNED = 64  # bytes of signature at the end

router = APIRouter(prefix="/api/licence")


def _file() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "plan2cad" / "licence.json"


def computer() -> str:
    """A short code for this computer, the same after every restart. It is not sent anywhere."""
    text = ""
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as place:
                text = str(winreg.QueryValueEx(place, "MachineGuid")[0])
        except OSError:
            pass
    if not text:
        return ""
    code = base64.b32encode(hashlib.sha256(b"plan2cad" + text.encode()).digest()).decode()[:8]
    return f"{code[:4]}-{code[4:]}"


def write(name: str, until: str, only: str, sign) -> str:
    """The key as text. Capitals and digits only: chat programs change other signs."""
    said = json.dumps([name, until, only], ensure_ascii=False, separators=(",", ":")).encode()
    text = base64.b32encode(said + sign(said)).decode().rstrip("=")
    return "-".join([MARK, *re.findall(".{1,8}", text)])


def read(text: str) -> dict:
    """Who a key is for. ValueError with the reason if it is not one of ours."""
    plain = re.sub(r"[^A-Z0-9]", "", text.upper())
    try:
        if not plain.startswith(MARK):
            raise ValueError
        plain = plain[len(MARK):]
        data = base64.b32decode(plain + "=" * (-len(plain) % 8))
        said, signature = data[:-SIGNED], data[-SIGNED:]
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(PUBLIC)).verify(signature, said)
        name, until, only = json.loads(said)
    except (ValueError, binascii.Error, InvalidSignature):
        raise ValueError("This is not a valid key. Copy all of it, from P2C to the end.") from None
    return {"name": name, "until": until, "computer": only}


def _refused(key: dict, today: dt.date) -> str:
    if key["computer"] and key["computer"] != computer():
        return "This key is for another computer."
    if key["until"] and today > dt.date.fromisoformat(key["until"]):
        return f"This key ended on {dt.date.fromisoformat(key['until']):%d-%m-%Y}."
    return ""


def _load() -> dict:
    try:
        data = json.loads(_file().read_text("utf-8"))
        return {k: v for k, v in data.items() if isinstance(v, str)}
    except (OSError, ValueError, AttributeError):
        return {}


def _save(data: dict) -> None:
    try:
        _file().parent.mkdir(parents=True, exist_ok=True)
        _file().write_text(json.dumps(data), "utf-8")
    except OSError:
        pass  # better a longer trial than a program that stops


def _day(text: str, other: dt.date) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        return other


def state(today: dt.date | None = None) -> dict:
    """``ok``: the tools may work. ``left``: days, or None for ever."""
    if not PUBLIC:
        return {"needed": False, "ok": True}
    held = _load()
    now = today or dt.date.today()
    # The latest day seen, so that turning the clock back does not help. A clock that was once
    # years ahead must not end the trial, so a jump of more than a year is not kept.
    seen = _day(held.get("seen", ""), now)
    today = max(now, seen) if (seen - now).days <= 366 else now
    first = min(_day(held.get("first", ""), today), today)
    note = held | {"first": first.isoformat(), "seen": today.isoformat()}
    if note != held:
        _save(note)
    out = {"needed": True, "computer": computer(), "name": "", "problem": ""}
    if held.get("key"):
        try:
            key = read(held["key"])
            out["problem"] = _refused(key, today)
            if not out["problem"]:
                left = (_day(key["until"], today) - today).days if key["until"] else None
                return out | {"ok": True, "name": key["name"], "until": key["until"], "left": left}
        except ValueError as exc:
            out["problem"] = str(exc)
    left = TRIAL - (today - first).days
    return out | {"ok": left > 0, "until": "", "left": max(left, 0)}


def guard(request: Request) -> None:
    """Before every tool. Pages, examples and saved files stay open to all."""
    if request.method != "POST" or request.url.path == "/api/licence":
        return
    if not (now := state())["ok"]:
        raise HTTPException(402, (now["problem"] or "The free trial has ended.")
                            + " Put in a licence key on the first page.")


@router.get("")
def show() -> dict:
    return state()


@router.post("")
def enter(key: str = Form(..., max_length=2000)) -> dict:
    if not PUBLIC:
        return state()
    try:
        wrong = _refused(read(key), dt.date.today())
        if wrong:
            raise ValueError(wrong)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    _save(_load() | {"key": key.strip()})
    return state()
