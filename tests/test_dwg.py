"""A DWG is only given out when nothing is lost, and good ones are not refused."""

import io

import ezdxf
import pytest

from plan2cad import dwg
from plan2cad.model import DrawingError


def _drawing(end="\n") -> bytes:
    doc = ezdxf.new("R2000")
    space = doc.modelspace()
    for name in ("HATCH", "Hatch", "0", "W\u00e4nde"):
        space.add_lwpolyline([(0, 0), (4, 0), (4, 3)], dxfattribs={"layer": name})
    space.add_polyline2d([(0, 0), (1, 1), (2, 0)], dxfattribs={"layer": "OLD"})
    doc.blocks.new("DOOR").add_line((0, 0), (1, 0), dxfattribs={"layer": "LEAF"})
    space.add_blockref("DOOR", (2, 2), dxfattribs={"layer": "0"}).add_attrib("NO", "D1", (2, 2))
    doc.layout("Layout1").add_line((0, 0), (1, 1), dxfattribs={"layer": "SHEET"})
    text = io.StringIO()
    doc.write(text)
    return text.getvalue().replace("\n", end).encode(doc.output_encoding, "dxfreplace")


@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_every_object_is_counted_once_on_its_layer(end):
    count = dwg._census(_drawing(end))
    assert count["LWPOLYLINE", "hatch"] == 2  # CAD takes HATCH and Hatch as one layer
    assert count["POLYLINE", "old"] == count["INSERT", "0"] == 1
    assert sum(count.values()) == 6  # no corner points, no block contents, nothing on a sheet


def test_layers_used_without_being_listed_are_added():
    made = dwg._all_layers(_drawing())
    listed = {dwg._name(layer) for section, kind, layer, _ in dwg._objects(made)
              if section == "TABLES" and kind == "LAYER"}
    assert {"hatch", "old", "leaf", "sheet"} <= listed
    assert dwg._all_layers(made) is made


@pytest.mark.skipif(not dwg.available(), reason="LibreDWG is not installed")
def test_two_spellings_of_a_layer_do_not_stop_a_dwg():
    assert dwg.from_dxf(_drawing())[:2] == b"AC"


def test_a_dwg_that_lost_something_is_not_given_out(monkeypatch):
    whole = _drawing()
    short = ezdxf.new("R2000")
    text = io.StringIO()
    short.write(text)
    monkeypatch.setattr(dwg, "_convert", lambda *a: b"AC1015" + bytes(600))
    monkeypatch.setattr(dwg, "to_dxf", lambda made: text.getvalue().encode())
    with pytest.raises(DrawingError, match="6 objects would be lost"):
        dwg.from_dxf(whole)


def test_exact_colours_have_a_near_numbered_one():
    """A DWG of this kind holds numbers only: pale fills came out black."""
    assert dwg.plain_color((255, 255, 255)) == 255  # not 7, which is black on white paper
    assert dwg.plain_color((57, 67, 79)) in (250, 251)
    assert dwg.plain_color((250, 5, 5)) == 10
    red, blue, green = (ezdxf.colors.aci2rgb(dwg.plain_color(c)) for c in (
        (246, 212, 205), (208, 225, 245), (205, 238, 214)))
    assert red.r > max(red.g, red.b) and blue.b > max(blue.r, blue.g)
    assert green.g > max(green.r, green.b)


def test_only_the_colours_change_and_a_layer_that_is_off_stays_off():
    doc = ezdxf.new("R2010")
    off = doc.layers.add("OFF")
    off.rgb = (57, 67, 79)
    off.off()
    space = doc.modelspace()
    pale = space.add_hatch(color=256)
    pale.rgb = (253, 240, 223)
    pale.paths.add_polyline_path([(0, 0), (4, 0), (4, 3)], is_closed=True)
    space.add_line((0, 0), (5, 5), dxfattribs={"color": 3})
    space.add_circle((1, 1), 2).rgb = (250, 5, 5)
    text = io.StringIO()
    doc.write(text)
    made = ezdxf.read(io.StringIO(dwg._plain_colors(text.getvalue().encode()).decode()))
    assert [e.dxf.color for e in made.modelspace()] == [255, 3, 10]
    assert all(e.rgb is None for e in made.modelspace())
    assert made.layers.get("OFF").is_off() and abs(made.layers.get("OFF").dxf.color) in (250, 251)
