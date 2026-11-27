"""Build the standalone Win64 book protocol tool with x86-64 MinGW-w64 GCC.

SPDX-License-Identifier: 0BSD (native/BOOK_HOST_LICENSE.txt).
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess


def main():
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", help="path to an x86-64 MinGW-w64 GCC executable")
    parser.add_argument("--out", type=Path, default=here / "assets/classic-book-host.exe")
    args = parser.parse_args()
    choices = (shutil.which("x86_64-w64-mingw32-gcc"), shutil.which("gcc"),
               "C:/msys64/ucrt64/bin/gcc.exe")
    cc = args.cc or next((path for path in choices if path and Path(path).is_file()), None)
    if not cc:
        parser.error("Install x86-64 MinGW-w64 GCC or specify --cc.")
    cc = Path(shutil.which(cc) or cc).resolve()
    compiler_env = dict(os.environ, PATH=str(cc.parent) + os.pathsep + os.environ.get("PATH", ""))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        cc, "-std=c11", "-Os", "-Wall", "-Wextra", "-Werror", "-ffreestanding",
        "-fno-builtin", "-fno-stack-protector", "-nostdlib", "-s",
        "-Wl,-e,book_main,--subsystem,console,--no-insert-timestamp",
        str(here / "native/book_host.c"), "-lkernel32", "-lshell32",
        "-o", str(args.out),
    ], check=True, env=compiler_env)
    print(args.out.resolve())


if __name__ == "__main__":
    main()
