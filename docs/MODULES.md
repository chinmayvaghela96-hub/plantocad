# How a feature is built

Both developers keep to this, so that the parts fit without being changed again.

## What a module is

1. **The method**: plain Python in its own file, no web, no global state. It takes numbers and
   shapes and gives a dataclass. Lengths in metres, areas in square metres, money in rupees, angles
   in degrees, unless a name says otherwise.
2. **The drawing**: a function that makes a `plan2cad.site.drawing.Drawing` from the result. Page,
   PDF, DXF, DWG, Excel and 3D come from that one object. Use `line`, `area`, `text`, `label`, `dim`,
   `check(ok, text, why)`, `table(title, head, rows)` and `notes`.
3. **The address**: `@router.post("/api/…")` through `site.api.answer`, like the other tools.
4. **The figures**: what others can use goes into the project (`plan2cad/project/`): a `Fact` for
   each figure and a `Module` with what it needs and what it gives. A change then flows on.

## Rules

- **No invented figure.** Every coefficient has its source in the code: standard, year, table or
  clause; paper; or "assumed, change it here". An assumption is an input with a default the user can
  see, never a number buried in a formula.
- **No copied text** from standards, papers or other programs. Facts and formulas are free, wording
  and code are not. New dependencies only with a licence that allows commercial use, and only after
  the integrator agrees. scipy is not available; numpy, shapely, networkx, ezdxf and openpyxl are.
- **Offline.** What needs the internet says so and works without it from a file.
- **Wrong input** raises `plan2cad.model.DrawingError` with one sentence that a person understands
  and can act on. No stack trace, no silent repair. NaN, infinity, zero, negative, empty, huge and
  damaged files are tested.
- **Untrusted files**: a size limit, a limit on what is unpacked, no `eval`, no path from a file.
- **Uncertainty is told**: what was assumed, how sure it is, what the method cannot see.
- **Engineers sign**: results in structure, electricity, fire, water, traffic and law name the
  professional who has to check them. Nothing promises an approval.
- **Tests** compare with figures from outside the program: worked examples of the standard or
  paper (cite them), hand calculations written out in the test, laws of nature (sum, symmetry,
  limits), and random cases against a slow and simple second method. No test may only repeat the
  formula it tests. No tuning on the test cases.
- **Speed**: an ordinary case under 1 s, or progress and a way to stop. Say what was measured.
- **Style**: ruff, 100 letters a line, types, short plain English like the rest of the program, few
  comments. Python 3.11.
- `docs/features.json` holds the state of every feature. “working” needs code, tests and proof.
