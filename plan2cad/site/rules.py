"""Building rules per place, as numbers. Every answer names the clause it comes from.

Gujarat: Comprehensive GDCR 2017 with the changes in force on 25 Nov 2026, from the state's own list
(townplanning.gujarat.gov.in): paid FSI at 30% of the land rate (2023), telecom rooms (Jul
2024), green building FSI (Sep 2024), the eight new city authorities (Jun 2025), distances to
electric lines (3 Nov 2026) and the uses not permitted in each zone (25 Nov 2026). The 12 m limit
for houses and the new stair widths of the July 2026 draft were not sanctioned: they are not here.
Hotels and head offices follow the state's own regulations of 6 Sep 2024, factories in registered
industrial parks the order of 20 Sep 2025.
Maharashtra: UDCPR 2020 as updated to 30 Jan 2025, from the copy that CIDCO publishes, outside
congested areas. Later changes for hotels, sport, slums and Navi Mumbai parking are not here.
Delhi: MPD-2047 plotted housing.
"""

import math
from dataclasses import dataclass, field

from ..model import DrawingError

GUJARAT = "CGDCR 2017, as amended to November 2026"
HOUSE, FLATS, SHOPS = "house", "flats", "shops"
FACTORY, PARK, HOTEL, OFFICE = "factory", "park", "hotel", "office"  # Gujarat only
USES = {HOUSE: "House or bungalow", FLATS: "Flats", SHOPS: "Shops or offices",
        FACTORY: "Factory or warehouse", PARK: "Factory in a registered industrial park",
        HOTEL: "Hotel, state rules of 2024", OFFICE: "Head office of one company, rules of 2024"}
UDCPR = "UDCPR 2020, as updated to 30 January 2025"
INF = float("inf")
STILT = 3.0  # parking floor under flats and shops
FREE = 99.0  # an FSI that only money, height and margins limit


@dataclass(frozen=True)
class Margins:
    front: float
    rear: float
    side: float
    sides: int  # how many of the sides need it
    any_side: bool = False  # the rear may be the one that is kept open
    clause: str = ""


@dataclass(frozen=True)
class Place:
    name: str
    code: str
    kind: str  # gujarat, maharashtra, delhi or own
    group: str = ""  # row of the Gujarat tables
    fsi: dict = field(default_factory=dict)  # zone: (base, most)
    wide: bool = True  # more FSI on roads of 36 m and wider
    works: tuple = (1.0, 1.0)  # FSI of factories in the industrial zone, base and most

    @property
    def uses(self) -> tuple:
        return tuple(USES) if self.kind == "gujarat" else (HOUSE, FLATS, SHOPS)


_CITY = {"R1": (1.8, 2.7), "R2": (1.2, 1.8), "R3": (0.3, 0.3)}
PLACES = {
    "auda": Place("Ahmedabad (AUDA)", GUJARAT, "gujarat", "D1",
                  {**_CITY, "Commercial": (1.8, 2.7), "Walled city or gamtal": (2.0, 2.0)}),
    "suda": Place("Surat (SUDA)", GUJARAT, "gujarat", "D1",
                  {"R1": (1.8, 2.7), "Commercial": (1.8, 2.7), "Village extension": (1.2, 1.8)}),
    "vuda": Place("Vadodara (VUDA)", GUJARAT, "gujarat", "D1",
                  {"R1": (1.8, 2.7), "R2": (1.2, 2.5), "R3": (0.75, 2.5),
                   "Commercial": (1.8, 2.7)}),
    "ruda": Place("Rajkot (RUDA)", GUJARAT, "gujarat", "RUDA",
                  {"R1": (1.8, 2.7), "Commercial": (1.5, 2.2)}, works=(1.2, 1.5)),
    "jada": Place("Jamnagar or Junagadh", GUJARAT, "gujarat", "D2",
                  {"R1": (1.8, 2.7), "Commercial": (1.8, 2.7)}),
    "bada": Place("Bhavnagar (BADA)", GUJARAT, "gujarat", "D2",
                  {"R1": (2.0, 2.7), "R2": (1.6, 2.2), "Commercial": (1.6, 2.2)}),
    "bauda": Place("Bharuch-Ankleshwar (BAUDA)", GUJARAT, "gujarat", "D2",
                   {"R1": (1.8, 2.7), "R2": (1.5, 2.1)}),
    "d2a": Place("Navsari, Morbi, Anand, Surendranagar, Mehsana, Porbandar, Vapi, Nadiad", GUJARAT,
                 "gujarat", "D2", {"R1": (1.8, 2.7), "Commercial": (1.8, 2.7),
                                   "Gamtal": (2.0, 2.0)}, wide=False),
    "d4": Place("Other Gujarat town, D4, D5 or D7A", GUJARAT, "gujarat", "D4",
                {"R1": (1.8, 2.4), "Commercial": (1.8, 2.4)}),
    "d7b": Place("Smaller Gujarat town, D7B", GUJARAT, "gujarat", "D7B",
                 {"R1": (1.8, 1.8), "Commercial": (1.8, 1.8)}),
    "d8": Place("Gujarat municipality, D8", GUJARAT, "gujarat", "D8",
                {"R1": (1.2, 1.8), "Commercial": (1.2, 1.8)}),
    "maharashtra": Place("Maharashtra, city with a municipal corporation", UDCPR, "maharashtra",
                         "city", {"Outside congested area": (1.1, 0)}),
    "maharashtra-town": Place("Maharashtra, smaller town or regional plan", UDCPR, "maharashtra",
                              "town", {"Outside congested area": (1.1, 0)}),
    "delhi": Place("Delhi, plotted house", "MPD-2047, tables 7.2 and 7.3", "delhi", "",
                   {"Residential plot": (0, 0)}),
    "own": Place("My own numbers", "numbers you typed", "own"),
}


