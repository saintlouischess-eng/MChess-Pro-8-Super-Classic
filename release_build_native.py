"""Build Classic's two private Windows x64 components from source and local engine data.

Pass your legally obtained upstream v1.0 Windows x64 executable to --upstream-engine.
Git for Windows (git apply) and Python 3.10+ are required. The pinned public Super
source and Zig compiler archives may be downloaded or provided from a local cache.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import runpy
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile


HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "native-build.lock.json").read_text(encoding="utf-8"))
ENGINE = "MChess-Pro-8-Super-Classic-Win64.exe"
BOOK = "book_display.dll"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label}: expected SHA-256 {expected}, got {actual}")


def verify_component(path, name=None):
    """Return the actual file SHA-256. Reject any unexpected component contents."""
    path = Path(path)
    name = name or path.name
    if name == BOOK:
        digest = sha256(path)
        verify(digest, LOCK["components"][BOOK], name)
        return digest
    if name != ENGINE:
        raise ValueError(f"Unknown Classic component: {name}")
    metadata = LOCK["engine_linker_metadata"]
    if path.stat().st_size != metadata["file_size"]:
        raise ValueError(f"Unexpected Classic engine size: {path}")
    data = bytearray(path.read_bytes())
    actual = hashlib.sha256(data).hexdigest()
    # LLD varies three copies of its timestamp and eight bytes of its CodeView
    # PDB identifier across checkout paths. All other bytes must match Classic.
    timestamps = [data[i:i+4] for i in metadata["timestamp_offsets"]]
    if any(timestamp != timestamps[0] for timestamp in timestamps):
        raise ValueError(f"Inconsistent Classic engine linker timestamps: {path}")
    for offset in metadata["timestamp_offsets"]:
        data[offset:offset+4] = bytes(4)
    offset = metadata["pdb_identifier_offset"]
    data[offset:offset+8] = bytes(8)
    verify(hashlib.sha256(data).hexdigest(), metadata["normalized_sha256"], name)
    return actual


def build_message(message):
    if sys.stdout is not None:
        print(message, flush=True)


def manifest(root, files):
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        digest.update(bytes.fromhex(sha256(path)))
    return digest.hexdigest()


def get_archive(local_path, url, destination, progress):
    if local_path:
        return local_path
    progress(f"Downloading {url}")
    with urlopen(url, timeout=120) as response, destination.open("wb") as output:
        shutil.copyfileobj(response, output)
    return destination


def prepare_super(archive, stage):
    pin = LOCK["super"]
    prefix = f"MChess-Pro-8-Super-{pin['commit']}/"
    build_files = ["build.zig", "build.zig.zon"]
    data_script = "tools/smp/release_data.py"
    with ZipFile(archive) as source:
        names = [PurePosixPath(name[len(prefix):]) for name in source.namelist()
                 if name.startswith(prefix)]
        zig_files = sorted(path.as_posix() for path in names
                           if path.parent == PurePosixPath("src") and path.suffix == ".zig"
                           and path.name.isascii() and path.stem.replace("_", "").isalnum())
        if not zig_files:
            raise ValueError(f"Super source archive must contain commit {pin['commit']}")
        files = build_files + zig_files
        for name in [*files, "LICENSE", data_script]:
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with source.open(prefix + name) as src, path.open("wb") as dst:
                shutil.copyfileobj(src, dst)
    # Hash the source contents, so transport-level GitHub ZIP recompression is harmless.
    verify(manifest(stage, [stage / name for name in files]), pin["source_manifest_sha256"],
           "Super build source")
    verify(sha256(stage / "LICENSE"), pin["license_sha256"], "Super license")
    verify(sha256(stage / data_script), pin["release_data_script_sha256"], "Super release_data.py")
    return stage / data_script


def compile_components(stage, scratch, zig):
    env = {**os.environ, "ZIG_GLOBAL_CACHE_DIR": str(scratch / "zig-cache")}
    # The display adapter uses the unmodified Super book code.
    book_stage = scratch / "book-adapter"
    shutil.copytree(stage / "src", book_stage)
    shutil.copyfile(HERE / "book_display.zig", book_stage / "book_display.zig")
    shutil.copyfile(stage / "reference/release/dgroup.bin", book_stage / "dgroup")
    shutil.copytree(stage / "reference/original/M80/PRBOOK", book_stage / "book")
    subprocess.run([zig, "build-lib", "-dynamic", "-O", "ReleaseFast", "-mcpu=baseline",
                    "-fstrip", "-fno-emit-implib", f"-femit-bin={scratch / BOOK}",
                    "book_display.zig"], cwd=book_stage, env=env, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)

    # Isolate git apply even if the temporary folder is inside a different repository.
    subprocess.run(["git", "--git-dir=.classic-no-repo", "apply", "--no-index",
                    HERE / "native/search.patch"], cwd=stage, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    shutil.copyfile(HERE / "native/classic_memory.zig", stage / "src/classic_memory.zig")
    subprocess.run([zig, "build", "-Doptimize=ReleaseFast", "-Dtarget=x86_64-windows-gnu",
                    "-Dcpu=baseline", "--prefix", "install"], cwd=stage, env=env, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    return {ENGINE: stage / "install/bin/mchess-pro-8.0-smp.exe", BOOK: scratch / BOOK}


def build_components(upstream_engine, output_dir, *, super_archive=None, zig_archive=None,
                     progress=build_message):
    """Install independently rebuilt native components. Accept Path or string inputs."""
    if os.name != "nt" or sys.maxsize <= 2**32:
        raise ValueError("Run with 64-bit Python on Windows x64.")
    if not shutil.which("git"):
        raise ValueError("Install Git for Windows and add git to PATH.")
    source_engine = Path(upstream_engine).resolve()
    owner_data = LOCK["upstream_v1"]
    verify(sha256(source_engine), owner_data["sha256"], owner_data["filename"])
    output = Path(output_dir).resolve()
    with tempfile.TemporaryDirectory(prefix="m8-") as temporary:
        scratch = Path(temporary)
        stage = scratch / "super"
        archive = get_archive(super_archive, LOCK["super"]["archive"], scratch / "super.zip", progress)
        data_script = prepare_super(archive, stage)
        progress("Preparing local inputs from the verified upstream v1.0 executable.")
        runpy.run_path(str(data_script))["extract"](source_engine)
        reference = sorted(p for p in (stage / "reference").rglob("*") if p.is_file())
        verify(manifest(stage, reference), owner_data["reference_manifest_sha256"],
               "Original engine, opening book and tablebase data")

        compiler = LOCK["zig"]
        archive = get_archive(zig_archive, compiler["archive"], scratch / "compiler.zip", progress)
        archive = Path(archive)
        verify(sha256(archive), compiler["archive_sha256"], "Zig compiler archive")
        progress(f"Extracting pinned Zig {compiler['version']}.")
        with ZipFile(archive) as package:
            package.extractall(scratch)
        zig = scratch / f"zig-x86_64-windows-{compiler['version']}" / "zig.exe"
        if subprocess.check_output([zig, "version"], text=True,
                                   creationflags=subprocess.CREATE_NO_WINDOW).strip() != compiler["version"]:
            raise ValueError("Unexpected Zig compiler version.")
        progress("Compiling the opening book helper and engine. This can take several minutes.")
        artifacts = compile_components(stage, scratch, zig)
        for name, path in artifacts.items():
            verify_component(path, name)
        artifacts["LICENSE-MChess.txt"] = stage / "LICENSE"

        # Finish all verification before installing any output. Replace each file atomically.
        output.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".m8-install-", dir=output) as install:
            for name, path in artifacts.items():
                shutil.copyfile(path, Path(install) / name)
            for name in artifacts:
                (Path(install) / name).replace(output / name)
                progress(f"{sha256(output / name)}  {output / name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-engine", required=True, type=Path,
                        help="Your local copy of Steve Maughan's official v1.0 mchess-windows-x64.exe")
    parser.add_argument("--super-archive", type=Path, help="Cached GitHub ZIP of the pinned Super commit")
    parser.add_argument("--zig-archive", type=Path, help="Cached official Windows x64 Zig ZIP")
    parser.add_argument("--output-dir", type=Path, default=HERE / "build/components",
                        help="Component installation directory (default: build/components)")
    try:
        args = parser.parse_args()
        build_components(args.upstream_engine, args.output_dir,
                         super_archive=args.super_archive, zig_archive=args.zig_archive)
    except (ValueError, OSError, BadZipFile, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Native component build failed: {exc}\n")


if __name__ == "__main__":
    main()
