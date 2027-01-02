"""The figures that the tools share, and how they follow from each other."""

import math

from ..model import DrawingError
from ..site import rules, water
from ..urban import needs
from .core import Book, Fact, Module

PLACES = tuple(k for k in rules.PLACES if k != "own")
PLINTH = 0.45  # as in the plot tool

FACTS = [
    Fact("plot.place", "Rule book", kind="choice", choices=PLACES, scale="plot"),
    Fact("plot.zone", "Zone", kind="text", scale="plot"),
    Fact("plot.area", "Area of the plot", "sq m", low=1, high=1e8, digits=1, scale="plot"),
    Fact("plot.road", "Road in front", "m wide", low=1, high=200, digits=1, scale="plot"),
    Fact("rules.fsi", "FSI with the plot", low=0, high=100, digits=2, scale="plot"),
    Fact("rules.fsi_most", "Most FSI, with what is paid for", low=0, high=100, digits=2,
         scale="plot"),
    Fact("rules.floor_area", "Most floor area", "sq m", scale="plot"),
    Fact("rules.height", "Most height", "m", low=0, high=1000, digits=1, scale="plot"),
    Fact("rules.left", "Floor area still free", "sq m", low=-1e12, scale="plot"),
    Fact("rules.common", "Common plot", "sq m", digits=1, scale="plot"),
    Fact("building.use", "Use", kind="choice", choices=tuple(rules.USES)),
    Fact("building.floors", "Floors", low=1, high=200),
    Fact("building.storey", "Floor to floor", "m", low=2, high=12, digits=2),
    Fact("building.homes", "Homes", low=0, high=1e6),
    Fact("building.toilets", "Toilets in a home", low=1, high=20),
    Fact("building.floor_area", "Area of one floor", "sq m", low=1, high=1e7, digits=1,
         scale="floor"),
    Fact("building.built", "Area of all floors", "sq m", digits=1),
    Fact("building.height", "Height", "m", low=0, high=3000, digits=2),
    Fact("building.fsi", "FSI used", low=0, high=1e6, digits=2),
    Fact("parking.area", "Parking needed", "sq m", digits=1),
    Fact("parking.cars", "Cars needed", "cars"),
    Fact("parking.scooters", "Two-wheelers needed", "two-wheelers"),
    Fact("people.home", "People in a home", low=0.5, high=50, digits=1),
    Fact("people.residents", "People who live here"),
    Fact("people.town", "Size of the town", kind="choice", choices=tuple(water.TOWNS)),
    Fact("water.day", "Water in a day", "litres"),
    Fact("water.above", "Upper tank", "litres"),
    Fact("water.below", "Lower tank", "litres"),
    Fact("water.sewage", "Sewage in a day", "litres"),
    Fact("cost.floor", "Walls, finishes and openings of one floor, without tax", "₹",
         scale="floor"),
    Fact("cost.gst", "GST", "%", low=0, high=50, digits=1),
    Fact("cost.building", "The same for all floors, with tax", "₹"),
    Fact("cost.other", "Other costs, with tax", "₹"),
    Fact("cost.project", "Cost of the whole project so far, with tax", "₹"),
    Fact("people.forecast", "People in the last year looked at", "people", low=0, high=1e12,
         scale="city"),
    Fact("people.year", "That year", low=1, high=9999, scale="city"),
    Fact("people.homes", "Homes they need", "homes", scale="city"),
    Fact("town.water", "Water the town has to make", "MLD", low=0, digits=2, scale="city"),
    Fact("town.sewage", "Sewage of the town", "MLD", low=0, digits=2, scale="city"),
    Fact("town.waste", "Waste of the town in a day, at most", "tonnes", low=0, digits=1,
         scale="city"),
    Fact("town.beds", "Hospital beds", "beds", low=0, scale="city"),
    Fact("town.services", "Land for services, at most", "hectares", low=0, digits=1,
         scale="city"),
    Fact("storm.peak", "Rain that runs off at most", "litres/s", digits=1, scale="plot"),
    Fact("storm.tank", "Rain to hold back", "cu m", digits=1, scale="plot"),
    Fact("solar.panels", "Solar panels", low=0, high=100_000),
    Fact("solar.watts", "Power of a panel", "W", low=1, high=100_000),
    Fact("solar.yield", "Units a year for each kWp", "kWh", low=0, high=10_000),
    Fact("solar.kwp", "Solar power", "kWp", digits=2),
    Fact("solar.kwh", "Solar electricity in a year", "kWh"),
    Fact("energy.retv", "Heat through walls and windows (RETV)", "W/sq m", low=0, high=1000,
         digits=1),
    Fact("energy.openable", "Windows that open, of the carpet area", "%", low=0, high=1000,
         digits=2),
    Fact("energy.wall_u", "Mean U value of walls and windows", "W/sq m K", low=0, high=20,
         digits=2),
    Fact("structure.concrete", "Concrete of the frame", "cu m", digits=1, scale="building"),
    Fact("structure.steel", "Steel of the frame", "kg", scale="building"),
    Fact("structure.columns", "Columns", "columns", scale="building"),
    Fact("cooling.load", "Cooling of the floor on a hot day", "kW", digits=1, scale="floor"),
    Fact("cooling.tons", "Air conditioners together", "TR", digits=1, scale="floor"),
    Fact("safety.accidents", "Accidents in the period", "accidents"),
    Fact("safety.killed", "Killed in them", "people"),
    Fact("safety.spots", "Places that would count as black spots", "places"),
    Fact("signal.junctions", "Junctions with signals", "junctions"),
    Fact("signal.wait", "Lost by a driver at a signal, worst period", "s", digits=1),
    Fact("signal.wave", "Green wave in every period, at least", "s"),
    Fact("streets.long", "Streets to build", "m", scale="city"),
    Fact("streets.cost", "Cost of the streets without tax", "₹", scale="city"),
    Fact("walk.bus", "Walk to the nearest bus stop", "m", scale="near"),
    Fact("walk.station", "Walk to the nearest station", "m", scale="near"),
    Fact("walk.school", "Walk to the nearest school", "m", scale="near"),
    Fact("walk.health", "Walk to the nearest hospital or clinic", "m", scale="near"),
    Fact("walk.market", "Walk to the nearest market or grocery", "m", scale="near"),
    Fact("walk.park", "Walk to the nearest park", "m", scale="near"),
    Fact("green.each", "Park for each person", "sq m", digits=2, scale="near"),
    Fact("green.reach", "People with a park near", "%", high=100, scale="near"),
    Fact("traffic.hours", "Time of all vehicles in the busiest hour", "PCU h", scale="city"),
    Fact("traffic.speed", "Mean speed on main roads, busiest hour", "km/h", 1, scale="city"),
    Fact("traffic.full", "Main roads over their capacity", "km", 1, scale="city"),
    Fact("transit.near", "People near a bus or train stop", "%", 1, scale="city"),
    Fact("transit.reach45", "People within 45 minutes by bus and train", "people", scale="city"),
    Fact("transit.vehicles", "Buses and trains needed", "vehicles", scale="city"),
    Fact("growth.built", "Built land of the town, 2020", "ha", scale="city"),
    Fact("growth.land", "New built land that is expected", "ha", scale="city"),
    Fact("growth.people", "People in and around the town, 2020", "people", scale="city"),
    Fact("transit.index", "Public transport, index of London's method", digits=2, scale="near"),
    Fact("transit.level", "Level of public transport, 0 to 6b", kind="text", scale="near"),
    Fact("worth.land", "Left for the land by the best use", "₹", low=-1e13, scale="plot"),
    Fact("schedule.days", "Days to build, by the calendar", "days", low=1, high=100_000),
]


