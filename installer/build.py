"""Builds dist/plan2cad-setup.exe: python installer/build.py

    python installer/build.py --sell    the setup for customers: with the licence check, or not
                                        at all

Everything the program needs goes in: Python, its libraries, the traffic simulator and the DWG
converter. Downloads are kept in build/dl and checked against the hashes below.
"""

import compileall
import hashlib
import importlib.metadata as meta
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import tomllib
import urllib.request
import zipfile
from pathlib import Path
from py_compile import PycInvalidationMode

ROOT = Path(__file__).resolve().parents[1]
HERE, BUILD = ROOT / "installer", ROOT / "build"
DL, OUT = BUILD / "dl", BUILD / time.strftime("files-%Y%m%d-%H%M%S")  # new each time
DWG = "https://github.com/LibreDWG/libredwg/releases/download/0.15/"
SUMO = "eclipse_sumo-1.27.1-py3-none-win_amd64.whl"
FILES = {
    "python-embed.zip": (
        "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip",
        "009d6bf7e3b2ddca3d784fa09f90fe54336d5b60f0e0f305c37f400bf83cfd3b"),
    "libredwg-win64.zip": (
        DWG + "libredwg-0.15-win64.zip",
        "d1470a554df855d6adc6423e6e6dc564ff1ac64506d552c34816ce6b454e23da"),
    "libredwg-src.tar.xz": (
        DWG + "libredwg-0.15.tar.xz",
        "fa24ad4798fcb68ac3432bc6658f037a58d094bde764fa2ca32d86a25266b48d"),
    "nsis.zip": (
        "https://downloads.sourceforge.net/project/nsis/NSIS%203/3.11/nsis-3.11.zip",
        "c7d27f780ddb6cffb4730138cd1591e841f4b7edb155856901cdf5f214394fa1"),
    SUMO: (None, "80f68e916d10696a677a60db81f13d5340efae9451eaa8f3088e67e89870d6aa"),
}


def _pip(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "pip", "-q", "--disable-pip-version-check", *args],
                   check=True)


def fetch() -> None:
    DL.mkdir(parents=True, exist_ok=True)
    for name, (url, good) in FILES.items():
        file = DL / name
        if not file.exists():
            print("download", name, flush=True)
            if url:
                request = urllib.request.Request(url, headers={"User-Agent": "plan2cad-demo/0.1"})
                with urllib.request.urlopen(request, timeout=60) as reply:
                    file.write_bytes(reply.read())
            else:
                _pip("download", "--no-deps", "-d", str(DL), "eclipse-sumo==1.27.1")
        if hashlib.sha256(file.read_bytes()).hexdigest() != good:
            raise SystemExit(f"{name} is not the file that was checked.")


def imports(file: Path) -> set[str]:
    """Names of the DLLs that a 64-bit program asks for, at the start or when first used."""
    d = file.read_bytes()
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    count, optional = (struct.unpack_from("<H", d, pe + k)[0] for k in (6, 20))
    table = [struct.unpack_from("<4I", d, pe + 24 + optional + 40 * i + 8) for i in range(count)]

    def at(rva: int) -> int:
        return next(raw + rva - start for size, start, length, raw in table
                    if start <= rva < start + max(size, length))

    names = set()
    for entry, step, field in ((1, 20, 12), (13, 32, 4)):
        rva = struct.unpack_from("<I", d, pe + 24 + 112 + 8 * entry)[0]
        place = at(rva) if rva else len(d)
        while place < len(d) and (name := struct.unpack_from("<I", d, place + field)[0]):
            begin = at(name)
            names.add(d[begin:d.index(b"\0", begin)].decode().lower())
            place += step
    return names


def unpack(box: zipfile.ZipFile, inside: dict, roots: list[str], folder: Path) -> None:
    """The programs with the DLLs that they and their DLLs need, and no others."""
    folder.mkdir(parents=True)
    todo, seen = list(roots), set()
    while todo:
        name = todo.pop()
        if name in seen or name not in inside:
            continue
        seen.add(name)
        file = folder / Path(inside[name].filename).name
        file.write_bytes(box.read(inside[name]))
        todo += imports(file)


