"""Local request and file-handling contracts. No network, models or installed licence."""

import datetime as dt
import io
import threading
import zipfile
from collections import OrderedDict
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from plan2cad import compare_api, licence, safe, server, update_api
from plan2cad.cost import api as cost
from plan2cad.model import DrawingError
from plan2cad.roads import api as roads
from plan2cad.site import api as site
from plan2cad.site.drawing import Drawing


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAN2CAD_PROJECTS", str(tmp_path))
    monkeypatch.setattr(licence, "state", lambda: {"ok": True})
    monkeypatch.setattr(site, "_READ", OrderedDict())
    return TestClient(server.app, base_url="http://localhost:8000")


@pytest.mark.parametrize("host", ["localhost:8000", "127.0.0.1", "[::1]:9000"])
def test_local_page(client, host):
    response = client.get("/api/plot/choices", headers={"host": host, "origin": "http://" + host})
    assert response.status_code == 200
    assert "place" in response.json()


@pytest.mark.parametrize(("headers", "status"), [
    ({"host": "example.invalid"}, 400),
    ({"host": "localhost:70000"}, 400),
    ({"origin": "null"}, 403),
    ({"origin": "http://localhost:8001"}, 403),
    ({"sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors"}, 403),
    ({"sec-fetch-mode": "no-cors"}, 403),
    ({"sec-fetch-site": "same-site"}, 403),
    ({"origin": "http://localhost:8000", "sec-fetch-site": "same-origin"}, 422),
    ({}, 422),
])
def test_request_policy(client, headers, status):
    # With permission, the empty form reaches FastAPI's required-file check.
    assert client.post("/api/read", headers=headers).status_code == status


def test_body_limits(client, monkeypatch):
    monkeypatch.setattr(server, "MAX_BYTES", 4)
    assert client.post("/api/read", content=b"12345").status_code == 413
    assert client.post("/api/read", content=b"1234").status_code == 422
    monkeypatch.setattr(server, "MAX_FORM", 100)
    response = client.post("/api/read", files={"file": ("a", b"file")})
    assert response.status_code == 413
    assert client.post("/api/read", headers={"content-length": "bad"}).status_code == 400


def test_counted_bodies(client, monkeypatch):
    monkeypatch.setattr(server, "MAX_BYTES", 4)
    body = iter([b'{"a":', b'1}'])
    response = client.post("/api/project", content=body,
                           headers={"content-type": "application/json"})
    assert response.status_code == 413
    monkeypatch.setattr(server, "MAX_FORM", 4)
    response = client.post("/api/read", content=iter([b"--test", b"--\r\n"]),
                           headers={"content-type": "multipart/form-data; boundary=test"})
    assert response.status_code == 413


@pytest.mark.parametrize("data", [
    b'{"items":[],"mm_per_unit":' + b"9" * 350 + b"}",
    b'{"items":[],"box":"1234"}',
    b'{"items":[],"page_size":[1,NaN]}',
])
def test_bad_drawing_numbers(client, data):
    response = client.post("/api/scale", files={"drawing": ("floor.json", data)})
    assert response.status_code == 422
    assert response.json()["detail"] == "The drawing data is not valid."


def _package(data):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as pack:
        pack.writestr("xl/worksheets/sheet1.xml", data)
    return out.getvalue()


def test_workbook_limits(client, monkeypatch):
    monkeypatch.setattr(safe, "MAX_UNPACKED", 256)
    data = _package(b"<sheet>" + b" " * 260 + b"</sheet>")
    assert len(data) < 256
    for url in ("/api/cost/rates/file", "/api/survey"):
        response = client.post(url, files={"file": ("small.xlsx", data)})
        assert response.status_code == 422
        assert "smaller workbook" in response.json()["detail"]
    monkeypatch.setattr(safe, "MAX_CELLS", 5)
    safe.check_workbook(_package(b'<worksheet><dimension ref="A1:E1"/></worksheet>'))
    with pytest.raises(DrawingError, match="unused rows"):
        safe.check_workbook(_package(b'<worksheet><dimension ref="A1:C2"/></worksheet>'))
    with pytest.raises(DrawingError, match="unused rows"):
        safe.check_workbook(_package(b'<worksheet><row r="2"><c/><c/><c/></row></worksheet>'))
    with pytest.raises(DrawingError, match="addresses"):
        safe.check_workbook(_package(b'<worksheet><c r="unknown"/></worksheet>'))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_plain_xml_only(encoding):
    # An empty document type is sufficient to test the policy.
    with pytest.raises(DrawingError, match="document types"):
        safe.check_workbook(_package("<!DOCTYPE worksheet><worksheet/>".encode(encoding)))