def _rules(v: dict) -> dict:
    place, use = rules.PLACES[v["plot.place"]], v.get("building.use", rules.FLATS)
    if use not in place.uses:
        raise DrawingError(f"The rules of {place.name} are not known for this use.")
    zone, first = v.get("plot.zone", ""), next(iter(place.fsi))
    note = "" if zone in place.fsi else f"Zone {first} was taken" + (
        f": {place.name} has no zone “{zone}” here" if zone else ", because none was chosen")
    zone = zone if zone in place.fsi else first
    if "building.use" not in v:
        note = "; ".join(filter(None, (note, "flats were taken")))
    area, road = v["plot.area"], v["plot.road"]
    base, most, clause = rules.fsi(place, zone, road, area, use)
    limit, why = rules.most_height(place, use, road)
    if most >= rules.FREE:
        note = "; ".join(filter(None, (note, "only money, height and margins limit it")))
    said = "; ".join(filter(None, (f"{place.code}, {clause}", note)))
    return {"rules.fsi": (base, said), "rules.fsi_most": (most, said),
            "rules.floor_area": (area * most, said),
            "rules.height": (limit, f"{place.code}, {why}")}


def _size(v: dict) -> dict:
    built = v["building.floor_area"] * v["building.floors"]
    out = {"building.built": (built, "All floors taken as large as the one measured")}
    storey = v.get("building.storey", 3.0)
    out["building.height"] = (PLINTH + storey * v["building.floors"], "With a plinth of 0.45 m" + (
        "" if "building.storey" in v else " and 3 m from floor to floor, both assumed"))
    if "plot.area" in v:
        out["building.fsi"] = (built / v["plot.area"], "Every floor is counted in full: lifts, "
                               "stairs and parking that the rules leave out are still in it")
    return out


