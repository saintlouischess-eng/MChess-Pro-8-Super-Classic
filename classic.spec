# -*- mode: python ; coding: utf-8 -*-
"""One-file Windows application. Game components are embedded as verified data."""
import hashlib
import json
import os
from pathlib import Path
import sys

src = Path(SPECPATH)
assets = src / "assets"
sys.path.insert(0, str(src))
from runtime_components import MANIFEST, PAYLOAD, check_destination, verify_install

if not os.environ.get("MCHESS_CLASSIC_BUILD_COMPONENTS"):
    raise SystemExit("Use build_public.py --components DIR to supply the verified components.")
components = Path(os.environ["MCHESS_CLASSIC_BUILD_COMPONENTS"]).resolve()
check_destination(components)
verify_install(components)
host = assets / "classic-book-host.exe"
if hashlib.sha256(host.read_bytes()).hexdigest() != "cbfdad243e1b5add9648b1f152aa7f38702fa167e69da441e4af93b7b38fb6c2":
    raise SystemExit("The standalone book protocol host does not match the reviewed release.")
for module in ("component_setup.py", "release_build_native.py", "provision_graphics.py", "runtime_components.py"):
    if not (src / module).is_file():
        raise SystemExit(f"Missing setup source: {module}")

data = [(str(assets / name), "assets") for name in ("app.ico", "eco.json")]
sounds = ("capture", "castle", "check", "computer", "end", "error", "human", "move", "promotion")
data += [(str(assets / "sounds" / (name + ".wav")), "assets/sounds") for name in sounds]
data += [(str(src / path), str(Path(path).parent)) for path in (
    "native-build.lock.json", "book_display.zig", "native/search.patch", "native/classic_memory.zig",
    "BOOK_PROTOCOL.md", "native/BOOK_HOST_LICENSE.txt", "LICENSE",
)]
for name in json.loads((src / "notices/files.json").read_text(encoding="utf-8")):
    data.append((str(src / "notices" / name), str(Path("notices") / Path(name).parent)))
data += [(str(Path(sys.base_prefix) / "LICENSE.txt"), "notices/build-runtime")]

bundle = Analysis([str(src / "classic.py")], pathex=[str(src)], binaries=[(str(host), "assets")],
                  datas=data, hiddenimports=[], excludes=["numpy", "scipy", "matplotlib", "IPython",
                  "pytest", "PyQt5", "PyQt6", "PySide6"])
# Windows 10/11 provide the Universal CRT and Windows API sets. Some Windows
# SDKs and unrelated apps add downlevel copies to PATH, which a freezer can see.
def system_runtime(name):
    name = Path(name).name.lower()
    return name == "ucrtbase.dll" or name.startswith(("api-ms-win-", "ext-ms-win-"))

bundle.binaries = [entry for entry in bundle.binaries if not system_runtime(entry[0])]
# The engine and book DLL run in separate processes and have their own native
# build. Preserve their verified bytes without binary rewriting or UPX.
bundle.datas.extend(("components/1.0/" + name, str(components / name), "DATA")
                    for name in (*PAYLOAD, MANIFEST))
exe = EXE(PYZ(bundle.pure), bundle.scripts, bundle.binaries, bundle.datas, [],
          name="MChess Pro 8 Super Classic", console=False, upx=False, icon=str(components / "graphics/classic.ico"),
          version=str(src / "windows-version.txt"))