def _band(value: float, steps, *, below: bool = False):
    """The entry of the first step that ``value`` fits in: up to it, or below it."""
    for limit, answer in steps:
        if value < limit or (not below and value <= limit):
            return answer
    return steps[-1][1]


# --------------------------------------------------------------------------- #
# FSI, height, margins
# --------------------------------------------------------------------------- #


def fsi(place: Place, zone: str, road: float, area: float,
        use: str = "") -> tuple[float, float, str]:
    """FSI that comes with the plot, the most that can be bought, and the clause."""
    if any(not isinstance(v, (int, float)) or not 0 < v < INF for v in (road, area)):
        raise DrawingError("Give a positive road width and plot area.")
    if place.kind == "delhi":
        far = _band(area, ((100, 3.5), (250, 3.0), (750, 2.25), (INF, 2.0)))
        return far, far, "table 7.2"
    if place.kind == "maharashtra":
        table = (1.1, 1.7, 2.0, 2.1, 2.3, 2.5) if place.group == "town" else (
            1.1, 2.0, 2.25, 2.5, 2.75, 3.0)
        return 1.1, _band(road, tuple(zip((9, 12, 15, 24, 30, INF), table)), below=True), \
            "table 6-G"
    if use == PARK:
        return 1.0, 1.6, "order of 20 September 2025"
    if use == FACTORY:
        return *place.works, "industrial zone, tables 6.6 to 6.18"
    if not place.fsi or zone and zone not in place.fsi:
        raise DrawingError("Choose a listed zone for this place.")
    zone = zone or next(iter(place.fsi))
    base, most = place.fsi[zone]
    if use in (HOTEL, OFFICE):
        base = min(0.6, base)
        return base, FREE if use == HOTEL else base + 0.7, "hotel and office rules 2024, 6.2"
    if not place.wide:
        return base, most, "table 6.14A, order of 23 June 2025"
    if place.group in ("D1", "D2", "D4") and base >= 1.5 and road >= 36 and "gamtal" not in zone:
        return base, max(most, 4.0 if road >= 45 else 3.6), "table 6.5A, wide road"
    return base, most, "clause 6.3.1"


def most_height(place: Place, use: str, road: float) -> tuple[float, str]:
    if place.kind == "delhi":
        return 17.5, "with a stilt floor for parking"
    if place.kind == "maharashtra":
        if road < 12:  # 24 m from the ground. Flats and shops stand on a floor of parking
            return 24.0 - (0 if use == HOUSE else STILT), "regulations 6.10.1 and 3.3.9"
        return 50.0 if place.group == "town" else 70.0, "regulation 6.10.1"
    if use in (HOTEL, OFFICE) and road >= 30:
        return 70.0, "hotel and office rules 2024, 6.3.4"
    low = 12.0 if use == HOUSE else 10.0
    table = {"D1": (low, 16.5, 30, 45, 70), "RUDA": (16.5, 16.5, 30, 45, 70),
             "D2": (16.5, 16.5, 30, 45, 70), "D4": (low, 16.5, 30, 45, 45),
             "D7B": (low, 16.5, 25, 25, 25), "D8": (low, 16.5, 25, 25, 25)}[place.group]
    limit = _band(road, tuple(zip((9, 12, 18, 30, INF), table)), below=True)
    return (min(limit, 16.5) if use in (FACTORY, PARK) else limit), "table 6.23"


