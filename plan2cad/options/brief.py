"""What a new layout of a floor has to have, and the shell it has to fit in.

All places are metres in a frame where the walls run along x and y.
"""

from dataclasses import dataclass, field

from shapely.geometry import LineString, Polygon

WAYS = ("passage", "living")  # rooms that lead to other rooms
LIVED = ("bed", "living", "work")
DOOR = {"toilet": 0.75, "store": 0.75, "outside": 0.9}  # clear width of a new door
DOORS = 0.9

# Least clear area and width of rooms, by the National Building Code 2016, Part 3, 12.2 to 12.4.
LEAST = {"bed": (7.5, 2.1), "living": (9.5, 2.4), "work": (7.5, 2.1), "kitchen": (5.0, 1.8),
         "toilet": (1.8, 1.2), "store": (1.0, 0.9), "passage": (0.0, 1.0)}


@dataclass
class Need:
    """One room of the new layout."""

    name: str
    kind: str
    area: float  # square metres wished for
    least: float = 0.0
    wide: float = 0.0  # least clear width
    sky: str = ""  # "must", "wish" or "": a window to the open air
    to: str = ""  # the only room it opens to, for a bath of one bed room
    most: float = 0.0


@dataclass
class Brief:
    outline: Polygon  # the clear space inside, with the inner walls that may go
    wall: float  # thickness of a new wall
    needs: list[Need]
    entrance: LineString  # the front door in the outline
    sky: list[LineString] = field(default_factory=list)  # where a window may be
    windows: list[LineString] = field(default_factory=list)  # that are there
    outside: list[tuple[str, LineString]] = field(default_factory=list)  # balconies that stay
    # Doors in the outline that stay, and the kinds of room that may lie behind each.
    ports: list[tuple[LineString, tuple[str, ...]]] = field(default_factory=list)
    columns: list[Polygon] = field(default_factory=list)  # that stand free inside
    now: dict[str, Polygon] = field(default_factory=dict)  # the rooms of today
    kinds: dict[str, str] = field(default_factory=dict)
    wet: list[Polygon] = field(default_factory=list)  # where water and drains are today
    walls: list[LineString] = field(default_factory=list)  # middle lines of the inner walls
    fixed: bool = False  # windows stay where they are
    share: float = 1 / 7  # window and door area to floor area, by the rules
    tall: float = 1.2  # height of a window
    wheel: bool = False  # for people in a wheelchair

    @property
    def lane(self) -> float:
        """Clear width of a new passage."""
        return 1.2 if self.wheel else 1.05

    def door(self, kind: str) -> float:
        """Clear width of a new door to such a room."""
        return DOORS if self.wheel else DOOR.get(kind, DOORS)


def needs_of(kind: str) -> tuple[float, float, str]:
    least, wide = LEAST.get(kind, (0.0, 0.9))
    return least, wide, {"toilet": "wish", "kitchen": "must"}.get(
        kind, "must" if kind in LIVED else "")
