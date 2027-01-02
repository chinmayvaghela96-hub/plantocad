"""Uses every tool of a running plan2cad once: python installer/check.py [port]

Meant for the installed program, so it needs only Python itself. Uses the internet for the map.
"""

import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

BASE = f"http://127.0.0.1:{sys.argv[1] if len(sys.argv) > 1 else 8710}"
bad = []


def call(path, data=None, files=(), body=None, limit=120):
    head, sent = {}, None
    if body is not None:
        head, sent = {"Content-Type": "application/json"}, json.dumps(body).encode()
    elif data is not None or files:
        edge, parts = uuid.uuid4().hex, []
        for k, v in (data or {}).items():
            parts.append(f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                         .encode())
        for k, name, content in files:
            parts.append(f'--{edge}\r\nContent-Disposition: form-data; name="{k}"; '
                         f'filename="{name}"\r\n\r\n'.encode() + content + b"\r\n")
        sent = b"".join(parts) + f"--{edge}--\r\n".encode()
        head = {"Content-Type": f"multipart/form-data; boundary={edge}"}
    request = urllib.request.Request(BASE + path, data=sent, headers=head)
    with urllib.request.urlopen(request, timeout=limit) as reply:
        return reply.read()


def step(name, work):
    begun = time.time()
    try:
        said, good = work(), True
    except urllib.error.HTTPError as exc:
        said, good = f"{exc.code} {exc.read()[:200]!r}", False
    except Exception as exc:
        said, good = f"{type(exc).__name__}: {exc}", False
    if not good:
        bad.append(name)
    print(f"{'ok ' if good else 'BAD'} {time.time() - begun:6.1f} s  {name}: {said}", flush=True)


def example(name):
    return call(f"/static/examples/{name}")


BEGIN = {"pdf": b"%PDF", "dwg": b"AC10", "xlsx": b"PK", "zip": b"PK", "portal": b"PK"}


def tool(path, names, kinds, **data):
    """Shows the result on the page and makes every file."""
    files = [(k, n, example(n)) for k, n in names]
    if path != "/api/update":
        json.loads(call(path, data, files))
    sizes = []
    for kind in kinds:
        got = call(f"{path}/export", {**data, "kind": kind}, files)
        assert got.startswith(BEGIN.get(kind, b"")) and len(got) > 500, f"{kind} is not right"
        assert kind != "dxf" or b"EOF" in got[-20:], "the DXF has no end"
        sizes.append(f"{kind} {len(got) // 1000} kB")
    return ", ".join(sizes)


def plan(name):
    read = json.loads(call("/api/read", {}, [("file", name, example(name))]))
    held = {"items": read["items"], "mm_per_unit": read["scale"]["mm_per_unit"]}
    drawing = [("drawing", "d.json", json.dumps(held).encode())]
    out = []
    for kind in ("dxf", "dwg"):
        got = call("/api/export/dxf", {"kind": kind}, drawing)
        assert got.startswith(BEGIN.get(kind, b"")), f"{kind} is not right"
        out.append(f"{kind} {len(got) // 1000} kB")
    if name == "flat.pdf":  # a drawing that was a DWG opens again
        again = json.loads(call("/api/read", {}, [("file", "a.dwg", got)]))
        assert len(again["items"]) > 50, "the DWG came back empty"
    model = json.loads(call("/api/export/model", {"wall_height_m": "3"}, drawing))
    assert call("/api/export/sheets", {"project": "Check"}, drawing).startswith(b"%PDF")
    assert call("/api/export/boq", {"project": "Check"}, drawing).startswith(b"PK")
    return f"{len(read['items'])} parts, {model['door_count']} doors, " + ", ".join(out)


