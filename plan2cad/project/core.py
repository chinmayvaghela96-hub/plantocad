"""The figures of a project and the modules that work them out from each other.

A figure (``Fact``) is known by one key, wherever it is used. It is typed by a person, measured on a
drawing, or worked out by a ``Module`` from other figures. When one changes, every module that
needs it, directly or through others, works again in the same step, and the step says what became of
all of them. What a person has typed is never written over: if a module comes to another figure,
both are kept and the difference is shown.
"""

import copy
import datetime as dt
import math
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field

from ..model import DrawingError

HOWS = ("typed", "measured", "worked out", "assumed")
MOST_ROWS = 20_000
MOST_TEXT = 4000
KEEP = 400  # steps that can be undone


@dataclass(frozen=True)
class Fact:
    key: str  # "people.residents"
    label: str
    unit: str = ""
    kind: str = "number"  # number | text | choice | table
    low: float = 0.0
    high: float = 1e12
    digits: int = 0
    choices: tuple[str, ...] = ()
    scale: str = "building"

    def clean(self, value):
        """The value as it is kept, or a DrawingError that a person understands."""
        if self.kind == "number":
            try:
                number = float(value)
            except (TypeError, ValueError):
                number = math.nan
            if isinstance(value, bool) or not math.isfinite(number):
                raise DrawingError(f"{self.label}: type a number.")
            if not self.low <= number <= self.high:
                raise DrawingError(f"{self.label}: {number:g} is not between {self.low:g} and "
                                   f"{self.high:g}{' ' + self.unit if self.unit else ''}.")
            return number
        if self.kind == "table":
            if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
                raise DrawingError(f"{self.label}: this is no list.")
            if len(value) > MOST_ROWS:
                raise DrawingError(f"{self.label}: more than {MOST_ROWS} rows.")
            return copy.deepcopy(value)
        text = str(value).strip()
        if self.kind == "choice" and text not in self.choices:
            raise DrawingError(f"{self.label}: choose one of {', '.join(self.choices)}.")
        if not text or len(text) > MOST_TEXT:
            raise DrawingError(f"{self.label}: type 1 to {MOST_TEXT} letters.")
        return text


@dataclass
class Value:
    value: object
    how: str = "typed"
    source: str = ""  # the person, the drawing or the module it comes from
    note: str = ""  # how sure it is, what was assumed
    when: str = ""
    other: object = None  # what a module works out where a person has typed something else
    other_source: str = ""


@dataclass(frozen=True)
class Module:
    """``run`` gets the values of ``needs`` and those of ``wants`` that are there, and gives back a
    dict of ``gives``; a value may be a pair of the value and a note."""

    id: str
    name: str
    needs: tuple[str, ...]
    gives: tuple[str, ...]
    run: Callable[[dict], dict]
    wants: tuple[str, ...] = ()
    basis: str = ""  # the standard or method, with its edition
    review: str = ""  # who has to look at the result


@dataclass
class Step:
    revision: int
    when: str
    who: str
    what: str
    before: dict[str, dict | None]  # only of what changed
    after: dict[str, dict | None]
    stopped: dict[str, str]  # as it was before


class Book:
    """All facts and modules the program knows, in an order in which they can work."""

    def __init__(self, facts: Iterable[Fact], modules: Iterable[Module]):
        self.facts: dict[str, Fact] = {}
        for f in facts:
            if f.key in self.facts:
                raise ValueError(f"{f.key} is there twice")
            self.facts[f.key] = f
        self.giver: dict[str, Module] = {}
        modules = list(modules)
        if len({m.id for m in modules}) != len(modules):
            raise ValueError("two modules have one name")
        for m in modules:
            for key in (*m.needs, *m.wants, *m.gives):
                if key not in self.facts:
                    raise ValueError(f"{m.id} uses {key}, which is no fact")
            for key in m.gives:
                if key in self.giver:
                    raise ValueError(f"{m.id} and {self.giver[key].id} both work out {key}")
                self.giver[key] = m
        self.modules = self._order(modules)

    def _order(self, modules: list[Module]) -> list[Module]:
        out: list[Module] = []
        left = {m.id: m for m in modules}
        while left:
            ready = [m for m in left.values() if not any(
                self.giver[k].id in left for k in (*m.needs, *m.wants) if k in self.giver)]
            if not ready:
                raise ValueError(f"these modules wait for each other: {', '.join(sorted(left))}")
            for m in ready:
                out.append(left.pop(m.id))
        return out

    def after(self, key: str) -> list[Module]:
        """Every module that a change of this fact reaches, in working order."""
        reached, out = {key}, []
        for m in self.modules:
            if reached & {*m.needs, *m.wants}:
                out.append(m)
                reached |= set(m.gives)
        return out


