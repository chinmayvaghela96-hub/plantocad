"""Fetch public domain floor plan scans (HABS, US government) from Wikimedia Commons.

Run: python -m training.fetch_habs [COUNT]. Only files marked public domain are taken, and
SOURCES.csv keeps the title, page and licence of each. Wikimedia asks programs to go slowly and
to take its ready-made sizes, so this fetches the 3840 pixel copies with a pause after each.
"""

import csv
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).parent / "real" / "habs"
API = "https://commons.wikimedia.org/w/api.php"
AGENT = {"User-Agent": "plan2cad-demo/0.1"}
PAUSE = 12  # seconds
SEARCHES = ("first floor plan", "ground floor plan", "floor plan", "second floor plan",
            "floor plans", "basement plan")


def ask(**query) -> dict:
    url = API + "?" + urllib.parse.urlencode({"format": "json", "maxlag": 5, **query})
    for wait in (30, 60, 120, 300, 600, 0):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT),
                                        timeout=60) as r:
                answer = json.load(r)
            if "error" not in answer:
                return answer
            reason = answer["error"].get("code")
        except OSError as exc:
            reason = exc
        print("search not available:", reason, "waiting", wait, "s", flush=True)
        time.sleep(wait)
    raise SystemExit("Wikimedia's search is not available. Try again later.")


def candidates():
    for words in SEARCHES:
        offset = 0
        while offset is not None and offset < 500:
            found = ask(action="query", generator="search", gsrnamespace=6, gsrlimit=50,
                        gsrsearch=f'intitle:"{words}" intitle:HABS intitle:sheet '
                                  "filemime:image/tiff",
                        gsroffset=offset, prop="imageinfo",
                        iiprop="url|size|extmetadata|mime", iiurlwidth=3840,
                        iiextmetadatafilter="LicenseShortName")
            yield from found.get("query", {}).get("pages", {}).values()
            offset = found.get("continue", {}).get("gsroffset")
            time.sleep(PAUSE)


def fetch(url: str) -> bytes | None:
    """The file, or None if it cannot be had. Stops for good if the server keeps refusing."""
    for wait in (60, 300, None):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT),
                                        timeout=90) as r:
                return r.read(12_000_000)
        except urllib.error.HTTPError as exc:
            if exc.code != 429:
                return None
            if wait is None:
                raise SystemExit("Wikimedia is still refusing. Try again another day.") from exc
            asked = exc.headers.get("Retry-After", "")
            wait = max(wait, int(asked) if asked.isdigit() else 0)
            print("asked to slow down, waiting", wait, "s", flush=True)
            time.sleep(wait)
        except OSError:
            return None
    return None


def main(count: int) -> None:
    HERE.mkdir(parents=True, exist_ok=True)
    buildings, rows, total = {}, [], 0
    for page in candidates():
        info = page["imageinfo"][0]
        licence = info["extmetadata"].get("LicenseShortName", {}).get("value", "")
        title = page["title"][5:]
        url = info.get("thumburl", "")
        if licence.lower() != "public domain" or min(info["width"], info["height"]) < 3000:
            continue
        if not url.startswith(("https://upload.wikimedia.org/", "https://thumb.wikimedia.org/")):
            continue
        if re.search("elevation|section|detail|ceiling|roof|site|church|cover", title, re.I):
            continue
        building = title.split(" - ", 1)[-1].split(",")[0]
        if buildings.get(building, 0) >= 2 or any(r[1] == title for r in rows):
            continue
        name = f"{len(rows):03d}.png"
        if not (HERE / name).exists():
            data = fetch(url)
            time.sleep(PAUSE)
            if data is None:
                print("skipped", title[:60], flush=True)
                continue
            picture = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
            if picture is None:
                continue
            cv2.imwrite(str(HERE / name), picture)
            total += len(data)
        buildings[building] = buildings.get(building, 0) + 1
        rows.append((name, title, info["descriptionurl"], licence))
        with open(HERE / "SOURCES.csv", "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([("file", "title", "page", "licence"), *rows])
        if len(rows) >= count:
            break
    print(len(rows), "sheets", round(total / 1e6), "MB")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 120)