def editor():
    """The plan editor: a sentence, its effect, a letter, a marked print, layouts, checks."""
    pdf = example("house.pdf")
    read = json.loads(call("/api/read", {}, [("file", "house.pdf", pdf)]))
    held = json.dumps({"items": read["items"], "mm_per_unit": read["scale"]["mm_per_unit"]})
    now = json.loads(call("/api/edit/start", {}, [("drawing", "d.json", held.encode())]))
    form = {"token": now["token"], "version": now["version"]}
    about = json.dumps({"units": "mm", "type": "pdf", "proven": True})
    said = json.loads(call("/api/edit/say", {**form, "text": "make the toilet door 1000 wide"}))
    ops = json.dumps(said["steps"])
    assert said["steps"], "the sentence was not understood"
    effect = json.loads(call("/api/edit/impact", {**form, "change": ops, "about": about}))
    assert effect["ok"], "no effect was measured"
    marks = json.loads(call("/api/edit/marks", form, [
        ("file", "house-marked.jpg", example("house-marked.jpg")),
        ("plan_file", "house.pdf", pdf)]))
    marks |= json.loads(call("/api/edit/marks/hold",
                             {**form, "groups": json.dumps(marks["groups"])}))
    good = sum(bool(f["ops"] or f["choices"]) for f in marks["fixes"])
    assert good >= 4, f"only {good} of 6 marks were read"
    letter = json.loads(call("/api/edit/letter", {
        "text": "1. Side margin of 2.5 m is shown, 3.0 m is required."}))
    assert len(letter["objections"]) == 1, "the letter was not read"
    call("/api/edit/audit", {**form, "about": about})
    after = json.loads(call("/api/edit/apply", {**form, "change": ops}))
    assert after["version"] != now["version"], "the change was not made"
    return f"{good} of 6 marks read, letter, checks and a change"


def whole_building():
    floors = []
    for name in ("house-ground.pdf", "house-first.pdf"):
        read = json.loads(call("/api/read", {}, [("file", name, example(name))]))
        floors.append({"name": name[6:-4], "items": read["items"], "box": read["areas"][0]["box"],
                       "mm_per_unit": read["scale"]["mm_per_unit"]})
    made = json.loads(call("/api/building", {}, [
        ("floors", "f.json", json.dumps(floors).encode())]))
    storeys = made["ifc"].count("IFCBUILDINGSTOREY(")
    assert made["ifc"].startswith("ISO-10303-21;") and storeys >= 2, "the IFC is not right"
    return f"{len(made['floors'])} floors, IFC {len(made['ifc']) // 1000} kB"


def cost():
    read = json.loads(call("/api/read", {}, [("file", "house.pdf", example("house.pdf"))]))
    held = {"items": read["items"], "mm_per_unit": read["scale"]["mm_per_unit"]}
    drawing = [("drawing", "d.json", json.dumps(held).encode())]
    assert call("/api/cost/floor", {"kind": "xlsx"}, drawing).startswith(b"PK")
    made = json.loads(call("/api/cost/floor", {}, drawing))
    assert made, "no estimate came"
    return f"{len(json.loads(call('/api/cost/rates'))['items'])} rates, estimate made"


def project():
    listed = json.loads(call("/api/project"))
    return f"{len(listed) if isinstance(listed, list) else len(listed.get('projects', []))} kept"


def junction():
    data = json.loads(call("/api/roads/sample"))
    body = {"place": data["place"], "options": data["options"][:1],
            "counts": [{"car": 200}] * len(data["place"]["arms"])}
    job = json.loads(call("/api/roads/compare", body=body))["job"]
    for _ in range(300):
        state = json.loads(call(f"/api/roads/compare/{job}"))
        if state["results"] or state["error"]:
            break
        time.sleep(0.5)
    assert not state["error"] and state["results"], state["error"]
    return "simulated"


def video():
    """A test picture has no vehicles: this only shows that a video opens and is gone through."""
    film = (Path(__file__).parent / "check.webm").read_bytes()
    request = urllib.request.Request(BASE + "/api/roads/video", data=film)
    with urllib.request.urlopen(request, timeout=60) as reply:
        name = json.loads(reply.read())["video"]
    url = f"/api/roads/video/{name}"
    line = {"arm": 0, "a": [0.5, 0.1], "b": [0.5, 0.9], "into": [1, 0]}
    place = json.loads(call("/api/roads/sample"))["place"]
    job = json.loads(call(url + "/count", body={"place": place, "lines": [line]}))["job"]
    for _ in range(240):
        state = json.loads(call(f"/api/roads/compare/{job}"))
        if state["results"] or state["error"]:
            break
        time.sleep(0.5)
    assert not state["error"] and state["results"], state["error"]
    urllib.request.urlopen(urllib.request.Request(BASE + url, method="DELETE"), timeout=30).close()
    return f"{state['results']['minutes']} minutes gone through"