def test_excel_round_trip():
    book = Workbook()
    book.active.append(["Point", "Height"])
    book.active.append(["A", 17])
    out = io.BytesIO()
    book.save(out)
    safe.check_workbook(out.getvalue())
    with pytest.raises(DrawingError):
        safe.check_workbook(b"damaged")
    drawing = Drawing((0, 0, 2, 2))
    names = ["=north", "@east", "-west", "+south"]
    drawing.table("Labels", ["Name"], [[s] for s in names])
    sheet = load_workbook(io.BytesIO(drawing.to_xlsx())).active
    assert [(c.data_type, c.value.strip()) for c in sheet["A"][3:]] == [
        ("s", name) for name in names]


def test_distinct_plans_with_same_outline(client, monkeypatch):
    def read(content, name, page):
        return SimpleNamespace(filled=SimpleNamespace(wkb=b"same"), label=content.decode())

    def make(plan, wish):
        return [Drawing((0, 0, 5, 5), notes=[plan.label])]

    monkeypatch.setattr(site.rooms, "read", read)
    monkeypatch.setattr(site.vastu, "make", make)
    for label in ("Hall", "Kitchen", "Hall"):
        result = client.post("/api/vastu", files={"file": ("floor.dxf", label)})
        assert result.json()["notes"] == [label]


def test_comparison_retains_file_names(client, monkeypatch):
    monkeypatch.setattr(compare_api, "_DONE", OrderedDict())
    monkeypatch.setattr(compare_api.compare, "read", lambda content, name, page: (name, 1))
    monkeypatch.setattr(compare_api.compare, "run", lambda old, new: {"names": [old, new]})
    monkeypatch.setattr(compare_api.compare, "outline", lambda result: result)
    for name in ("north.dxf", "south.dxf"):
        files = {"old": ("before.dxf", b"before"), "new": (name, b"after")}
        assert client.post("/api/compare", files=files).json()["names"] == ["before.dxf", name]


def test_names_stay_in_their_folder(client, tmp_path):
    used = set()
    assert update_api._safe("job/plan.dxf", used) == "plan.dxf"
    assert update_api._safe(r"other\plan.dxf", used) == "plan (2).dxf"
    assert client.get("/api/project/unknown").status_code == 422
    assert not list(tmp_path.iterdir())


def test_office_rates_cleanup(monkeypatch, tmp_path):
    target = tmp_path / "office.json"
    monkeypatch.setattr(cost, "_file", lambda: target)
    target.write_bytes(b"damaged")
    with pytest.raises(DrawingError, match="damaged") as error:
        cost.own()
    assert str(tmp_path) not in str(error.value)

    def unavailable(*args):
        raise PermissionError(str(target))

    monkeypatch.setattr(cost.os, "replace", unavailable)
    with pytest.raises(DrawingError, match="permission") as error:
        cost._keep({})
    assert str(tmp_path) not in str(error.value)
    assert list(tmp_path.iterdir()) == [target]
    assert target.read_bytes() == b"damaged"


def test_video_cleanup(client, monkeypatch, tmp_path):
    closed = []
    monkeypatch.setattr(roads, "_FILMS", {})
    monkeypatch.setattr(roads.tempfile, "tempdir", str(tmp_path))
    free = SimpleNamespace(free=roads.RESERVE + 4)
    monkeypatch.setattr(roads.shutil, "disk_usage", lambda _: free)
    response = client.post("/api/roads/video", content=iter([b"first", b"second"]))
    assert response.status_code == 507
    assert not list(tmp_path.iterdir())

    def preview(*args):
        raise DrawingError("Choose a readable film.")

    film = SimpleNamespace(wide=2, high=2, seconds=1, first=None, close=lambda: closed.append(1))
    monkeypatch.setattr(roads.count, "Film", lambda _: film)
    monkeypatch.setattr(roads.count, "shown", preview)
    assert client.post("/api/roads/video", content=b"film").status_code == 422
    assert closed == [1] and not list(tmp_path.iterdir())
    assert not roads._FILMS


