"""Build the standalone Windows x64 application with CPython 3.12 and Tcl/Tk."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import venv


HERE = Path(__file__).resolve().parent


def verify_dependencies():
    manifest = json.loads((HERE / "dependencies.json").read_text(encoding="utf-8"))
    for record in manifest:
        path = HERE / record["file"]
        if not path.is_file():
            raise SystemExit(f"Missing release dependency: {path}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
            raise SystemExit(f"Dependency checksum mismatch: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=HERE / "build/public")
    parser.add_argument("--dist", type=Path, default=HERE / "dist")
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--components", type=Path, metavar="DIR",
                         help="verified component directory to include in the standalone executable")
    sources.add_argument("--components-from-exe", type=Path, metavar="EXE",
                         help="read verified components from a released standalone Classic executable")
    args = parser.parse_args()
    if (sys.platform != "win32" or struct.calcsize("P") != 8 or sys.version_info[:2] != (3, 12)
        or platform.machine().lower() not in {"amd64", "x86_64"}):
        parser.error("Use a 64-bit x86 Windows CPython 3.12 installation with Tk.")
    import tkinter
    tkinter.Tcl()
    verify_dependencies()
    work, dist = args.work.resolve(), args.dist.resolve()
    components = args.components.resolve() if args.components is not None else None
    if components is not None and not (components / "component-pack.json").is_file():
        parser.error(f"Missing component manifest in {components}")
    if args.components_from_exe is not None and not args.components_from_exe.is_file():
        parser.error(f"Missing standalone release executable: {args.components_from_exe}")
    work.mkdir(parents=True, exist_ok=True)
    # A fresh isolated environment prevents a globally installed PyInstaller hook
    # or unrelated library from altering the archive. Never clear a user directory.
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(prefix="classic-freezer-", dir=work) as scratch:
        temporary = Path(scratch)
        envdir = temporary / "venv"
        venv.EnvBuilder(with_pip=True).create(envdir)
        python = envdir / "Scripts/python.exe"
        env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONHASHSEED="0",
                   PYINSTALLER_CONFIG_DIR=str(temporary / "pyinstaller-cache"),
                   PIP_DISABLE_PIP_VERSION_CHECK="1", SOURCE_DATE_EPOCH="1795737600")
        env.pop("PYTHONPATH", None)
        subprocess.run([python, "-I", "-m", "pip", "--isolated", "install", "--no-index",
                        "--find-links", HERE / "wheelhouse", "--only-binary", ":all:", "--require-hashes",
                        "-r", HERE / "requirements-build.lock"], env=env, check=True)
        if args.components_from_exe is not None:
            components = temporary / "release-components"
            subprocess.run([python, HERE / "audit_public.py", args.components_from_exe.resolve(),
                            "--extract-components", components], env=env, check=True)
        env["MCHESS_CLASSIC_BUILD_COMPONENTS"] = str(components)
        subprocess.run([python, "-I", "-m", "PyInstaller", "--clean", "--noconfirm",
                        "--distpath", dist, "--workpath", temporary / "pyinstaller",
                        HERE / "classic.spec"], env=env, check=True)
        executable = dist / "MChess Pro 8 Super Classic.exe"
        subprocess.run([python, HERE / "audit_public.py", executable, "--components", components],
                       env=env, check=True)
        print(f"{executable}  SHA-256 {hashlib.sha256(executable.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
