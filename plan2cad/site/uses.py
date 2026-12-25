"""The uses of land: their colours, and the words that tell them.

The names are those of the national guidelines for development plans (URDPFI). The colours are the
ones that Indian development plans usually have.
"""

import re

USES = {  # name, colour on the sheet, CAD colour, share of the developed land
    "residential": ("Residential", "#ffe27a", 2),
    "mixed": ("Mixed, homes and shops", "#f9b36b", 30),
    "commercial": ("Commercial", "#7ea9e8", 5),
    "industrial": ("Industrial", "#b79ad9", 6),
    "public": ("Public and semi-public", "#ef8f86", 1),
    "recreation": ("Recreation", "#86ca80", 3),
    "transport": ("Transport", "#c6ccd3", 9),
    "agriculture": ("Agriculture", "#d5e9b5", 71),
    "water": ("Water", "#a6d9ee", 4),
    "vacant": ("Vacant", "#efe9da", 53),
    "": ("Not known", "#ffffff", 8),
}
DEVELOPED = ("residential", "mixed", "commercial", "industrial", "public", "recreation",
             "transport")
SIZES = {"small": "Small town", "medium": "Medium town", "large": "Large city",
         "metro": "Metropolitan city"}
# URDPFI guidelines, table 5.2: percent of the developed area in plain land.
SHARES = {
    "residential": ((45, 50), (43, 48), (36, 39), (36, 38)),
    "commercial": ((2, 3), (4, 6), (5, 6), (5, 6)),
    "industrial": ((8, 10), (7, 9), (7, 8), (7, 8)),
    "public": ((6, 8), (6, 8), (10, 12), (10, 12)),
    "recreation": ((12, 14), (12, 14), (14, 16), (14, 16)),
    "transport": ((10, 12), (10, 12), (12, 14), (12, 14)),
}

_BUILDING = {
    "residential": "residential apartments house detached semidetached_house terrace bungalow "
                   "hut cabin static_caravan farm houseboat",
    "commercial": "commercial retail office supermarket hotel kiosk mall shop",
    "industrial": "industrial warehouse factory manufacture",
    "public": "public civic government school college university hospital clinic kindergarten "
              "temple mosque church cathedral chapel shrine synagogue religious dormitory "
              "fire_station police library museum community_centre",
    "recreation": "stadium sports_hall sports_centre pavilion grandstand",
    "transport": "train_station transportation parking garages hangar",
}
_TAGS = {
    "amenity": {
        "commercial": "restaurant cafe fast_food food_court bank bar pub fuel cinema marketplace "
                      "car_wash car_rental ice_cream money_transfer nightclub coworking_space "
                      "events_venue pharmacy atm bureau_de_change charging_station",
        "public": "hospital clinic doctors dentist school college university kindergarten library "
                  "place_of_worship police fire_station post_office townhall courthouse "
                  "public_building community_centre social_facility arts_centre theatre monastery "
                  "crematorium grave_yard prison research_institute training social_centre "
                  "conference_centre public_bookcase veterinary language_school "
                  "driving_school prep_school music_school nursing_home",
        "transport": "parking bus_station ferry_terminal taxi motorcycle_parking",
    },
    "leisure": {
        "recreation": "park garden pitch playground golf_course stadium sports_centre track "
                      "recreation_ground nature_reserve swimming_pool common dog_park",
        "commercial": "fitness_centre amusement_arcade resort bowling_alley dance",
    },
    "landuse": {
        "residential": "residential",
        "commercial": "commercial retail",
        "industrial": "industrial quarry depot port",
        "public": "education institutional religious cemetery military civic_admin healthcare "
                  "government public landfill",
        "recreation": "recreation_ground village_green forest",
        "transport": "railway highway garages",
        "agriculture": "farmland orchard farmyard vineyard plant_nursery meadow aquaculture "
                       "greenhouse_horticulture allotments",
        "water": "reservoir basin salt_pond",
        "vacant": "greenfield brownfield construction",
    },
    "tourism": {"commercial": "hotel motel guest_house hostel",
                "public": "museum gallery attraction", "recreation": "zoo theme_park picnic_site"},
    "natural": {"water": "water wetland", "recreation": "wood"},
    "railway": {"transport": "station halt"},
    "power": {"public": "substation plant"},
}
_LOOK = {(key, value): use for key, uses in _TAGS.items() for use, words in uses.items()
         for value in words.split()}
