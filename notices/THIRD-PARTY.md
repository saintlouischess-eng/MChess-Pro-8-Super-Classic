# Super Classic distribution notices

The Classic Windows interface, local setup program, generated four-square icon and synthesized sound cues are copyright 2026 Engine Arena contributors and licensed under GPL-3.0-or-later. Mark Young designed the application. OpenAI Codex implemented it under his direction. The corresponding GUI source, freezer specification, build script and offline dependencies accompany this release. See [the GPL](Application-GPL-3.txt).

The standalone Win64 book reader, its build script and its FEN/UCI text protocol use the Zero-Clause BSD license. Its executable uses Windows system APIs. Source and terms are in `native/book_host.c` and `native/BOOK_HOST_LICENSE.txt` in the source kit.

## MChess components included in the Windows application

The files `native/search.patch`, `native/classic_memory.zig` and `book_display.zig` belong to the separate native engine and book build. They are provided under the attached PolyForm Noncommercial 1.0.0 terms. The public Super port is pinned in `native-build.lock.json`. [Super release source](https://github.com/saintlouischess-eng/MChess-Pro-8-Super/tree/cecf94b3080caeb0a53d7537f19de2578511b7de) · [Full upstream terms](Super-PolyForm.txt)

Required Notice: Copyright (c) 2026 Steve Maughan (this rewrite).

Required Notice: MChess Professional 8, on which this rewrite is based, is copyright (c) 1998 Marty Hirsch.

Marty Hirsch and the original MChess team created MChess Professional 8. The original DOS materials, evaluation data and tablebases retain their owners’ rights. The 1998 opening book is copyright Sandro Necchi. Steve Maughan created the native restoration. Engine Arena contributed Super’s multicore and Classic integration work. The Windows application includes the native engine, book provider and DOS graphics. The GUI license applies to the GUI code; the upstream license describes the scope of the rewrite. [Original restoration](https://github.com/stevemaughan/MChess-Pro-8.0-UCI-Compatible)

## Libraries, runtime and build tools

| Component | Terms, source and attribution |
| --- | --- |
| python-chess 1.11.2 (PyPI package `chess`) | Copyright Niklas Fiekas and contributors. GPL-3.0-or-later. The unmodified upstream source distribution is included as `third-party-sources/chess-1.11.2.tar.gz`. Its Python sources are also present in the offline wheel. [Project](https://github.com/niklasf/python-chess) · [License](chess/LICENSE.txt) |
| Pillow 12.0.0 | Copyright Secret Labs AB, Fredrik Lundh, Jeffrey A. Clark and contributors. MIT-CMU and the component licenses in the wheel. This product includes software developed by the FreeType Project and uses FreeType under the FreeType Project License. This software is based in part on the work of the Independent JPEG Group. The complete component notices accompany the binary. [Source release](https://pypi.org/project/pillow/12.0.0/#files) · [Pillow and codec licenses](Pillow/LICENSE) |
| Lichess opening names and lines | The `assets/a.tsv` through `assets/e.tsv` source tables and generated `eco.json` derive from the CC0 chess-openings dataset. [Upstream](https://github.com/lichess-org/chess-openings) · [CC0 terms](Lichess-CC0.txt) |
| CPython for Windows | Python Software Foundation and other contributors. The build includes the interpreter’s full Windows license file and its additional notices for incorporated code and the Microsoft runtime. The reference build uses CPython 3.12.14 x64. [CPython 3.12.14 source](https://www.python.org/downloads/release/python-31214/) · [Windows terms](CPython-Windows.txt) · [Python component notices](CPython-3.12.14-LICENSE.rst) |
| Tcl and Tk | Regents of the University of California, Sun Microsystems, Scriptics, ActiveState and other contributors. The reference interpreter uses Tcl/Tk 8.6.12. [Tcl sources](https://github.com/tcltk/tcl/tree/core-8-6-12) · [Tcl license](Tcl.txt) · [Tk sources](https://github.com/tcltk/tk/tree/core-8-6-12) · [Tk license](Tk.txt) |
| CPython native libraries | OpenSSL, libffi, Expat, zlib, liblzma/XZ, bzip2 and SQLite retain their upstream notices. The reference environment reports OpenSSL 3.5.8, Expat 2.8.3, zlib 1.3.2 and SQLite 3.53.1. [OpenSSL](https://github.com/openssl/openssl/tree/openssl-3.5.8) · [libffi](https://github.com/libffi/libffi) · [Expat](https://github.com/libexpat/libexpat/tree/R_2_8_3) · [zlib](https://github.com/madler/zlib/tree/v1.3.2) · [XZ](https://tukaani.org/xz/) · [bzip2](https://sourceware.org/bzip2/) · [SQLite](https://sqlite.org/src/home) |
| PyInstaller 6.19.0 and its build dependencies | The unmodified PyInstaller bootloader uses the upstream GPL exception for frozen applications. PyInstaller's full terms and the build dependencies’ notices are included. The nine Python projects’ source releases accompany the offline build wheels. [PyInstaller licensing](https://pyinstaller.org/en/v6.19.0/license.html) · [Full PyInstaller terms](PyInstaller/COPYING.txt) |

`dependencies.json` records the exact artifacts, upstream release URLs, roles, and SHA-256 digests. The locally generated chess wheel was built from the listed PyPI source distribution using the pinned setuptools. Redistribution of the Windows executable is accompanied by the matching source kit.
