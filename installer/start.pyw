"""Starts plan2cad as a program of its own: a window, and nothing left running when it closes."""

import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "plan2cad"
PORTS = range(8710, 8720)
NAME = b"<title>plan2cad</title>"
EDGE = r"Microsoft\Edge\Application\msedge.exe"


def ours(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as reply:
            return NAME in reply.read(4000)
    except (OSError, ValueError):
        return False


def listen() -> socket.socket | None:
    """The first free port; None if plan2cad already runs on one."""
    for port in PORTS:
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            s.close()
            if ours(port):
                show(port)
                return None
            continue
        return s
    raise RuntimeError("No free port between 8710 and 8719.")


def edge() -> str | None:
    for place in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        path = Path(os.environ.get(place) or "", EDGE)
        if path.is_absolute() and path.is_file():
            return str(path)
    return None


def show(port: int) -> subprocess.Popen | None:
    """A window without tabs, with a profile of its own so that its end can be seen."""
    page, program = f"http://127.0.0.1:{port}/", edge()
    if not program:
        webbrowser.open(page)
        return None
    return subprocess.Popen([program, f"--app={page}", f"--user-data-dir={DATA / 'window'}",
                             "--no-first-run", "--no-default-browser-check",
                             "--disable-background-mode", "--disable-sync",
                             "--window-size=1400,900"])


def message(text: str) -> None:
    import ctypes

    ctypes.windll.user32.MessageBoxW(None, text, "plan2cad", 0x10)


def main() -> None:
    os.environ["SUMO_HOME"] = str(HERE / "tools" / "sumo")
    os.environ["LIBREDWG"] = str(HERE / "tools" / "libredwg")
    door = listen()
    if door is None:
        return
    import uvicorn

    from plan2cad.server import app

    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    work = threading.Thread(target=server.run, kwargs={"sockets": [door]}, daemon=True)
    work.start()
    while work.is_alive() and not server.started:
        time.sleep(0.05)
    if not server.started:
        raise RuntimeError("The program did not start.")
    window = None if "--no-window" in sys.argv else show(door.getsockname()[1])
    begun = time.monotonic()
    if window:
        window.wait()
        if time.monotonic() - begun > 5:  # sooner: the window was handed to another process
            server.should_exit = True
    work.join()


if __name__ == "__main__":
    sys.dont_write_bytecode = True  # the uninstaller knows every file by name
    DATA.mkdir(parents=True, exist_ok=True)
    # A program without a console has nowhere to write; the log keeps the last run only.
    log = DATA / "log.txt"
    sys.stdout = sys.stderr = open(log, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    if log.stat().st_size > 1_000_000:
        sys.stdout.truncate(0)
    try:
        main()
    except Exception:
        traceback.print_exc()
        message(f"plan2cad could not start. The reason is written in\n{log}")