def _room(v: dict) -> dict:
    left = v["rules.floor_area"] - v["building.built"]
    return {"rules.left": (left, "More is planned than the FSI allows" if left < 0 else "")}


def _common(v: dict) -> dict:
    need, why = rules.common_plot(rules.PLACES[v["plot.place"]], v["plot.area"],
                                  v["building.height"], v.get("building.use", rules.FLATS))
    return {"rules.common": (need, why)}


def _parking(v: dict) -> dict:
    got = rules.parking(rules.PLACES[v["plot.place"]], v["building.use"], v["plot.area"],
                        v["building.built"], v["building.floor_area"])
    if not got:
        raise DrawingError("The parking rules of this place are not in the program.")
    note = "; ".join(filter(None, (got["clause"], got.get("how", ""))))
    return {f"parking.{k}": (float(got[k]), note) for k in ("area", "cars", "scooters")
            if k in got}


def _water(v: dict) -> dict:
    per = v.get("people.home", 5.0)
    town = v.get("people.town", "large")
    f = water.solve(water.Wish(homes=v["building.homes"], people=per, town=town,
                               toilets=v.get("building.toilets", 1)))
    guess = "; ".join(t for k, t in (("people.home", "5 people in a home, assumed"), (
        "people.town", "a town above 1 lakh people, assumed"), (
        "building.toilets", "one toilet in a home, assumed")) if k not in v)
    said = "; ".join(filter(None, (f"{f.rate:g} litres a person, IS 1172:1993", guess)))
    return {"people.residents": (f.residents, f"{per:g} in a home" + (
                "" if "people.home" in v else ", assumed")),
            "water.day": (f.total, said),
            "water.above": (f.above, "SP 35:1987, from the water in a day"),
            "water.below": (f.below, "One day's water, SP 35:1987"),
            "water.sewage": (f.sewage, "80% of the water, assumed")}


def _cost(v: dict) -> dict:
    gst = v.get("cost.gst", 18.0)
    return {"cost.building": (
        math.floor(v["cost.floor"] * v["building.floors"] * (1 + gst / 100) + 0.5),
        "All floors taken like the one measured. No foundations, columns, slabs, steel, wiring or "
        "plumbing" + ("" if "cost.gst" in v else ". GST of 18% assumed"))}