def bands(place: Place, use: str, limit: float) -> list[float]:
    """Heights at which the margins jump. Each is a building of its own."""
    steps = {"gujarat": (10, 16.5, 25, 45, 70), "maharashtra": (10, 15, 21, 24, 30, 35, 45, 60, 70)}
    if place.kind not in steps:
        return [limit]
    if use == HOUSE and place.kind == "gujarat":  # margins by plot size, a common plot over 25 m
        return sorted({min(limit, 25.0), limit})
    return sorted({*(h for h in steps[place.kind] if h < limit), limit})


def special(place: Place, use: str, height: float, floor: float = 0.0) -> bool:
    """A special building of Maharashtra, 1.3 (93)(xiv): over 24 m, or shops with large floors."""
    return place.kind == "maharashtra" and (
        height + (0 if use == HOUSE else STILT) > 24.0 or use == SHOPS and floor >= 500)


def margins(place: Place, use: str, road: float, area: float, height: float,
            floor: float = 0.0) -> Margins:
    if place.kind == "delhi":
        front, rear, side, sides = _band(area, (
            (100, (0, 0, 0, 0)), (250, (3, 0, 0, 0)), (500, (3, 3, 3, 1)), (2000, (6, 3, 3, 2)),
            (10000, (9, 6, 6, 2)), (INF, (15, 9, 9, 2))))
        return Margins(front, rear, side, sides, clause="table 7.3")
    if place.kind == "maharashtra":
        if use == HOUSE and area < 80 and road <= 12 and height <= 10:
            return Margins(2.25, 1.5, 0, 0, clause="table 6-D, row house")
        front = _band(road, ((18, 3.0), (30, 4.5), (INF, 4.5 if place.group == "town" else 6.0)),
                      below=True)
        side = _band(road, ((18, 1.5), (30, 2.0), (INF, 3.0)), below=True)
        if height > (15 if road >= 30 else 10):
            side = max(side, min(height / 5, 12.0))
        if special(place, use, height, floor):
            return Margins(max(front, 6.0), max(side, 6.0), max(side, 6.0), 2,
                           clause="regulations 6.2.3 and 3.3.9, special building")
        return Margins(front, side, side, 2, clause="table 6-D and regulation 6.2.3")
    if use == HOTEL or use == OFFICE and height > 16.5:
        return Margins(9.0, 9.0, 9.0, 2, clause="hotel and office rules 2024, 6.3.3")
    group = {"RUDA": "D1", "D7B": "D8"}.get(place.group, place.group)
    front = _band(road, tuple(zip((7.5, 9, 12, 15), {
        "D1": (2.5, 2.5, 3.0, 3.0), "D2": (2.0, 2.5, 2.5, 3.0), "D4": (2.0, 2.5, 2.5, 3.0),
        "D8": (2.0, 2.5, 2.5, 3.0)}[group]))) if road <= 15 else _band(road, tuple(zip(
            (18, 30, 45, INF), {"D1": (4.5, 6.0, 7.5, 9.0), "D2": (3.0, 6.0, 7.5, 9.0),
                                "D4": (3.0, 6.0, 6.0, 6.0), "D8": (3.0, 4.5, 4.5, 4.5)}[group])),
        below=True)
    if place.group == "RUDA" and 30 <= road < 45 and (area <= 1000 or height <= 25):
        front = 6.0
    if use == HOUSE:
        rear, side, sides, loose = _band(area, (
            (25, (0, 0, 0, False)), (80, (1.0, 1.0, 1, True)), (150, (1.5, 1.5, 1, True)),
            (300, (2.0, 1.5, 1, False)), (500, (3.0, 2.0, 2, False)),
            (INF, (3.0, 3.0, 2, False))))
        return Margins(front, rear, side, sides, loose, "tables 6.24 and 6.26")
    if use in (FACTORY, PARK):
        clause = "tables 6.24 and 6.26, industrial use"
        if area > 1000:
            return Margins(max(front, 6.0), 6.0, 6.0, 2, clause=clause)
        return Margins(max(front, 3.0), 3.0, 3.0, 1, area <= 500, clause)
    side = _band(height, ((16.5, 3.0), (25, 3.0 if area <= 750 else 4.0), (45, 6.0), (INF, 8.0)))
    return Margins(max(front, side), side, side, 2, clause="tables 6.24 and 6.26")


