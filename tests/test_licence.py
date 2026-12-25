import datetime as dt
import importlib.util
import json
import re
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from plan2cad import licence
from plan2cad.server import app

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("owner", ROOT / "installer" / "licence.py")
owner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(owner)

client = TestClient(app)
TODAY = dt.date(2027, 3, 1)
SAMPLE = (ROOT / "plan2cad/static/examples/flat.pdf").read_bytes()


def day(n):
    return TODAY + dt.timedelta(days=n)


@pytest.fixture
def sold(tmp_path, monkeypatch):
    """The program as sold, with a secret made only for this test."""
    secret = Ed25519PrivateKey.generate()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(licence, "PUBLIC", owner.public(secret))
    return lambda name="Office", until="", only="", by=secret: licence.write(
        name, until, only, by.sign)


def open_file():
    return client.post("/api/kind", files={"file": ("flat.pdf", SAMPLE)})


def test_free_until_the_owner_turns_it_on(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(licence, "PUBLIC", "")
    assert client.get("/api/licence").json() == {"needed": False, "ok": True}
    assert open_file().status_code == 200 and not list(tmp_path.rglob("*"))


def test_trial_counts_down_and_ends(sold):
    assert [licence.state(day(n))["left"] for n in (0, 1, 29, 30)] == [30, 29, 1, 0]
    assert not licence.state(day(30))["ok"]
    assert not licence.state(day(2))["ok"], "turning the clock back must not help"


def test_a_wrong_clock_does_not_lock_the_customer_out(sold):
    licence.state(day(0))
    licence.state(day(4000))  # a flat battery, or a slip in the settings
    assert licence.state(day(3))["left"] == 27


def test_damaged_file_starts_again(sold):
    licence.state(day(0))
    for text in ("", "{", "[]", '{"first": "x", "seen": 5, "key": "zz"}'):
        licence._file().write_text(text)
        assert licence.state(day(1))["ok"], text


def test_key_with_a_last_day(sold):
    licence._save({"first": "2026-01-01", "key": sold("Shah & Co, अहमदाबाद", "2027-03-31")})
    now = licence.state(TODAY)
    assert (now["ok"], now["name"], now["left"]) == (True, "Shah & Co, अहमदाबाद", 30)
    assert licence.state(dt.date(2027, 3, 31))["ok"]  # the last day itself still works
    now = licence.state(dt.date(2027, 4, 1))
    assert not now["ok"] and "31-03-2027" in now["problem"]


def test_key_without_an_end_and_for_one_computer(sold, monkeypatch):
    monkeypatch.setattr(licence, "computer", lambda: "ABCD-2345")
    old = {"first": "2020-01-01"}
    licence._save(old | {"key": sold(only="ABCD-2345")})
    assert licence.state(day(9000))["ok"] and licence.state(day(9000))["left"] is None
    licence._save(old | {"key": sold(only="ABCD-2346")})
    assert licence.state(TODAY)["problem"] == "This key is for another computer."


def test_no_other_text_is_a_key(sold):
    key = sold("Office", "2027-03-31")
    assert licence.read(key.lower().replace("-", " \n"))["name"] == "Office"  # as chats send it
    longer = licence.write("Office", "2099-03-31", "", lambda _: b"\0" * 64)
    other = sold(by=Ed25519PrivateKey.generate())
    changed = [key[:n] + ("A" if key[n] != "A" else "B") + key[n + 1:]
               for n in range(4, len(key) - 1) if key[n] != "-"]
    for wrong in ("", "P2C", "hello", key[:-9], key[4:], longer, other, *changed):
        with pytest.raises(ValueError):
            licence.read(wrong)


def test_tools_stop_only_after_the_trial_and_start_with_a_key(sold):
    assert open_file().status_code == 200
    licence._save({"first": "2020-01-01"})
    got = open_file()
    assert got.status_code == 402 and "licence key" in got.json()["detail"]
    assert client.post("/api/roads/compare", json={}).status_code == 402
    for page in ("/", "/plan", "/static/style.css", "/api/licence"):
        assert client.get(page).status_code == 200
    bad = client.post("/api/licence", data={"key": "P2C-nonsense"})
    assert bad.status_code == 422 and "not a valid key" in bad.json()["detail"]
    assert client.post("/api/licence", data={"key": sold(until="2020-01-01")}).status_code == 422
    good = client.post("/api/licence", data={"key": sold("Kiran Architects")}).json()
    assert good["ok"] and good["name"] == "Kiran Architects" and good["left"] is None
    assert open_file().status_code == 200
    assert json.loads(licence._file().read_text())["first"] == "2020-01-01"


def test_owner_makes_the_secret_once_and_keys_from_it(tmp_path, monkeypatch):
    code, home = tmp_path / "licence.py", tmp_path / "owner"
    before = re.sub(r'(?m)^PUBLIC = "\w*"', 'PUBLIC = ""',
                    (ROOT / "plan2cad" / "licence.py").read_text("utf-8"))
    code.write_text(before, "utf-8")
    owner.start(home, code)
    secret, after = (home / "secret-key.pem").read_bytes(), code.read_text("utf-8")
    owner.start(home, code)
    assert (home / "secret-key.pem").read_bytes() == secret and code.read_text("utf-8") == after
    held = after.split('PUBLIC = "')[1].split('"')[0]
    assert len(held) == 64 and after.replace(held, "") == before
    with pytest.raises(SystemExit, match="does not know"):
        owner.make("Office", home=home)
    monkeypatch.setattr(licence, "PUBLIC", held)
    key = owner.make("  Mehta   Studio ", "2099-12-31", home=home)
    assert licence.read(key) == {"name": "Mehta Studio", "until": "2099-12-31", "computer": ""}
    assert "Mehta Studio" in (home / "keys.csv").read_text("utf-8-sig")
    (home / "secret-key.pem").unlink()
    with pytest.raises(SystemExit, match="missing"):
        owner.start(home, code)


def test_the_secret_never_goes_into_the_setup():
    text = "".join(p.read_text("utf-8") for p in (ROOT / "plan2cad").rglob("*.py"))
    assert "PRIVATE KEY" not in text and "Ed25519PrivateKey" not in text
    assert owner.HOME.resolve() not in (ROOT, *ROOT.parents) and ROOT not in owner.HOME.parents