def test_video_preview_runs_off_event_loop(client, monkeypatch, tmp_path):
    monkeypatch.setattr(roads, "_FILMS", {})
    monkeypatch.setattr(roads.tempfile, "tempdir", str(tmp_path))
    threads = []

    def disk_usage(_):
        threads.append(threading.get_ident())
        return SimpleNamespace(free=roads.RESERVE + 10)

    def preview(file):
        threads.append(threading.get_ident())
        raise DrawingError("Choose another video.")

    monkeypatch.setattr(roads.shutil, "disk_usage", disk_usage)
    monkeypatch.setattr(roads, "_preview", preview)
    assert client.post("/api/roads/video", content=b"film").status_code == 422
    assert len(set(threads)) == 2


def test_video_admission(client, monkeypatch):
    monkeypatch.setattr(roads, "MOST", 10)
    with roads._UPLOADING:
        assert client.post("/api/roads/video", content=b"video").status_code == 409
        assert client.get("/api/plot/choices").is_success
    assert client.post("/api/roads/video", content=b"x" * 11).status_code == 413


def test_signature_round_trip(monkeypatch):
    # A disposable test pair, never saved or installed.
    signer = Ed25519PrivateKey.generate()
    monkeypatch.setattr(licence, "PUBLIC", signer.public_key().public_bytes_raw().hex())
    text = licence.write("Sample", "2027-01-01", "", signer.sign)
    assert licence.read(text)["name"] == "Sample"
    letter = "A" if text[5] != "A" else "B"
    with pytest.raises(ValueError, match="not a valid"):
        licence.read(text[:5] + letter + text[6:])


def test_licence_dates_and_missing_machine(monkeypatch):
    today = dt.date(2027, 1, 1)
    monkeypatch.setattr(licence, "computer", lambda: "")
    record = {"computer": "", "until": "2027-01-01"}
    assert not licence._refused(record, today)
    assert licence._refused(record, dt.date(2027, 1, 2))
    assert licence._refused(record | {"computer": "TEST"}, today)


def test_trial_dates(monkeypatch):
    monkeypatch.setattr(licence, "PUBLIC", "synthetic")
    monkeypatch.setattr(licence, "_load", lambda: {"first": "2027-01-01"})
    monkeypatch.setattr(licence, "_save", lambda data: None)
    monkeypatch.setattr(licence, "computer", lambda: "")
    assert licence.state(dt.date(2027, 1, 30))["left"] == 1
    assert not licence.state(dt.date(2027, 1, 31))["ok"]


@pytest.mark.parametrize("data", [b"{", b"[]", b" " * 32768 + b'{"first":"2020-01-01"}'])
def test_damaged_local_record(monkeypatch, tmp_path, data):
    path = tmp_path / "synthetic.json"
    path.write_bytes(data)
    monkeypatch.setattr(licence, "_file", lambda: path)
    monkeypatch.setattr(licence, "_remembered", lambda: "2026-12-01 2026-12-30")
    assert licence._load() == {"first": "2026-12-01", "seen": "2026-12-30"}


def test_tool_guard(client, monkeypatch):
    monkeypatch.setattr(licence, "state", lambda: {"ok": False, "problem": "Trial ended."})
    for url in ("/api/read", "/api/survey", "/api/cost/rates/file", "/api/roads/video"):
        assert client.post(url).status_code == 402


def test_a_typed_address_reads_but_never_writes():
    """A download link pasted into the browser works. A form sent that way does not."""
    client = TestClient(server.app)
    typed = {"sec-fetch-site": "none"}
    assert client.get("/api/signals/choices", headers=typed).status_code == 200
    assert client.post("/api/convert", headers=typed).status_code == 403
