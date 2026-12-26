"""Writes the invented example files of the studies into plan2cad/static/examples."""

import csv
import io
import math
from pathlib import Path

import ezdxf
from openpyxl import Workbook

OUT = Path(__file__).parents[2] / "plan2cad" / "static" / "examples"

PLACES = [("Place", "X", "Y", "Ground", "Area", "Coefficient", "Minutes", "Invert"),
          ("P1", 0, 120, 52.4, 1800, 0.75, 8, 51.0), ("P2", 60, 120, 52.1, 1500, 0.75, 8, None),
          ("P3", 120, 120, 51.8, 1600, 0.7, 8, None), ("P4", 0, 60, 52.2, 2100, 0.6, 9, 50.8),
          ("P5", 60, 60, 51.9, 1700, 0.6, 9, None), ("P6", 120, 60, 51.5, 1300, 0.7, 8, None),
          ("P7", 120, 0, 51.1, 900, 0.8, 7, None), ("Outlet", 170, 0, 50.8, None, None, None, None)]
DRAINS = [("From", "To", "Fall 1 in"), ("P1", "P2", 150), ("P2", "P3", 150), ("P3", "P6", 150),
          ("P4", "P5", 150), ("P5", "P6", 150), ("P6", "P7", 180), ("P7", "Outlet", 180)]

WORKS = [("Code", "Work", "Days", "After", "Least", "Most", "Crew", "Earthwork", "Cost"),
         ("A", "Set out and dig", 8, "", 6, 13, "Diggers 1", "yes", 180000),
         ("B", "Footings", 10, "A", 9, 14, "Masons 2, Fitters 1", "", 420000),
         ("C", "Curing of footings", 7, "B", "", "", "", "", 5000),
         ("D", "Plinth and filling", 8, "C", 7, 12, "Masons 2", "", 260000),
         ("E", "Ground floor columns and slab", 18, "D", 15, 25, "Carpenters 2, Fitters 1", "",
          980000),
         ("F", "Curing and props, ground floor", 14, "E", "", "", "", "", 8000),
         ("G", "First floor columns and slab", 18, "E+7", 15, 25, "Carpenters 2, Fitters 1", "",
          960000),
         ("H", "Curing and props, first floor", 14, "G", "", "", "", "", 8000),
         ("I", "Brick walls, ground floor", 14, "F", 12, 20, "Masons 2", "", 340000),
         ("J", "Brick walls, first floor", 14, "H, I", 12, 20, "Masons 2", "", 330000),
         ("K", "Pipes and wires in the walls", 12, "I SS+5, J SS+4", 10, 18, "Plumbers 1", "",
          410000),
         ("L", "Plaster inside", 16, "J, K", 14, 24, "Masons 2", "", 300000),
         ("M", "Plaster outside", 12, "J", 10, 20, "Masons 2", "", 260000),
         ("N", "Floors and tiles", 18, "L", 15, 26, "Tilers 2", "", 620000),
         ("O", "Doors and windows", 10, "L", 8, 15, "Joiners 1", "", 540000),
         ("P", "Paint", 14, "M, N, O", 12, 20, "Painters 2", "", 280000),
         ("Q", "Fittings, tests and cleaning", 8, "P", 6, 12, "Plumbers 1", "", 350000)]

PEOPLE = [("Year", "People"), (1981, 41800), (1991, 58200), (2001, 79400), (2011, 104900)]


def book(name: str, **sheets) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(list(row))
        for column in ws.columns:
            ws.column_dimensions[column[0].column_letter].width = max(
                len(str(c.value or "")) for c in column) + 3
    wb.save(OUT / name)


def cad(name: str, closed: dict, open_: dict) -> None:
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.M
    space = doc.modelspace()
    for where, shut in ((closed, True), (open_, False)):
        for layer, shapes in where.items():
            doc.layers.add(layer)
            for points in shapes:
                space.add_lwpolyline(points, close=shut, dxfattribs={"layer": layer})
    doc.saveas(OUT / name)


def block(x, y, w, d):
    return [(x, y), (x + w, y), (x + w, y + d), (x, y + d)]


def main() -> None:
    book("drains.xlsx", Places=PLACES, Drains=DRAINS)
    book("programme.xlsx", Programme=WORKS)
    text = io.StringIO(newline="")
    csv.writer(text).writerows(PEOPLE)
    (OUT / "census.csv").write_text(text.getvalue(), encoding="utf-8", newline="")
    # A yard: in from the street, round the building to the loading place.
    bend = [(13 - 9 * math.cos(a), 30 + 9 * math.sin(a)) for a in
            (math.radians(5 * n) for n in range(19))]
    cad("yard.dxf", {"BUILDING": [block(12, 14, 26, 18)],
                     "PILLAR": [block(-0.6, 0, 0.6, 0.6), block(8.6, 0, 0.6, 0.6)]},
        {"PATH": [[(4, -10), *bend, (34, 39)]],
         "PLOT": [[(8.6, 0), (54, 0), (54, 46), (-4, 46), (-4, 0), (0, 0)]]})
    cad("street-noise.dxf", {"BUILDING": [
        *(block(x, 14, 22, 12) for x in (0, 30, 60, 100, 130)),
        *(block(x, -30, 18, 14) for x in (5, 35, 65, 105, 133)),
        *(block(x, 40, 22, 12) for x in (0, 30, 60, 100, 130))]},
        {"ROAD": [[(-40, 0), (200, 0)]], "ROAD-SIDE": [[(91, 6), (91, 90)]]})


if __name__ == "__main__":
    main()