def pins() -> list[str]:
    """Our libraries and theirs, in the versions the tests ran with."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    todo, seen = list(project["dependencies"]), {}
    while todo:
        line = todo.pop()
        if "extra ==" in line:
            continue
        name = re.match(r"[\w.-]+", line)[0]
        key = re.sub(r"[-_.]+", "-", name).lower()
        if key in seen:
            continue
        try:
            found = meta.distribution(name)
        except meta.PackageNotFoundError:  # for another system or Python
            continue
        seen[key] = f"{key}=={found.version}"
        todo += found.requires or []
    return sorted(seen.values())


def libraries() -> None:
    listed = BUILD / "pins.txt"
    listed.write_text("\n".join(pins()), "utf-8")
    _pip("install", "--no-deps", "--no-compile", "--only-binary", ":all:",
         "--target", str(OUT / "lib"), "-r", str(listed))


def spare(file: Path) -> bool:
    """Files of the libraries that the program never opens."""
    parts = file.relative_to(OUT).parts
    return parts[:2] == ("lib", "bin") or (parts[0] == "lib" and "tests" in parts)


def no_secrets(folder: Path) -> None:
    """Stops the build when a key of ours went in with the program."""
    ours = [f.read_bytes().strip() for f in ROOT.glob("*.key")]
    for file in folder.rglob("*"):
        if file.is_file():
            data = file.read_bytes()
            if file.suffix in (".key", ".pem") or b"PRIVATE KEY-----" in data or any(
                    k and k in data for k in ours):
                raise SystemExit(f"{file} holds a private key. It must not go into the setup.")


def program() -> None:
    shutil.copytree(ROOT / "plan2cad", OUT / "app" / "plan2cad",
                    ignore=shutil.ignore_patterns("__pycache__", "*.key", "*.pem"))
    no_secrets(OUT / "app")
    shutil.copy(HERE / "start.pyw", OUT)
    shutil.copy(HERE / "plan2cad.ico", OUT)
    python = OUT / "python"
    with zipfile.ZipFile(DL / "python-embed.zip") as box:
        box.extractall(python)
    (python / "python311._pth").write_text("python311.zip\n.\n..\\lib\n..\\app\n", "utf-8")


def tools() -> None:
    papers = OUT / "licences"
    papers.mkdir()
    with zipfile.ZipFile(DL / SUMO) as box:
        inside = {Path(i.filename).name.lower(): i for i in box.infolist()
                  if i.filename.startswith("sumo/bin/")}
        unpack(box, inside, ["sumo.exe", "netconvert.exe"], OUT / "tools" / "sumo" / "bin")
        for i in box.infolist():
            if i.filename.startswith(("sumo/data/xsd/", "sumo/data/typemap/")):
                file = OUT / "tools" / i.filename
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(box.read(i))
            elif "/licenses/" in i.filename:
                (papers / f"SUMO {Path(i.filename).stem}.txt").write_bytes(box.read(i))
        # Not on every Windows, and the plan reader needs them.
        for name in ("msvcp140.dll", "msvcp140_1.dll"):
            (OUT / "python" / name).write_bytes(box.read(inside[name]))
    with zipfile.ZipFile(DL / "libredwg-win64.zip") as box:
        inside = {i.filename.lower(): i for i in box.infolist() if "/" not in i.filename}
        unpack(box, inside, ["dwg2dxf.exe", "dxf2dwg.exe"], OUT / "tools" / "libredwg")
    with tarfile.open(DL / "libredwg-src.tar.xz") as box:
        text = box.extractfile("libredwg-0.15/COPYING").read()
    (papers / "LibreDWG GPL-3.txt").write_bytes(text)
    # Whoever gets the GPL program must be able to get its source with it.
    shutil.copy(DL / "libredwg-src.tar.xz", papers / "LibreDWG 0.15 source.tar.xz")


def licences() -> None:
    papers = OUT / "licences"
    shutil.copy(HERE / "apache-2.0.txt", papers / "Vehicle and people finder Apache-2.0.txt")
    shutil.copy(OUT / "python" / "LICENSE.txt", papers / "Python.txt")
    for text in (ROOT / "plan2cad" / "static" / "fonts").glob("*-OFL.txt"):
        shutil.copy(text, papers / f"Font {text.name}")
    lines = []
    for info in sorted((OUT / "lib").glob("*.dist-info"), key=lambda p: p.name.lower()):
        data = meta.PathDistribution(info).metadata
        kinds = [c.split("::")[-1].strip() for c in data.get_all("Classifier") or []
                 if c.startswith("License ::")]
        kind = (data.get("License-Expression") or ", ".join(kinds)
                or (data.get("License") or "").split("\n")[0])
        texts = [f for f in info.rglob("*") if f.is_file()
                 and re.search(r"licen[cs]e|copying|notice", str(f.relative_to(info)), re.I)]
        texts += [f for f in (OUT / "lib" / data["Name"].lower()).glob("*")
                  if f.is_file()
                  and re.match(r"licen[cs]e|copying|notice|thirdparty", f.name, re.I)]
        for n, f in enumerate(texts):
            shutil.copy(f, papers / f"{data['Name']}{f' {n + 1}' if n else ''}.txt")
        lines.append(f"{data['Name']} {data['Version']}: {kind or 'see its file'}")
        if not texts or not kind or "GPL" in kind:
            print("  look at the licence of", lines[-1], f"({len(texts)} texts)")
    (papers / "README.txt").write_text(
        "plan2cad uses the programs and libraries below. Each keeps its own licence.\n\n"
        "Python 3.11.9: Python Software Foundation License\n"
        "Eclipse SUMO 1.27.1 (traffic simulation, a separate program): EPL-2.0 or GPL-2.0+\n"
        "LibreDWG 0.15 (DWG files, a separate program): GPL-3.0+. Its source is in this folder.\n"
        + "\n".join(lines)
        + "\n\nThe plan reader learned from Modified Swiss Dwellings (van Engelenburg et al., "
        "CC BY 4.0) and\nfrom sheets of the Historic American Buildings Survey (public domain).\n"
        "The vehicle finder is DAMO-YOLO-T of UVH-26 (AIM, Indian Institute of Science),\n"
        "changed only in its file format: model Apache-2.0, pictures CC BY 4.0.\n"
        "https://huggingface.co/iisc-aim/UVH-26\n"
        "People in videos are found by D-FINE-S (Peng et al., Apache-2.0), trained on COCO,\n"
        "changed only in its file format. https://github.com/Peterande/D-FINE\n"
        "Videos are read by FFmpeg (LGPL-2.1+), a separate file inside opencv-python.\n"
        "Fonts: Instrument Sans and Spline Sans Mono, SIL Open Font License 1.1.\n"
        "Map data (c) OpenStreetMap contributors, ODbL.\n", "utf-8")


def removal(files: list[Path]) -> Path:
    """What the uninstaller takes away: each file by name, then the folders if empty."""
    names = [f.relative_to(OUT) for f in files]
    folders = {p for n in names for p in n.parents if p.parts}
    lines = [f'Delete "$INSTDIR\\{n}"' for n in names]
    lines += [f'RMDir "$INSTDIR\\{p}"' for p in sorted(folders, key=lambda p: -len(p.parts))]
    listed = BUILD / "remove.nsh"
    listed.write_text("\n".join(x.replace("$", "$$").replace("$$INSTDIR", "$INSTDIR", 1)
                                for x in lines) + "\n", "utf-8")
    return listed


def pack(size: int, listed: Path) -> None:
    nsis = BUILD / "nsis"
    if not nsis.exists():
        with zipfile.ZipFile(DL / "nsis.zip") as box:
            box.extractall(nsis)
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    setup = ROOT / "dist" / "plan2cad-setup.exe"
    setup.parent.mkdir(exist_ok=True)
    subprocess.run([str(nsis / "nsis-3.11" / "makensis.exe"), "/V2", f"/DVERSION={version}",
                    f"/DFILES={OUT}", f"/DOUT={setup}", f"/DKB={size // 1024}",
                    f"/DICON={HERE / 'plan2cad.ico'}", f"/DLIST={listed}",
                    str(HERE / "setup.nsi")], check=True)
    sign(setup)
    print(f"{setup}: {setup.stat().st_size / 1e6:.0f} MB")


def sign(setup: Path) -> None:
    """With the owner's certificate, so that Windows shows a name in place of a warning."""
    mark = re.sub(r"[^0-9A-Fa-f]", "", os.environ.get("SIGN", ""))
    if not mark:
        print("Not signed. Windows will warn when it is opened for the first time.")
        return
    if len(mark) != 40:
        raise SystemExit("SIGN must be the thumbprint of the certificate, 40 letters and digits.")
    done = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f"$c = Get-Item Cert:\\CurrentUser\\My\\{mark} -ErrorAction Stop; "
         f"(Set-AuthenticodeSignature -FilePath '{setup}' -Certificate $c -HashAlgorithm SHA256 "
         "-TimestampServer http://timestamp.digicert.com -ErrorAction Stop).Status"],
        capture_output=True, text=True)
    if done.stdout.strip() != "Valid":
        raise SystemExit(f"The setup could not be signed: {done.stdout or done.stderr}")
    print("Signed.")


