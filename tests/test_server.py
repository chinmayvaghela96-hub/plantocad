import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from plan2cad import server
from plan2cad.server import app
from tests import styles
from tests.plans import house, to_pdf

client = TestClient(app)


def upload(truth, **options):
    pdf, k, _ = to_pdf(truth, **options)
    return client.post("/api/read", files={"file": ("plan.pdf", pdf)}), k


def packed(plan, scale):
    data = json.dumps({"items": plan["items"], "mm_per_unit": scale})
    return {"drawing": ("drawing.json", data)}


def test_full_flow():
    truth = house(2000)
    response, _ = upload(truth)
    plan = response.json()
    files = packed(plan, plan["scale"]["mm_per_unit"])
    assert b"A-WALL" in client.post("/api/export/dxf", files=files).content
    model = client.post("/api/export/model", files=files, data={"wall_height_m": "2.7"}).json()
    assert (model["door_count"], model["height_m"]) == (truth.doors, 2.7)


def test_marks_and_marked_download():
    truth = house(2000)
    plan = upload(truth)[0].json()
    files = packed(plan, plan["scale"]["mm_per_unit"])
    marks = client.post("/api/marks", files=files, data={"units": "ft"}).json()
    assert len(marks["tags"]) == truth.doors + truth.windows
    assert marks["table"][0][0] == "TAG" and "'" in marks["dims"][0]["text"]
    some = client.post("/api/export/dxf", files=files, data={"parts": "tags,rooms"}).content
    assert b"sq m" in some and b"DIMENSION" not in some.split(b"ENTITIES")[1]
    assert client.post("/api/export/dxf", files=files, data={"parts": "x"}).status_code == 422
    assert client.post("/api/marks", files=files, data={"units": "yd"}).status_code == 422


def test_working_drawings():
    plan = upload(house(2000))[0].json()
    files = packed(plan, plan["scale"]["mm_per_unit"])
    url = "/api/export/sheets"
    assert client.post(url, files=files, data={"project": "A"}).content.startswith(b"%PDF")
    cad = client.post(url, files=files, data={"kind": "dxf", "units": "ft"}).content
    assert b"A-02 ELEVATIONS" in cad
    assert client.post(url, files=files, data={"paper": "A9"}).status_code == 422
    assert client.post(url, files=files, data={"project": "x" * 90}).status_code == 422


def test_manual_scale():
    response, k = upload(styles.no_dimensions(house(2000)))
    plan = response.json()
    assert client.post("/api/export/dxf", files=packed(plan, None)).status_code == 422
    again = client.post("/api/scale", files=packed(plan, k)).json()
    assert any(i["layer"] == "A-WALL" for i in again["items"])


def test_errors_are_readable():
    bad = client.post("/api/read", files={"file": ("a.dwg", b"x")})
    assert bad.status_code == 422 and "not a DWG" in bad.json()["detail"]
    for data in (b"{", b"[]", b'{"items":[{"id":1}],"mm_per_unit":1}'):
        assert client.post("/api/scale", files={"drawing": ("d", data)}).status_code == 422


def test_page_loads():
    assert "plan2cad" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200


def test_the_shared_scripts_do_not_use_names_that_a_page_takes_for_itself():
    """app.js keeps its undo list in ``history``: the browser's own must be asked for by name."""
    static = Path(server.__file__).parent / "static"
    taken = re.compile(r"(?<![.\w])(?:history|name|open)\s*[.(]")
    for name in ("handoff.js", "view3d.js", "sheet.js"):
        assert not taken.search((static / name).read_text(encoding="utf-8")), name
