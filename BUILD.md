# Rebuild the standalone Windows application

For playing chess, download and double-click the [Windows EXE](https://github.com/saintlouischess-eng/MChess-Pro-8-Super-Classic/releases/latest/download/MChess-Pro-8-Super-Classic-Windows-x64.exe). The steps below are for developers building another copy.

Use CPython 3.12 x64 for Windows with Tk and venv/ensurepip. Download the source kit and the standalone Windows executable **from the same release**. Extract the source kit. Open PowerShell in its source directory and run:

```powershell
py -3.12 build_public.py --components-from-exe "C:\Downloads\MChess-Pro-8-Super-Classic-Windows-x64.exe"
```

Substitute the path where you saved the EXE. The builder reads and verifies the native program, book provider and artwork from that file. Alternatively, supply a previously verified component directory using `--components "C:\Path\To\Components"`. Windows users only need the finished executable to play.

The build creates an isolated Python environment, installs the locked offline wheels, freezes the executable, and audits its archive. The result is `dist/MChess Pro 8 Super Classic.exe`. Use `--work PATH` and `--dist PATH` to choose the build and output directories. The reference interpreter is CPython 3.12.14 x64.

The native build recipe is in `release_build_native.py` with its pinned prerequisites in `native-build.lock.json`. The supplied book host can also be rebuilt with x86-64 MinGW-w64 GCC. Its source and command-line protocol are documented in [BOOK_PROTOCOL.md](BOOK_PROTOCOL.md).

`requirements-build.lock` pins the wheels. `dependencies.json` records their origins and SHA-256 hashes along with the corresponding sources in `third-party-sources/`. [Component licenses and credits](notices/THIRD-PARTY.md)