_HOUSE = {value: use for use, words in _BUILDING.items() for value in words.split()}
WIDE = {("landuse", v) for v in ("residential", "commercial", "retail", "industrial", "farmland",
                                 "forest", "greenfield", "brownfield", "construction", "meadow",
                                 "military")}  # what stands on it may have another use


def of_tags(tags: dict) -> tuple[str, bool]:
    """The use that the map gives, and whether it holds for all that stands there."""
    for key in _TAGS:
        for value in tags.get(key, "").split(";"):
            if use := _LOOK.get((key, value.strip())):
                return use, (key, value.strip()) not in WIDE
    if tags.get("shop", "no") not in ("no", "vacant") or tags.get("office", "no") != "no":
        return ("public", True) if tags.get("office") == "government" else ("commercial", True)
    return _HOUSE.get(tags.get("building", ""), ""), False


_WORDS = [(use, re.compile(words, re.I)) for use, words in (  # the first that fits counts
    ("mixed", r"mix|resi\w*\W+(cum|and|with|\+|&|/)?\W*(com|shop|off)|(com\w*|shops?)\W+(cum|and|"
              r"with|\+|&|/)?\W*(resi|house|flat|home)|\b(house|flats?|home)\W+(cum|and|with|\+|&|"
              r"/)\W*(shop|office)|^\s*(r\s*[+/&]\s*c|c\s*[+/&]\s*r|mx?)\s*$"),
    ("commercial", r"petrol|fuel|cng|gas station|filling|shopping|super ?market"),
    ("public", r"school|colleg|universi|hospital|clinic|dispens|temple|mandir|masjid|mosque|"
               r"church|derasar|dargah|gurud?wara|panchayat|police|fire|post office|govt|govern|"
               r"court\b|library|communit|public|anganwadi|balwadi|sub ?station|water (tank|works)|"
               r"overhead|crematori|smashan|cemeter|grave|kabrastan|ward office|civic|institut|"
               r"municipal|health|educat|religi|^\s*ps?p?\s*$"),
    ("industrial", r"indus|factor|\bmills?\b|godown|ware ?hous|workshop|gidc|manufac|\bshed|"
                   r"^\s*i\s*$"),
    ("commercial", r"commer|\bshops?\b|office|hotel|restaur|\bbank|mall\b|showroom|market|retail|"
                   r"\bstores?\b|business|cinema|theatre|multiplex|^\s*c\s*$"),
    ("transport", r"parking|\broads?\b|street|railway|station|\bbus\b|metro\b|depot|transport|"
                  r"^\s*t\s*$"),
    ("vacant", r"vacant|vaccant|khali|empty|unused|barren|waste ?land|open (plot|land)|"
               r"construct|^\s*v\s*$"),
    ("residential", r"resid|house|housing|\bhomes?\b|flats?\b|apartment|bungalow|tenement|societ|"
                    r"villa|chawl|hostel|dwelling|quarter|slum|^\s*r\d?\s*$"),
    ("recreation", r"\bparks?\b|garden|\bplay|ground\b(?! floor)|sport|stadium|bagh|gymkhana|"
                   r"recreat|open space|common plot|\bcop\b|green|^\s*g\s*$"),
    ("agriculture", r"agri|farm|khet|orchard|plantation|crop|irrigat|^\s*a\s*$"),
    ("water", r"\blake|\bpond|talav|river|canal|nall?ah?\b|water|\bwell\b|^\s*w\s*$"),
)]


def of_words(text: str) -> str:
    """The use that a surveyor or a drawing writes in words."""
    return next((use for use, how in _WORDS if how.search(text)), "")