def main():
    pages = ("", "plan", "roads", "compare", "plot", "parking", "landuse", "walk", "green", "worth",
             "growth", "demand", "transit", "layout",
             "survey", "street", "highway", "scheme", "details", "audit", "update", "approval",
             "rules", "site", "marking", "water", "gis", "people", "swept", "storm", "daylight",
             "noise", "vastu", "solar", "schedule", "needs", "spaces", "air", "complete",
             "accidents", "signals", "streets", "energy", "cooling",
             "structure")
    for _ in range(60):  # it may just be starting
        try:
            call("/", limit=2)
            break
        except OSError:
            time.sleep(0.5)
    else:
        print("No plan2cad answers at", BASE)
        return True
    step("pages", lambda: f"{sum(b'plan2cad' in call('/' + p) for p in pages)} of {len(pages)}")
    step("plan from PDF", lambda: plan("flat.pdf"))
    step("plan from a photo", lambda: plan("house-photo.jpg"))
    step("plan editor", editor)
    step("whole building in 3D", whole_building)
    step("licence", lambda: "ok" if json.loads(call("/api/licence"))["ok"] else 1 / 0)
    file = "file"
    step("approval", lambda: tool("/api/approval", [(file, "house-ground.pdf"),
         ("first", "house-first.pdf")], ("pdf", "dxf", "dwg", "xlsx", "portal"),
         width=12, depth=20))
    step("rules", lambda: tool("/api/rules", [(file, "flat-wrong.pdf")], ("pdf", "dxf"),
                               width=16, depth=15))
    step("mistakes", lambda: tool("/api/audit", [(file, "flat-mistakes.pdf")], ("pdf", "dxf")))
    step("details", lambda: tool("/api/details", [(file, "flat.pdf")], ("pdf", "dxf")))
    step("cost of a floor", cost)
    step("one project for all tools", project)
    step("water and tanks", lambda: tool("/api/water", [], ("pdf", "dxf"), homes=8))
    step("people", lambda: tool("/api/people", [(file, "census.csv")], ("pdf", "xlsx"), area=25))
    step("services for the people", lambda: tool("/api/needs", [], ("pdf", "xlsx"),
                                                 people=150000))
    step("signals", lambda: tool("/api/signals", [(file, "signals.csv")], ("pdf", "dxf", "xlsx")))
    step("cost of streets", lambda: tool("/api/streets", [(file, "streets.csv")],
                                         ("pdf", "dxf", "xlsx"), bitumen=50000, emulsion=45000))
    step("accidents", lambda: tool("/api/accidents", [(file, "accidents.csv"),
         ("plan", "accident-roads.dxf")], ("pdf", "dxf", "xlsx")))
    step("shared parking", lambda: tool("/api/spaces", [], ("pdf", "xlsx"),
                                        uses="Offices, 4000, 2\nCinema, 2000, 3"))
    step("wind through the rooms", lambda: tool("/api/air", [(file, "flat.pdf")], ("pdf", "xlsx")))
    step("a set of drawings", lambda: tool("/api/complete", [("files", "approval-set.pdf")],
                                           ("pdf", "xlsx")))
    step("swept path", lambda: tool("/api/swept", [(file, "yard.dxf")], ("pdf", "dxf"),
                                    vehicle="refuse"))
    step("storm water", lambda: tool("/api/storm", [(file, "drains.xlsx")], ("pdf", "dxf", "xlsx")))
    step("vastu", lambda: tool("/api/vastu", [(file, "flat.pdf")], ("pdf", "dxf"), north=20))
    step("daylight", lambda: tool("/api/daylight", [(file, "flat.pdf")], ("pdf", "dxf")))
    step("heat through walls and windows", lambda: tool("/api/energy", [(file, "flat.pdf")],
                                                        ("pdf", "dxf", "xlsx")))
    step("structure", lambda: tool("/api/structure", [(file, "flat.pdf")],
                                   ("pdf", "dxf", "xlsx", "dae")))
    step("cooling", lambda: tool("/api/cooling", [(file, "flat.pdf")], ("pdf", "dxf", "xlsx")))
    step("noise", lambda: tool("/api/noise", [(file, "street-noise.dxf")], ("pdf", "dxf"), wall=3))
    step("solar panels", lambda: tool("/api/solar", [], ("pdf", "dxf", "xlsx")))
    step("schedule", lambda: tool("/api/schedule", [(file, "programme.xlsx")],
                                  ("pdf", "xlsx", "xml", "ics"), crews="Masons, 2"))
    step("map files", lambda: tool("/api/gis", [(file, "plots.geojson")],
                                   ("pdf", "dxf", "xlsx", "geojson", "shp", "gpkg")))
    step("plot", lambda: tool("/api/plot", [], ("pdf", "dxf")))
    step("worth of a plot", lambda: tool("/api/worth", [], ("pdf", "dxf", "xlsx"),
                                         uses="Flats, 65000, 28000, 65"))
    step("parking", lambda: tool("/api/parking", [], ("pdf", "dxf", "xlsx"), every=8.2))
    step("land use", lambda: tool("/api/landuse", [], ("pdf", "dxf", "xlsx"), lat=23.0262,
                                  lon=72.5535))
    step("walking and public transport", lambda: tool(
        "/api/walk", [], ("pdf", "dxf", "xlsx"), lat=23.0262, lon=72.5535,
        services="Bus, 101, 6, 320 m"))
    step("green within a walk", lambda: tool("/api/green", [], ("pdf", "dxf", "xlsx"), lat=23.0262,
                                             lon=72.5535))
    step("buses and trains", lambda: tool("/api/transit", [], ("pdf", "dxf", "xlsx"), lat=23.03,
                                          lon=72.58))
    step("traffic of a town", lambda: tool("/api/demand", [], ("pdf", "dxf", "xlsx"), lat=23.03,
                                           lon=72.58, reach=2))
    step("growth of a town", lambda: tool("/api/growth", [], ("pdf", "dxf", "xlsx"), lat=23.03,
                                          lon=72.58, reach=5))
    step("layout", lambda: tool("/api/layout", [], ("pdf", "dxf", "xlsx")))
    step("survey", lambda: tool("/api/survey", [(file, "survey.csv")], ("pdf", "dxf")))
    step("scheme", lambda: tool("/api/scheme", [(file, "village.dxf"), ("owners", "owners.csv")],
                                ("pdf", "dxf", "xlsx")))
    step("street", lambda: tool("/api/street", [], ("pdf", "dxf")))
    step("road design", lambda: tool("/api/highway", [(file, "new-road.csv"),
         ("line", "new-road-line.csv")], ("pdf", "dxf", "dwg", "xlsx", "dae")))
    step("compare", lambda: tool("/api/compare", [("old", "old.dxf"), ("new", "new.dxf")],
                                 ("pdf", "dxf", "xlsx")))
    step("update", lambda: tool("/api/update", [("old", "set-old.dxf"), ("new", "set-new.dxf"),
         ("others", "set-electrical.dxf"), ("others", "set-furniture.dxf")], ("zip",)))
    road = [(file, "road.dxf", example("road.dxf"))]
    step("lane marking", lambda: ", ".join(
        f"{k} {len(call('/api/lanes/export', {'kind': k}, road)) // 1000} kB"
        for k in ("pdf", "dxf", "xlsx")))
    step("junction with traffic", junction)
    step("count from a video", video)
    step("site, with the map", lambda: tool("/api/site", [], ("pdf",), lat=23.0262, lon=72.5535))
    print("all good" if not bad else f"NOT good: {', '.join(bad)}")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