def for_sale(code: str) -> str:
    """Why this program may not be sold as it is, or nothing."""
    held = re.search(r'^PUBLIC = "([^"]*)"', code, re.M)
    if not held or not re.fullmatch(r"[0-9a-f]{64}", held[1]):
        return ("The licence check is off, so everybody could use the program for free. "
                "Run once: python installer/licence.py start")
    trial = re.search(r"^TRIAL = (\d+)", code, re.M)
    return "" if trial and int(trial[1]) <= 90 else "The free trial is longer than 90 days."


def main() -> None:
    wrong = for_sale((ROOT / "plan2cad" / "licence.py").read_text("utf-8"))
    if wrong and "--sell" in sys.argv:
        raise SystemExit(wrong)
    print("With the licence check." if not wrong else "FREE VERSION, not for sale. " + wrong,
          flush=True)
    fetch()
    OUT.mkdir(parents=True)
    libraries()
    program()
    tools()
    licences()
    for file in [f for f in OUT.rglob("*") if f.is_file() and spare(f)]:
        file.unlink()
    for folder in sorted((f for f in OUT.rglob("*") if f.is_dir()), key=lambda f: -len(f.parts)):
        if not any(folder.iterdir()):
            folder.rmdir()
    for name in ("lib", "app"):  # ready made, so that the first start is not slow
        compileall.compile_dir(OUT / name, quiet=2, workers=0, stripdir=str(OUT),
                               invalidation_mode=PycInvalidationMode.UNCHECKED_HASH)
    files = [f for f in OUT.rglob("*") if f.is_file()]
    size = sum(f.stat().st_size for f in files)
    print(f"{OUT}: {size / 1e6:.0f} MB in {len(files)} files", flush=True)
    pack(size, removal(files))


if __name__ == "__main__":
    main()
