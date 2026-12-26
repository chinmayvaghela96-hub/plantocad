"""The short way of reading a sound CAD file, and that nothing else takes it."""

import io

import ezdxf
import pytest

from plan2cad import dxf_reader
from plan2cad.cad_export import layout_dxf


def saved(doc) -> bytes:
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode(doc.output_encoding)


def drawing(units=4, text="HALL"):
    doc = ezdxf.new("R2010")
    doc.units = units
    doc.layers.add("WALL")
    space = doc.modelspace()
    space.add_line((0, 0), (4000, 0), dxfattribs={"layer": "WALL"})
    space.add_text(text, dxfattribs={"layer": "NOTES", "insert": (10, 20)})
    return doc


def words(doc):
    return [e.dxf.text for e in doc.modelspace().query("TEXT")]


def test_a_sound_file_takes_the_short_way_and_says_the_same():
    content = saved(drawing())
    short, careful = dxf_reader._plain(content), ezdxf.recover.read(io.BytesIO(content))[0]
    assert short is not None
    assert dxf_reader.read_doc(short) == dxf_reader.read_doc(careful)
    assert dxf_reader.read_doc(dxf_reader.opened(content))["items"]


def test_windows_line_ends_change_nothing():
    content = saved(drawing())
    windows = content.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    assert dxf_reader.read_doc(dxf_reader.opened(windows)) == dxf_reader.read_doc(
        dxf_reader.opened(content))


def test_a_file_without_units_is_never_given_some():
    content = saved(drawing())
    text = content.decode().replace("\r\n", "\n")
    assert "$INSUNITS\n 70\n4\n" in text
    bare = text.replace("  9\n$INSUNITS\n 70\n4\n", "").encode()
    assert dxf_reader._plain(bare) is None
    assert dxf_reader.opened(bare).modelspace()


def test_coded_letters_are_read():
    content = saved(drawing(text="XQX")).replace(b"XQX", rb"\U+0AB0\U+0AB8")
    assert words(dxf_reader.opened(content)) == ["\u0ab0\u0ab8"]


def test_a_coded_line_break_goes_the_careful_way():
    content = saved(drawing(text="XQX")).replace(b"XQX", rb"A\U+000AB")
    assert dxf_reader._plain(content) is None
    assert dxf_reader.opened(content).modelspace()


def test_a_binary_file_is_read_too():
    out = io.BytesIO()
    drawing().write(out, fmt="bin")
    assert dxf_reader._plain(out.getvalue()) is None
    assert words(dxf_reader.opened(out.getvalue())) == ["HALL"]


@pytest.mark.parametrize("cut", [0.3, 0.6, 0.9])
def test_a_cut_off_file_is_mended_or_refused(cut):
    content = saved(drawing())
    part = content[: int(len(content) * cut)]
    assert dxf_reader._plain(part) is None
    try:
        dxf_reader.load(part)
    except dxf_reader.DrawingError:
        pass


def test_every_reader_of_cad_files_uses_it():
    from plan2cad import dwg
    from plan2cad.site import portal

    content = saved(drawing())
    assert dwg.opened is portal.opened is dxf_reader.opened
    assert "WALL" in portal.names_of(content, "layers.dxf")
    with pytest.raises(Exception, match="(?i)wall|line"):
        layout_dxf(saved(ezdxf.new("R2010")))
