"""Inspect a standalone Classic archive and verify the embedded game without running it."""
import argparse
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import zlib

from PyInstaller.archive.readers import CArchiveReader
from runtime_components import COMPONENT_ENGINE, COMPONENT_BOOK, MANIFEST, PAYLOAD, rename_component_directory, verify_install


COMPONENT_PREFIX = "components/1.0/"

def extract_game(path, archive, paths, output):
    expected = {COMPONENT_PREFIX + name for name in (*PAYLOAD, MANIFEST)}
    actual = {name for name in paths if name.casefold().startswith("components/")}
    if actual != expected:
        raise ValueError(f"Standalone components differ: {sorted(expected ^ actual)}")
    output.mkdir()
    with path.open("rb") as stream:
        for name in (*PAYLOAD, MANIFEST):
            key = paths[COMPONENT_PREFIX + name]
            offset, compressed, size, flag, kind = archive.toc[key]
            limit = {COMPONENT_ENGINE: 32_000_000, COMPONENT_BOOK: 8_000_000}.get(name, 1_000_000)
            if kind not in ("x", "b") or not 0 < size <= limit or not 0 < compressed <= limit + 65_536 or flag not in (0, 1):
                raise ValueError(f"Invalid archived size or type for {name}")
            stream.seek(archive._start_offset + offset)
            data = stream.read(compressed)
            if len(data) != compressed:
                raise ValueError(f"Truncated component: {name}")
            if flag:
                decoder = zlib.decompressobj()
                data = decoder.decompress(data, size + 1)
                if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                    raise ValueError(f"Invalid compressed component: {name}")
            if len(data) != size:
                raise ValueError(f"Invalid component length: {name}")
            target = output / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(data)
    return verify_install(output)


def audit(path, components=None, extract=None):
    archive = CArchiveReader(str(path))
    paths = {item.replace("\\", "/"): item for item in archive.toc}
    if extract is not None:
        if extract.exists():
            raise ValueError(f"Choose a new component directory: {extract}")
        extract.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=extract.parent) as scratch:
            pack = Path(scratch) / "game"
            extract_game(path, archive, paths, pack)
            rename_component_directory(pack, extract)
        print(f"Verified and extracted standalone game components to {extract}")
        return
    with TemporaryDirectory() as scratch:
        pack = Path(scratch) / "game"
        result = extract_game(path, archive, paths, pack)
        if components is not None and (result != verify_install(components)
                or (pack / MANIFEST).read_bytes() != (components / MANIFEST).read_bytes()):
            raise ValueError("Embedded components differ from the build inputs.")
    sounds = ("capture", "castle", "check", "computer", "end", "error", "human", "move", "promotion")
    expected = {"assets/app.ico", "assets/eco.json", "assets/classic-book-host.exe",
                *("assets/sounds/" + sound + ".wav" for sound in sounds)}
    actual = {item for item in paths if item.startswith("assets/")}
    if expected != actual:
        raise ValueError(f"Unexpected asset difference: {sorted(expected ^ actual)}")
    forbidden = {Path(name).name.lower() for name in (*PAYLOAD, MANIFEST)}
    forbidden.update({"mchess-windows-x64.exe", "dgroup", "dgroup.bin", "prbook.m80", "splash.png"})
    runtime_dlls = {"python312.dll", "vcruntime140.dll", "vcruntime140_1.dll", "libffi-8.dll",
                    "sqlite3.dll", "tcl86t.dll", "tk86t.dll", "libcrypto-3-x64.dll", "libssl-3-x64.dll"}
    for item in paths:
        if item.startswith(COMPONENT_PREFIX):
            continue
        name = Path(item).name.lower()
        if name.endswith(".dll") and name not in runtime_dlls:
            raise ValueError(f"Unexpected Windows runtime library: {item}")
        if name in forbidden or name.startswith("m80key.") or name.endswith(".m80"):
            raise ValueError(f"Unexpected component outside its embedded game directory: {item}")
    for item in ("LICENSE", "book_display.zig", "native/search.patch", "native/classic_memory.zig",
                 "native-build.lock.json", "BOOK_PROTOCOL.md", "native/BOOK_HOST_LICENSE.txt",
                 "notices/THIRD-PARTY.md", "notices/Super-PolyForm.txt", "notices/chess/LICENSE.txt"):
        if item not in paths:
            raise ValueError(f"Missing public resource: {item}")
    pyz = archive.open_embedded_archive("PYZ.pyz")
    for name in ("runtime_components", "provision_graphics", "release_build_native", "book_panel"):
        if name not in pyz.toc:
            raise ValueError(f"Missing public Python module: {name}")
    host = archive.extract(paths["assets/classic-book-host.exe"])
    if hashlib.sha256(host).hexdigest() != "cbfdad243e1b5add9648b1f152aa7f38702fa167e69da441e4af93b7b38fb6c2":
        raise ValueError("The embedded protocol host has unexpected bytes.")
    print(f"Standalone archive passed engine, book, original graphics, component manifest and notice checks ({len(paths)} entries).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--components", type=Path, help="compare with verified local build inputs")
    mode.add_argument("--extract-components", type=Path, help="create a new verified directory for a rebuild")
    args = parser.parse_args()
    audit(args.executable, args.components, args.extract_components)