def coverage(place: Place, area: float) -> tuple[float, str] | None:
    """Most of the plot that a building may cover, where a rule limits it."""
    if place.kind == "delhi":
        return _band(area, ((100, 0.9), (750, 0.75), (INF, 0.5))), "table 7.2"
    return None


# --------------------------------------------------------------------------- #
# Parking, common plot, use
# --------------------------------------------------------------------------- #


def _spaces(use: str, area: float, built: float, flat: float) -> dict:
    """Cars and scooters of Maharashtra, before the factor of the city in table 8-C."""
    carpet, clause = 0.75 * built, "table 8-B"
    if use == SHOPS:
        n = math.ceil(carpet / 100)
        return {"cars": 2 * n, "scooters": 6 * n, "clause": clause, "how": "shops: 2 cars and 6 "
                "scooters for each 100 sq m of carpet, taken as 75% of the built area"}
    if use == HOUSE:
        if area <= 300:
            return {"cars": 0, "scooters": 0, "clause": clause, "how": "none for a single house "
                    "on up to 300 sq m"}
        return {"cars": 2 if carpet >= 150 else 1, "scooters": 1, "clause": clause, "how": ""}
    count = carpet / flat
    homes = max(1, int(count + 2 * math.ulp(count)))  # multiply and divide can each round down
    cars = 2 if flat >= 150 else 1 if flat >= 80 else 0.5 if flat > 30 else 0
    more = [math.ceil(homes * n * 1.05 - 1e-6) for n in (cars, 1)]
    return {"cars": more[0], "scooters": more[1], "clause": clause, "how": f"{homes} flats of "
            f"{flat:g} sq m carpet and 5% for visitors"}


def parking(place: Place, use: str, area: float, built: float, footprint: float,
            flat: float = 60.0) -> dict | None:
    """Parking area in square metres, or cars for a house and in Maharashtra."""
    if any(not isinstance(v, (int, float)) or not 0 <= v < INF for v in (area, built, footprint)) \
            or place.kind == "maharashtra" and use == FLATS and (
                not isinstance(flat, (int, float)) or not 0 < flat < INF):
        raise DrawingError("Check the plot, building and parking areas and the size of a flat.")
    if place.kind == "maharashtra":
        return _spaces(use, area, built, flat)
    if place.kind != "gujarat":
        return None
    if use == HOUSE:
        cars = 0 if footprint <= 100 else 1 + max(0, math.ceil((footprint - 300) / 100))
        return {"cars": cars, "clause": "table 6.45"}
    if use in (FACTORY, PARK):
        return {"area": built * 0.1, "share": 0.1, "visitors": 0, "clause": "table 6.45"}
    if use in (HOTEL, OFFICE):
        return {"area": built * 0.5, "share": 0.5, "visitors": 0,
                "clause": "hotel and office rules 2024, 6.3.5"}
    share = 0.2 if use == FLATS else _band(area, ((750, 0.3), (2000, 0.4), (INF, 0.5)))
    extra = 0.1 if use == FLATS else 0.2
    return {"area": built * share * (1 + extra), "share": share, "visitors": extra,
            "clause": "table 6.45"}


def common_plot(place: Place, area: float, height: float, use: str = "") -> tuple[float, str]:
    if place.kind == "maharashtra" and area >= 4000:
        return 0.1 * area, "regulation 3.4.1: 10% from 4,000 sq m"
    if place.kind != "gujarat":
        return 0.0, ""
    if use in (FACTORY, PARK):
        need = 0 if area <= 5000 else 0.08 * area if area < 20000 else 1600 + 0.05 * (area - 20000)
        return need, "table 6.50, industrial use"
    if area >= 2000:
        return 0.1 * area, "clause 6.17: 10% from 2,000 sq m"
    if height > 25:
        return max(0.1 * area, 200.0), "clause 6.17: small plot with a building over 25 m"
    return 0.0, ""


