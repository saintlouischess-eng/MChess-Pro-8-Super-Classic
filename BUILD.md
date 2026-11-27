# Build the Windows 10/11 x64 application

Install an x64 CPython 3.12 distribution on Windows 10 or 11 with Tcl/Tk, the standard library and venv/ensurepip. The release kits include all nine pinned Python packages. From the source directory, run

```powershell
py -3.12 build_public.py
```

The script verifies the SHA-256 of every wheel and source archive, creates a fresh virtual environment, installs only the locked wheels with PyPI access disabled, builds the windowed executable and inspects its archive. The output is `dist/MChess Pro 8 Super Classic.exe`. To choose temporary and output folders, supply `--work PATH --dist PATH`. A locally installed CPython 3.12 x64 executable can substitute for `py -3.12`. The reference build used 3.12.14. An interpreter supplied by another distributor can yield a different executable checksum.

The standalone book reader in `assets/classic-book-host.exe` is checked by SHA-256 before and after freezing. The reference helper was compiled with the x86-64 MSYS2 UCRT64 MinGW-w64 GCC toolchain. To compare it to a rebuild, run

```powershell
py -3.12 build_book_host.py --out build/rebuilt-book-host.exe
Get-FileHash build/rebuilt-book-host.exe,assets/classic-book-host.exe
```

Other GCC versions may produce different bytes. See [the protocol and helper build options](BOOK_PROTOCOL.md).

The originals are supplied during component setup. The starter build needs the public files in this checkout. Its project-owned resources consist of the independent book reader, the generated icon, opening names, synthesized sounds, the local provisioning recipe and notices.

`requirements-build.lock` authenticates the wheels used by pip. `dependencies.json` records their origins and the digests of the matching source archives in `third-party-sources/`. The preferred source for python-chess is the included `chess-1.11.2.tar.gz` from PyPI. [Component licenses and attributions](notices/THIRD-PARTY.md)