@dataclass
class Project:
    id: str
    name: str
    values: dict[str, Value] = field(default_factory=dict)
    stopped: dict[str, str] = field(default_factory=dict)  # module: why it could not work
    revision: int = 0
    steps: list[Step] = field(default_factory=list)
    undone: list[Step] = field(default_factory=list)

    def get(self, key: str, usual=None):
        found = self.values.get(key)
        return usual if found is None else found.value

    # -- changing -- #

    def change(self, book: Book, new: dict, who: str = "", how: str = "typed", source: str = "",
               what: str = "", notes: dict | None = None, now: str = "") -> dict:
        """Take these figures over (None: take one out) and work out all that follows."""
        if how not in HOWS:
            raise ValueError(how)
        now = now or dt.datetime.now().astimezone().isoformat(timespec="seconds")
        values, touched = dict(self.values), set()
        for key, value in new.items():
            if key not in book.facts:
                raise DrawingError(f"“{key}” is no figure of a project.")
            if value is None:
                touched.add(key)
                values.pop(key, None)
                continue
            kept = Value(book.facts[key].clean(value), how, source or who,
                         (notes or {}).get(key, ""), now)
            old = values.get(key)
            if old and old.how == "typed" and how != "typed":  # the word of a person stands
                if _same(old.value, kept.value):
                    kept = Value(**{**asdict(old), "other": None, "other_source": ""})
                else:
                    kept = Value(**{**asdict(old), "other": kept.value, "other_source": source})
            elif old and how == "typed":
                kept.other, kept.other_source = (
                    (old.value, old.source) if old.how in ("worked out", "measured")
                    else (old.other, old.other_source))
                if _same(kept.other, kept.value):
                    kept.other, kept.other_source = None, ""
            values[key] = kept
            touched.add(key)
        stopped = self._follow(book, values, touched, now)
        return self._take(values, stopped, who, what or _said(book, new), now)

    def refresh(self, book: Book, who: str = "") -> dict:
        """Work out everything again, for example with a newer edition of the program."""
        now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        values = dict(self.values)
        stopped = self._follow(book, values, set(book.facts), now)
        return self._take(values, stopped, who, "Worked out again", now)

    def _follow(self, book: Book, values: dict, touched: set[str], now: str) -> dict[str, str]:
        stopped = dict(self.stopped)
        for m in book.modules:
            if not touched & {*m.needs, *m.wants, *m.gives}:
                continue
            made: dict = {}
            stopped.pop(m.id, None)
            if all(k in values for k in m.needs):
                try:
                    made = m.run({k: copy.deepcopy(values[k].value) for k in (*m.needs, *m.wants)
                                  if k in values})
                    if extra := set(made) - set(m.gives):
                        raise ValueError(f"{m.id} gave {extra}, which it does not name")
                    made = {k: v if isinstance(v, tuple) else (v, "") for k, v in made.items()}
                    made = {k: (book.facts[k].clean(v), note) for k, (v, note) in made.items()
                            if v is not None}
                except DrawingError as exc:
                    made, stopped[m.id] = {}, str(exc)
            for key in m.gives:
                old = values.get(key)
                if key in made:
                    value, note = made[key]
                    if old and old.how == "typed":
                        same = _same(old.value, value)
                        fresh = Value(**{**asdict(old), "other": None if same else value,
                                         "other_source": "" if same else m.id})
                    else:
                        fresh = Value(value, "worked out", m.id, note, now)
                        if old and _same(old.value, value) and (old.how, old.source, old.note) == (
                                fresh.how, fresh.source, fresh.note):
                            fresh.when = old.when
                    if old is None or not _same(old.value, fresh.value):
                        touched.add(key)
                    values[key] = fresh
                elif old and old.how == "worked out":
                    del values[key]
                    touched.add(key)
                elif old and old.other_source == m.id:
                    values[key] = Value(**{**asdict(old), "other": None, "other_source": ""})
        return stopped

    def _take(self, values: dict, stopped: dict, who: str, what: str, now: str) -> dict:
        keys = [k for k in (*self.values, *(k for k in values if k not in self.values))
                if self.values.get(k) != values.get(k)]
        if not keys and stopped == self.stopped:
            return {"revision": self.revision, "changed": []}
        step = Step(self.revision + 1, now, who, what, _plain(self.values, keys),
                    _plain(values, keys), dict(self.stopped))
        self.values, self.stopped = values, stopped
        self.revision += 1
        self.steps = [*self.steps, step][-KEEP:]
        self.undone = []
        return {"revision": self.revision, "changed": self.told(step)}

    @staticmethod
    def told(step: Step) -> list[dict]:
        """What a step did to the figures themselves, for the page."""
        out = []
        for key in step.after:
            old, new = step.before[key], step.after[key]
            if (old or {}).get("value") != (new or {}).get("value") or not old or not new:
                out.append({"key": key, "before": old and old["value"],
                            "after": new and new["value"],
                            "how": (new or old)["how"], "source": (new or old)["source"]})
        return out

    def back(self) -> bool:
        return self._turn(self.steps, self.undone, "before")

    def again(self) -> bool:
        return self._turn(self.undone, self.steps, "after")

    def _turn(self, here: list[Step], there: list[Step], side: str) -> bool:
        if not here:
            return False
        step = here.pop()
        for key, value in getattr(step, side).items():
            if value is None:
                self.values.pop(key, None)
            else:
                self.values[key] = Value(**copy.deepcopy(value))
        self.stopped, step.stopped = step.stopped, self.stopped
        there.append(step)
        self.revision += 1  # a number is never used twice, so that others see that it moved
        return True

    # -- keeping -- #

    def to_dict(self) -> dict:
        return {"form": 1, **asdict(self)}

    @classmethod
    def of_dict(cls, data: dict) -> "Project":
        if data.get("form") != 1:
            raise DrawingError("This project was made by a newer edition of the program.")
        return cls(data["id"], data["name"],
                   {k: Value(**v) for k, v in data["values"].items()}, data["stopped"],
                   data["revision"], [Step(**s) for s in data["steps"]],
                   [Step(**s) for s in data["undone"]])


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return a == b


def _plain(values: dict[str, Value], keys: list[str]) -> dict:
    return {k: asdict(values[k]) if k in values else None for k in keys}


def _said(book: Book, new: dict) -> str:
    names = [book.facts[k].label for k in new]
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