def use_check(place: Place, use: str, road: float,
              zone: str = "") -> tuple[bool | None, str, str] | None:
    """Is the use allowed in the zone (table 6.2) and on this road (table 6.4)?"""
    if place.kind == "maharashtra" and use == SHOPS:
        need = 9 if place.group == "town" else 12
        if road < need:
            return False, f"On a road under {need} m only small shops on the ground floor are " \
                "allowed", "regulations 4.3 and 4.4"
        return True, "Shops and offices are allowed on all floors on this road", "regulation 4.4"
    if place.kind != "gujarat" or use == HOUSE:
        return None
    if use in (FACTORY, PARK):
        return None, "A factory needs an industrial zone and the pollution board's approval. The " \
            "width of the road does not limit the use", "clause 6.2"
    if use in (HOTEL, OFFICE):
        return road >= 30, "Allowed in every zone on a road of at least 30 m", \
            "hotel and office rules 2024, 6.1 and 7.3"
    clause, old = "table 6.4", "gamtal" in zone.lower() or "walled" in zone.lower()
    if use == FLATS:
        # R3 of Vadodara counts as R2 in table 6.2.
        if zone == "R3" and zone in place.fsi and place.name != PLACES["vuda"].name:
            if road < 9:
                return False, "Flats need a road of at least 9 m even in a transit zone", clause
            return None, "In zone R3 flats are allowed only up to 200 m from the road in a " \
                "transit zone", "table 6.2"
        if old:
            return True, "Flats are allowed on every road in the old town", clause
        return road >= 9, "Flats need a road of at least 9 m", clause
    if road < 9:
        return False, "Shops and offices need a road of at least 9 m", clause
    if road < 12:
        return False, "On this road shops and offices are allowed on the ground floor only", clause
    if road < 18 and place.group in ("RUDA", "D2"):
        more = "" if place.group == "RUDA" or road >= 15 else \
            ". Keep 7.5 m free from the middle of the road"
        return None, "Shops and offices are allowed on all floors only if the ground level stays " \
            f"open for parking{more}", clause
    if road < 18:
        return False, "On this road shops and offices are allowed on the ground and first floor " \
            "only", clause
    return True, "Shops and offices are allowed on all floors on this road", clause


def conditions(place: Place, use: str, road: float, area: float) -> list[tuple]:
    """What else has to be true for this use: answer, words, clause."""
    rule = "hotel and office rules 2024"
    if use in (HOTEL, OFFICE):
        out = [(area >= 3500, f"The plot has {area:,.0f} sq m. At least 3,500 is needed. A "
                "heritage hotel is free of this", f"{rule}, 6.1"),
               (None, "The state government gives the permission, not the city alone",
                f"{rule}, 4 and 9")]
        if use == HOTEL:
            out.append((None, "At least half of the built area must be the hotel. The rest may be "
                        "shops, offices or halls", f"{rule}, 3.12"))
        else:
            out.append((None, "Only for one public limited company with Rs 50 crore paid up "
                        "capital and Rs 100 crore put into Gujarat's industry in 5 years",
                        f"{rule}, 3.10 and 8"))
        if road >= 40:
            out.append((None, "On this road more than 70 m of height can be asked for",
                        f"{rule}, 6.3.4"))
        return out
    if use in (FACTORY, PARK):
        out = [(None, "More than 16.5 m of height needs the factory inspector and a fire "
                "certificate", "state letter of 21 July 2023")]
        if use == PARK:
            out.append((None, "The park must be registered under the Gujarat Industrial Policy "
                        "2020", "order of 20 September 2025"))
        return out
    if place.kind == "maharashtra":
        most = 80 if use == SHOPS else 60
        out = [(None, f"Stairs, lifts and balconies count in the FSI here. Up to {most}% more area "
                "for them can be paid for on top", "table 6-G, note i")]
        least = _band(road, ((15, (80, 6)), (18, (200, 10)), (30, (250, 10)), (INF, (450, 15))),
                      below=True)
        if area < least[0] and not (use == HOUSE and road <= 12 and area >= 30):
            out.append((None, f"New plots on this road have at least {least[0]} sq m. Ask if "
                        "yours was approved as it is", "table 6-D"))
        if area >= 20000:
            out.append((None, f"Amenity space of {0.05 * area:,.0f} sq m must be kept as well",
                        "regulation 3.5.1"))
        return out
    return []


