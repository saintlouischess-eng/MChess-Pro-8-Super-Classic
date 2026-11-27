"""Inspect the frozen starter's actual contents without running the application."""
import argparse
import hashlib
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader


def audit(path):
    archive = CArchiveReader(str(path))
    paths = {item.replace("\\", "/"): item for item in archive.toc}
    sounds = ("capture", "castle", "check", "computer", "end", "error", "human", "move", "promotion")
    expected = {"assets/app.ico", "assets/eco.json", "assets/classic-book-host.exe",
                *("assets/sounds/" + sound + ".wav" for sound in sounds)}
    actual = {item for item in paths if item.startswith("assets/")}
    if expected != actual:
        raise ValueError(f"Unexpected asset difference: {sorted(expected ^ actual)}")
    forbidden = {"book_display.dll", "mchess-pro-8-super-classic-win64.exe", "mchess-windows-x64.exe",
                 "classic.ico", "dgroup", "dgroup.bin", "glyphs.json", "menubar.png",
                 "pieces.png", "splash.png", "prbook.m80"}
    runtime_dlls = {"python312.dll", "vcruntime140.dll", "vcruntime140_1.dll", "libffi-8.dll",
                    "sqlite3.dll", "tcl86t.dll", "tk86t.dll", "libcrypto-3-x64.dll", "libssl-3-x64.dll"}
    for item in paths:
        name = Path(item).name.lower()
        if name.endswith(".dll") and name not in runtime_dlls:
            raise ValueError(f"Unexpected Windows runtime library: {item}")
        if name in forbidden or name.startswith("m80key.") or name.endswith(".m80"):
            raise ValueError(f"Private component found in public archive: {item}")
    for item in ("LICENSE", "book_display.zig", "native/search.patch", "native/classic_memory.zig",
                 "native-build.lock.json", "BOOK_PROTOCOL.md", "native/BOOK_HOST_LICENSE.txt",
                 "notices/THIRD-PARTY.md", "notices/Super-PolyForm.txt", "notices/chess/LICENSE.txt"):
        if item not in paths:
            raise ValueError(f"Missing public resource: {item}")
    pyz = archive.open_embedded_archive("PYZ.pyz")
    for name in ("component_setup", "runtime_components", "provision_graphics", "release_build_native", "book_panel"):
        if name not in pyz.toc:
            raise ValueError(f"Missing public Python module: {name}")
    host = archive.extract(paths["assets/classic-book-host.exe"])
    if hashlib.sha256(host).hexdigest() != "cbfdad243e1b5add9648b1f152aa7f38702fa167e69da441e4af93b7b38fb6c2":
        raise ValueError("The embedded protocol host has unexpected bytes.")
    print(f"Public archive passed asset allowlist and required setup/notice checks ({len(paths)} entries).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    audit(parser.parse_args().executable)
