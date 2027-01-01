"""The estimate in Excel. Every rate stands once, on the sheet “Rates”: change it there and the
whole estimate follows. The same sheet can be read back as the rates of the office."""

from openpyxl.styles import Alignment, Font

from .. import boq
from .estimate import Estimate
from .materials import NOTES
from .options import NOTES as SAID
from .options import TITLES, Found


def to_xlsx(made: dict, found: Estimate, title: str, needs: dict | None = None,
            ways: Found | None = None) -> bytes:
    def more(book) -> None:
        _put(book, found, title)
        if needs and needs["needs"]:
            _materials(book.create_sheet("Materials", 2), needs)
        if ways:
            _ways(book.create_sheet("Alternatives", 3 if needs and needs["needs"] else 2), ways)

    return boq.to_xlsx(made, title, more=more)


def _materials(page, made: dict) -> None:
    page["A1"] = "Materials to buy"
    page["A1"].font = Font(size=14, bold=True)
    boq._row(page, 3, ["Material", "Unit", "In the work", "To buy", "More, %", "How it was found"],
             bold=True)
    row = 4
    for n in made["needs"]:
        boq._row(page, row, [n.name, n.unit, n.net, n.buy, f"=ROUND((D{row}/C{row}-1)*100,1)",
                             n.how])
        for column in (3, 4):
            page.cell(row, column).number_format = "#,##0.0"
        row += 1
    if made["laid"]:
        row += 1
        boq._row(page, row, ["Tiles by room", "Floor, sq m", "Whole", "Cut"], bold=True)
        for r in made["laid"]:
            row += 1
            boq._row(page, row, [boq._safe(r.name), round(r.area, 2), r.whole, r.cut])
        row += 1
    for text in (*made.get("notes", ()), *NOTES):
        row += 1
        page.cell(row, 1, text).alignment = Alignment(wrap_text=True, vertical="top")
        page.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
        page.row_dimensions[row].height = 32
    boq._widths(page, [30, 16, 14, 14, 10, 76])
    boq._print(page)


def _ways(page, found: Found) -> None:
    page["A1"] = "Other materials, and what they change"
    page["A1"].font = Font(size=14, bold=True)
    named = {(o.group, o.name): o.text.lower() for o in found.options}
    best = ", ".join(f"{TITLES[g].lower()}: {named[g, getattr(found.choice, g)]}"
                     for g in found.changed)
    page["A2"] = (f"Cheapest within the limits asked for: {best}. It saves Rs {found.saved:,.0f}."
                  if best else "Within the limits asked for nothing is cheaper.")
    boq._row(page, 4, ["Part", "Material", "Difference, Rs with tax", "U, W/(sq m K)",
                       "Weight, kg per sq m", "Within the limits", "What to know"], bold=True)
    for row, o in enumerate(found.options, 5):
        now = o.name == getattr(found.was, o.group)
        boq._row(page, row, [TITLES[o.group], o.text + (" (in the estimate)" if now else ""),
                             o.more, o.u and round(o.u, 2), o.weight and round(o.weight),
                             "Yes" if o.allowed else "No", " ".join(filter(None, (o.why, o.know)))])
        page.cell(row, 3).number_format = "+#,##0;-#,##0;0"
    row += 1
    for text in SAID:
        row += 1
        page.cell(row, 1, text).alignment = Alignment(wrap_text=True, vertical="top")
        page.merge_cells(start_row=row, start_column=1, end_row=row, end_column=7)
        page.row_dimensions[row].height = 32
    boq._widths(page, [14, 44, 16, 14, 14, 12, 70])
    boq._print(page)


def _put(book, found: Estimate, title: str) -> None:
    page, rates = book.create_sheet("Estimate", 0), book.create_sheet("Rates", 1)
    book.active = 0
    for other in book.worksheets:
        other.sheet_view.tabSelected = other is page
    used = {r.code: r for x in found.lines for r in x.rates}
    boq._row(rates, 1, ["Item no.", "Item", "Unit", "Rate", "Where it comes from"], bold=True)
    at = {}
    for row, r in enumerate(sorted(used.values(), key=lambda r: r.code), 2):
        boq._row(rates, row, [r.code, boq._safe(r.text), r.unit, r.rate, boq._safe(r.source)])
        rates.cell(row, 4).number_format = "#,##0.00"
        rates.cell(row, 4).fill = boq.FILL
        at[r.code] = f"Rates!$D${row}"
    boq._widths(rates, [12, 58, 8, 12, 70])
    rates.freeze_panes = "A2"
    boq._print(rates)

    page["A1"] = boq._safe(f"Estimate: {title}" if title else "Estimate")
    page["A1"].font = Font(size=14, bold=True)
    page["A2"] = "Rates stand on the sheet “Rates”. Change one there and everything here follows."
    boq._row(page, 4, ["No.", "Item", "Unit", "Quantity", "Rate", "Amount",
                       "Items of the rate book", "How it was measured"], bold=True)
    row, sums, letter = 5, [], 0
    for part in dict.fromkeys(x.part for x in found.lines):
        lines = [x for x in found.lines if x.part == part]
        page.cell(row, 1, chr(65 + letter)).font = Font(bold=True)
        page.cell(row, 2, part).font = Font(bold=True)
        row += 1
        first = row
        for n, x in enumerate(lines, 1):
            boq._row(page, row, [
                f"{chr(65 + letter)}{n}", boq._safe(x.text), x.unit, x.amount,
                "=" + "+".join(at[r.code] for r in x.rates) if x.rates else None,
                f'=IF(E{row}="","",ROUND(D{row}*E{row},2))',
                ", ".join(r.code for r in x.rates), boq._safe(x.how)])
            for column in (4, 5, 6):
                page.cell(row, column).number_format = (
                    "#,##0.0000" if column == 4 and x.amount < 1 else "#,##0.00")
            if not x.rates:
                page.cell(row, 5).fill = boq.FILL
            row += 1
        page.cell(row, 2, f"Total: {part}").font = Font(italic=True)
        cell = page.cell(row, 6, f"=SUM(F{first}:F{row - 1})")
        cell.number_format, cell.font = "#,##0.00", Font(italic=True)
        sums.append(f"F{row}")
        row, letter = row + 2, letter + 1
    net = row
    for text, formula in (("Total", "=" + ("+".join(sums) or "0")), ("GST, %", found.gst),
                          ("Total with GST", f"=ROUND(F{net}*(1+N(F{net + 1})/100),2)")):
        page.cell(row, 2, text).font = Font(bold=True)
        cell = page.cell(row, 6, formula)
        cell.number_format, cell.font = "#,##0.00", Font(bold=True)
        if text.startswith("GST"):
            cell.fill = boq.FILL
        row += 1
    row += 1
    for text in (*found.notes, found.not_in, "Measured automatically from the drawing. An estimate "
                 "for planning: a quantity surveyor or engineer has to check it before a tender."):
        page.cell(row, 2, text).alignment = Alignment(wrap_text=True, vertical="top")
        page.merge_cells(start_row=row, start_column=2, end_row=row, end_column=8)
        page.row_dimensions[row].height = 32
        row += 1
    boq._widths(page, [6, 54, 8, 12, 12, 15, 24, 50])
    page.freeze_panes = "A5"
    boq._print(page)
