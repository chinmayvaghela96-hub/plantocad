"""What the setup takes along: every part of the program and every file it reads."""

import json
import sys
import tomllib
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_nothing_is_left_out_of_the_setup():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    made = tomllib.loads(text)["tool"]["setuptools"]
    there = {".".join(f.parent.relative_to(ROOT).parts)
             for f in (ROOT / "plan2cad").rglob("__init__.py")}
    assert set(made["packages"]) == there
    for file in (ROOT / "plan2cad").rglob("*"):
        if not file.is_file() or file.suffix in (".py", ".pyc") or file.suffix == ".key":
            continue
        package = file.parent
        while not (package / "__init__.py").exists():
            package = package.parent
        name = ".".join(package.relative_to(ROOT).parts)
        inside = file.relative_to(package).as_posix()
        assert any(fnmatch(inside, p) for p in made["package-data"].get(name, ())), file


def test_the_list_of_features_is_honest():
    sys.path.insert(0, str(ROOT / "docs"))
    import features

    rows = json.loads((ROOT / "docs" / "features.json").read_text(encoding="utf-8"))
    assert [r["n"] for r in rows] == list(range(1, 68))
    assert not features.problems(rows)
    assert (ROOT / "docs" / "FEATURES.md").read_text(encoding="utf-8") == features.table(rows)
