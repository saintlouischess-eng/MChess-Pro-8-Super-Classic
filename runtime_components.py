"""Locate and verify Super Classic's bundled runtime or a source-build installation."""
from contextlib import contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import time

from PIL import Image

COMPONENT_ENGINE = "MChess-Pro-8-Super-Classic-Win64.exe"
COMPONENT_BOOK = "book_display.dll"
LICENSE = "LICENSE-MChess.txt"
MANIFEST = "component-pack.json"
GRAPHICS = ("pieces.png", "menubar.png", "glyphs.json", "title.png", "graphics.json", "classic.ico")
PAYLOAD = (COMPONENT_ENGINE, COMPONENT_BOOK, LICENSE, *("graphics/" + name for name in GRAPHICS))


def local_component_dir():
    override = os.environ.get("MCHESS_CLASSIC_COMPONENTS")
    if override:
        return Path(override).expanduser().absolute()
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return local / "MChess Pro 8 Super Classic" / "components" / "1.0"


def bundled_component_dir():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "components" / "1.0"
    return None


def component_dir():
    return bundled_component_dir() or local_component_dir()


def sha256(path):
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def linked(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def check_destination(directory):
    """A dedicated install destination may contain only known component files."""
    if linked(directory):
        raise ValueError(f"Choose a regular local component folder: {directory}")
    if not directory.exists():
        return
    if not directory.is_dir():
        raise ValueError(f"The component destination is not a folder: {directory}")
    for item in directory.iterdir():
        if item.name == "graphics" and item.is_dir() and not linked(item):
            if all(p.name in GRAPHICS and p.is_file() and not linked(p) for p in item.iterdir()):
                continue
        elif item.name in (COMPONENT_ENGINE, COMPONENT_BOOK, LICENSE, MANIFEST) and item.is_file() and not linked(item):
            continue
        raise ValueError(f"Choose a dedicated component folder. It contains an unrelated item: {item.name}")


def verify_payload(directory):
    from provision_graphics import verify_visuals
    from release_build_native import LOCK, verify_component

    if any(not (directory / name).is_file() for name in PAYLOAD):
        missing = next(name for name in PAYLOAD if not (directory / name).is_file())
        raise ValueError(f"Component pack is missing {missing}.")
    hashes = {name: verify_component(directory / name) for name in (COMPONENT_ENGINE, COMPONENT_BOOK)}
    hashes[LICENSE] = sha256(directory / LICENSE)
    if hashes[LICENSE] != LOCK["super"]["license_sha256"]:
        raise ValueError("The engine license does not match the pinned source release.")
    graphics = directory / "graphics"
    verify_visuals(graphics)
    provenance = json.loads((graphics / "graphics.json").read_text(encoding="utf-8"))
    if not isinstance(provenance, dict) or not all(isinstance(provenance.get(key), str) for key in ("board", "title", "alternate_squares")):
        raise ValueError("Invalid graphics source information.")
    hashes.update({"graphics/" + name: sha256(graphics / name) for name in GRAPHICS})
    return hashes


def verify_install(directory):
    hashes = verify_payload(directory)
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("version") != "1.0" or manifest.get("sha256") != hashes:
        raise ValueError("The installed files differ from the local component manifest.")
    return hashes


def previous_directory(directory):
    return directory.with_name("." + directory.name + ".previous")


@contextmanager
def install_lock(directory):
    """An OS-held lock is automatically released when the setup process exits."""
    import msvcrt

    directory.parent.mkdir(parents=True, exist_ok=True)
    lock_path = directory.with_name("." + directory.name + ".setup.lock")
    with lock_path.open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            raise ValueError("Another Classic component setup is running. Try again when it finishes.") from exc
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def rename_component_directory(source, destination):
    """Allow six seconds for transient Windows handles on a component directory."""
    delays = iter((0.1, 0.2, 0.4, 0.8, 1.6, 2.9))
    while True:
        try:
            source.rename(destination)
            return
        except OSError as exc:
            delay = next(delays, None)
            if getattr(exc, "winerror", None) not in (5, 32, 33) or delay is None:
                raise
            time.sleep(delay)


def recover_install(directory):
    """Recover a previous directory left between the two install renames."""
    previous = previous_directory(directory)
    if not directory.exists() and previous.exists():
        check_destination(previous)
        rename_component_directory(previous, directory)


def components_ready(directory=None):
    directory = Path(directory) if directory is not None else component_dir()
    try:
        if not directory.exists() and previous_directory(directory).exists():
            with install_lock(directory):
                recover_install(directory)
        verify_install(directory)
        return True
    except (OSError, ValueError, TypeError, OverflowError, SyntaxError, EOFError,
            LookupError, struct.error, Image.DecompressionBombError):
        return False
