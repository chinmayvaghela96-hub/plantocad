"""Rooftop photovoltaic potential. Project entries can be added to the integrator's Book."""

from ..model import DrawingError
from ..project.core import Fact, Module

FACTS = (
    Fact("solar.panels", "Panels on the roof", "panels", low=1, high=5000),
    Fact("solar.watts", "Power per panel", "W", low=0.01, high=100000, digits=2),
    Fact("solar.monthly", "Monthly yield per installed kWp", kind="table"),
    Fact("solar.kwp", "Installed solar power", "kWp", digits=3),
    Fact("solar.kwh", "Solar electricity per year", "kWh", digits=2),
)


def _figures(v: dict) -> dict:
    count, months = v["solar.panels"], v["solar.monthly"]
    if int(count) != count:
        raise DrawingError("Enter a whole number of panels.")
    values = [m.get("yield") for m in months]
    if len(values) != 12 or any(isinstance(x, bool) or not isinstance(x, (int, float))
                                or not 0 <= x <= 1e5 for x in values):
        raise DrawingError("Give twelve monthly yields in kWh per installed kWp.")
    kwp = count*v["solar.watts"]/1000
    return {"solar.kwp": kwp, "solar.kwh": (kwp*sum(values),
            "Recalculate the monthly yields if panel positions or shadows change.")}


MODULE = Module("solar", "Solar potential", ("solar.panels", "solar.watts", "solar.monthly"),
                ("solar.kwp", "solar.kwh"), _figures, basis="Monthly specific yields",
                review="Electrical engineer and structural engineer")
