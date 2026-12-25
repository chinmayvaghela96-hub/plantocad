"""Makes licence keys. For the owner of plan2cad only; this file is not in the setup.

    python installer/licence.py start
        Once, before the first sale: makes your secret file and turns the licence check on.
    python installer/licence.py make "Name of the office" --until 2027-12-31
        A key for that office. Leave --until out for a key without an end. Add --computer with
        the code from the customer's first page to tie the key to that computer.
"""

import argparse
import csv
import datetime as dt
import re
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization as form
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plan2cad import licence  # noqa: E402

CODE = ROOT / "plan2cad" / "licence.py"
HOME = Path.home() / "plan2cad-owner"  # outside the project, so that it is never sent with it


def public(secret: Ed25519PrivateKey) -> str:
    return secret.public_key().public_bytes(form.Encoding.Raw, form.PublicFormat.Raw).hex()


def load(home: Path) -> Ed25519PrivateKey:
    file = home / "secret-key.pem"
    if not file.exists():
        raise SystemExit(f"{file} is not there. Run: python installer/licence.py start")
    return form.load_pem_private_key(file.read_bytes(), None)


def start(home: Path = HOME, code: Path = CODE) -> None:
    """Never makes a second secret: keys that were sold would stop working."""
    file, text = home / "secret-key.pem", code.read_text("utf-8")
    held = re.search(r'^PUBLIC = "([0-9a-f]*)"', text, re.M)
    if held is None:
        raise SystemExit(f"No PUBLIC line in {code}.")
    if not file.exists():
        if held[1]:
            raise SystemExit(f"The program already has a key, but {file} is missing. Copy it back "
                             "from your backup.")
        home.mkdir(parents=True, exist_ok=True)
        with open(file, "xb") as out:
            out.write(Ed25519PrivateKey.generate().private_bytes(
                form.Encoding.PEM, form.PrivateFormat.PKCS8, form.NoEncryption()))
    key = public(load(home))
    if held[1] and held[1] != key:
        raise SystemExit("The program was made with another secret file. Nothing was changed.")
    code.write_text(text[:held.start(1)] + key + text[held.end(1):], "utf-8", newline="\n")
    print(f"The licence check is on, with a trial of {licence.TRIAL} days.\n"
          f"Your secret file: {file}\n"
          "Keep a copy on a pen drive and give it to nobody: whoever has it can make keys, and "
          "without it you cannot.\nNow make the setup again: python installer/build.py")


def make(name: str, until: str = "", only: str = "", home: Path = HOME) -> str:
    name = " ".join(name.split())
    if not 0 < len(name) <= 80:
        raise SystemExit("Give a name of up to 80 letters.")
    if until and dt.date.fromisoformat(until) < dt.date.today():
        raise SystemExit("That last day is over.")
    if only and not re.fullmatch(r"[A-Z2-7]{4}-[A-Z2-7]{4}", only):
        raise SystemExit("The computer's code looks like ABCD-2345.")
    secret = load(home)
    if public(secret) != licence.PUBLIC:
        raise SystemExit("The program does not know this secret file. "
                         "Run: python installer/licence.py start")
    key = licence.write(name, until, only, secret.sign)
    assert licence.read(key)["name"] == name
    listed = home / "keys.csv"
    fresh = not listed.exists()
    with open(listed, "a", encoding="utf-8-sig" if fresh else "utf-8", newline="") as out:
        rows = csv.writer(out)
        if fresh:
            rows.writerow(["Made on", "For", "Last day", "Computer", "Key"])
        rows.writerow([dt.date.today().isoformat(), name, until, only, key])
    return key


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    what = ask.add_subparsers(dest="what", required=True)
    what.add_parser("start")
    one = what.add_parser("make")
    one.add_argument("name")
    one.add_argument("--until", default="", metavar="YYYY-MM-DD")
    one.add_argument("--computer", default="", type=str.upper)
    given = ask.parse_args()
    if given.what == "start":
        start()
        return
    try:
        print(make(given.name, given.until, given.computer))
    except ValueError:
        raise SystemExit("Write the last day as 2027-12-31.") from None


if __name__ == "__main__":
    main()