GREEN = ((0.07, "3 star or Silver"), (0.10, "4 star or Gold"), (0.12, "5 star or Platinum"))
PAID = 0.3  # of the land rate for each square metre of paid FSI, since 13 April 2023


def price_share(place: Place, use: str) -> float:
    """Part of the government land rate that a square metre of paid FSI costs."""
    return 0.35 if place.kind == "maharashtra" else 0.4 if use in (HOTEL, OFFICE) else PAID


def premium(place: Place, road: float) -> float:
    """Maharashtra: FSI that the authority sells. The rest up to the limit is bought as TDR."""
    return 0.0 if road < 9 else 0.3 if place.group == "town" else 0.5


def telecom(place: Place, use: str, built: float, height: float) -> tuple[str, str] | None:
    """The room for phone and internet lines that clause 11.3 asks for since July 2024."""
    if place.kind != "gujarat" or (height <= 15 and use not in (SHOPS, HOTEL, OFFICE)):
        return None
    clause = "clause 11.3, July 2024"
    if built <= 93:
        return "A wall cabinet for phone and internet lines is needed", clause
    if built <= 465:
        return "A telecom room of 1.3 x 1.3 m or 0.6 x 2.6 m is needed", clause
    rooms = int(-(-built // 930))
    return (f"{rooms} telecom room{'' if rooms == 1 else 's'} of 3.0 x 3.4 m and an equipment room "
            "of 14 sq m are needed. They do not count in the FSI"), clause


# Kilovolts and the metres to keep free from the middle of the line, table 20.1 of 3 Nov 2026.
VOLTS = ((11, 2.5), (22, 3.0), (33, 7.5), (66, 9.0), (110, 11.0), (132, 13.5), (220, 17.5),
         (400, 23.0), (500, 26.0), (765, 33.5), (800, 34.5), (1200, 44.5))


def line_distance(kilovolts: float) -> float:
    if not isinstance(kilovolts, (int, float)) or not 0 < kilovolts <= VOLTS[-1][0]:
        raise DrawingError("Give a positive voltage up to 1200 kV or verify clearance separately.")
    return _band(kilovolts, VOLTS)


def stairs(place: Place, use: str, height: float) -> str | None:
    if place.kind == "maharashtra":
        if use == HOUSE and height <= 10:
            return "0.75 m wide at least"
        high = height + (0 if use == HOUSE else STILT)
        if use == SHOPS:
            wide = 1.5
        else:
            wide = 1.0 if height <= 15 else 1.2 if high <= 24 else 1.5
        two = " Two stairs, one of them a fire escape" if high > 24 else ""
        return f"{wide:g} m wide at least.{two}"
    if use in (FACTORY, PARK):
        return "1.5 m wide, tread 300, riser up to 160 mm"
    if place.kind != "gujarat":
        return None
    if use == HOUSE:
        return "1.0 m wide, tread 250, riser up to 200 mm" if height <= 12 else \
            "1.2 m wide, tread 250, riser up to 180 mm"
    if use == FLATS:
        return ("1.2 m wide, tread 250, riser up to 180 mm" if height <= 12 else
                "1.5 m wide, tread 250, riser up to 180 mm" if height <= 25 else
                "2.0 m wide, tread 300, riser up to 160 mm")
    return f"{1.5 if height <= 25 else 2.0} m wide, tread 300, riser up to 160 mm"


# --------------------------------------------------------------------------- #
# Plots and roads inside a layout
# --------------------------------------------------------------------------- #


def inner_road(length: float, homes: bool = True) -> float:
    """Width of a road inside a layout by its length, CGDCR table 6.47."""
    return _band(length, ((45, 6.0), (75, 6.0 if homes else 7.5), (150, 7.5 if homes else 9.0),
                          (450, 9.0 if homes else 12.0), (INF, 12.0 if homes else 18.0)))


def frontage(area: float) -> float:
    """Least width of a plot at the road, CGDCR table 6.49."""
    return _band(area, ((60, 3.0), (100, 4.0), (200, 5.0), (500, 7.0), (INF, 10.5)))


def corner(road: float) -> float:
    """Radius where two roads meet, CGDCR clause 6.17."""
    return 3.0 if road <= 6 else 4.5 if road <= 9 else min(road / 2, 7.5) if road <= 18 else 9.0