def _sum(v: dict) -> dict:
    gst, total, said = v.get("cost.gst", 18.0), v["cost.building"], ["the building"]
    if "streets.cost" in v:
        total += math.floor(v["streets.cost"] * (1 + gst / 100) + 0.5)
        said.append("the streets")
    if "cost.other" in v:
        total += v["cost.other"]
        said.append("the other costs that were typed")
    return {"cost.project": (total, f"With tax: {', '.join(said)}. What a part leaves out is left "
                             "out here too")}


def _homes(v: dict) -> dict:
    size = v.get("people.home", 5.0)
    return {"people.homes": (math.ceil(v["people.forecast"] / size), "One home for each family" + (
        "" if "people.home" in v else " of 5, assumed"))}


def _town(v: dict) -> dict:
    s = needs.services(v["people.forecast"])
    return {"town.water": (s.made, "135 litres a person and 15% lost in the pipes, assumed"),
            "town.sewage": (s.sewage, "80% of the water used, assumed"),
            "town.waste": s.waste[1],
            "town.beds": (math.ceil(s.beds), "5 days for each stay, 80% of the beds filled")}


def _solar(v: dict) -> dict:
    if v["solar.panels"] != int(v["solar.panels"]):
        raise DrawingError("Type a whole number of panels.")
    kwp = v["solar.panels"] * v["solar.watts"] / 1000
    return {"solar.kwp": kwp, "solar.kwh": (
        kwp * v["solar.yield"], "Lay the panels out again when their place or number changes: "
        "shadows are other ones then")}


MODULES = [
    Module("rules", "Building rules", ("plot.place", "plot.area", "plot.road"),
           ("rules.fsi", "rules.fsi_most", "rules.floor_area", "rules.height"), _rules,
           ("plot.zone", "building.use"), "State regulations, each figure with its clause",
           "The authority decides"),
    Module("size", "Size of the building", ("building.floor_area", "building.floors"),
           ("building.built", "building.height", "building.fsi"), _size,
           ("building.storey", "plot.area")),
    Module("left", "What is still free", ("rules.floor_area", "building.built"), ("rules.left",),
           _room),
    Module("common", "Common plot", ("plot.place", "plot.area", "building.height"),
           ("rules.common",), _common, ("building.use",), "State regulations"),
    Module("parking", "Parking", ("plot.place", "plot.area", "building.use", "building.built",
                                  "building.floor_area"),
           ("parking.area", "parking.cars", "parking.scooters"), _parking, (),
           "State regulations"),
    Module("water", "Water and tanks", ("building.homes",),
           ("people.residents", "water.day", "water.above", "water.below", "water.sewage"), _water,
           ("people.home", "people.town", "building.toilets"), "IS 1172:1993, SP 35:1987",
           "A public health engineer"),
    Module("cost", "Cost of all floors", ("cost.floor", "building.floors"), ("cost.building",),
           _cost, ("cost.gst",), "", "A quantity surveyor"),
    Module("sum", "Cost of the whole project so far", ("cost.building",), ("cost.project",), _sum,
           ("streets.cost", "cost.other", "cost.gst"), "", "A quantity surveyor"),
    Module("homes", "Homes for the people to come", ("people.forecast",), ("people.homes",),
           _homes, ("people.home",), "", "A town planner"),
    Module("town", "Water, sewage, waste and beds of the town", ("people.forecast",),
           ("town.water", "town.sewage", "town.waste", "town.beds"), _town, (),
           "URDPFI Guidelines 2014", "A town planner"),
    Module("solar", "Solar panels", ("solar.panels", "solar.watts", "solar.yield"),
           ("solar.kwp", "solar.kwh"), _solar, (), "", "An electrical and a structural engineer"),
]
BOOK = Book(FACTS, MODULES)
NAMES = {"plot.place": {k: rules.PLACES[k].name for k in PLACES}, "building.use": rules.USES,
         "people.town": {k: t[0] for k, t in water.TOWNS.items()}}
