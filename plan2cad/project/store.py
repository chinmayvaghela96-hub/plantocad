"""Projects as files on this computer. Nothing is sent anywhere."""

import json
import os
import re
import secrets
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from ..model import DrawingError
from .core import Project

NAME = re.compile(r"[0-9a-f]{12}")
_LOCKS: dict[Path, threading.RLock] = {}
_GUARD = threading.Lock()


class Moved(Exception):
    """Somebody else has changed the project since it was read."""

    def __init__(self, revision: int):
        super().__init__("This project was changed somewhere else in the meantime.")
        self.revision = revision


def folder() -> Path:
    set_ = os.environ.get("PLAN2CAD_PROJECTS")
    return Path(set_) if set_ else Path.home() / "Documents" / "Plan2CAD projects"


class Store:
    def __init__(self, place: Path | None = None):
        self.place = Path(place or folder())

    def _file(self, id_: str) -> Path:
        if not NAME.fullmatch(id_ or ""):
            raise DrawingError("There is no such project.")
        return self.place / f"{id_}.p2c.json"

    def _lock(self, file: Path) -> threading.RLock:
        with _GUARD:
            return _LOCKS.setdefault(file, threading.RLock())

    def new(self, name: str) -> Project:
        name = " ".join(name.split())[:120]
        if not name:
            raise DrawingError("Give the project a name.")
        made = Project(secrets.token_hex(6), name)
        self._write(made)
        return made

    def read(self, id_: str) -> Project:
        file = self._file(id_)
        try:
            return Project.of_dict(json.loads(file.read_text(encoding="utf-8")))
        except FileNotFoundError:
            raise DrawingError("There is no such project.") from None
        except (ValueError, KeyError, TypeError) as exc:
            raise DrawingError(f"The file of this project is damaged: {file.name}. "
                               "It was left as it is.") from exc

    def work(self, id_: str, revision: int | None, how: Callable[[Project], object]):
        """Read, change and write in one go. ``revision``: what the person was looking at."""
        file = self._file(id_)
        with self._lock(file):
            project = self.read(id_)
            if revision is not None and revision != project.revision:
                raise Moved(project.revision)
            before = project.revision, project.name
            out = how(project)
            if (project.revision, project.name) != before:
                self._write(project)
            return project, out

    def _write(self, project: Project) -> None:
        """All or nothing: a power cut leaves the file of before."""
        file = self._file(project.id)
        self.place.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=self.place, prefix=file.stem, suffix=".part")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as f:
                json.dump(project.to_dict(), f, ensure_ascii=False, separators=(",", ":"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, file)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise

    def all(self) -> list[dict]:
        """The projects that are there, the last one worked on first."""
        out = []
        for file in self.place.glob("*.p2c.json") if self.place.is_dir() else ():
            if not NAME.fullmatch(file.name.split(".")[0]):
                continue
            try:
                p = self.read(file.name.split(".")[0])
            except DrawingError:
                continue
            out.append({"id": p.id, "name": p.name, "revision": p.revision,
                        "when": p.steps[-1].when if p.steps else "", "figures": len(p.values),
                        "_": file.stat().st_mtime})
        out.sort(key=lambda r: -r.pop("_"))
        return out
