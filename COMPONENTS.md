# Setting up the DOS screen and native engine

Start the Windows application and choose an input in the setup window. A component installation contains the historical engine data and artwork for use on your computer. It lives in `%LOCALAPPDATA%\MChess Pro 8 Super Classic\components\1.0`. Your settings, games and learning databases live in the parent profile. No administrator access is required.

### If you have the earlier Classic Windows executable

Select the previous all-in-one **MChess Pro 8 Super Classic.exe**. The expected SHA-256 is `ea599cd0f9cf61e3404bacb2590ab1628cea03d281f2a1aed8993f8917f336f1`. The installer reads it without running it. It verifies the engine, book provider, piece artwork, menu strip, glyphs, window icon and splash screen. Then it opens the game. The application also accepts a complete, previously prepared component folder. Both routes work offline.

### If you are starting with the upstream engine

Use the Windows x64 `mchess-windows-x64.exe` asset from Steve Maughan's **v1.0** release. Its SHA-256 is `e144e4b074c664497e89dc7d93eca7f3f6a3aa1bc9a6f9920a5c34f30486b7e2`. This UCI engine supplies the data needed to rebuild the native engine and book provider. It contains no DOS display. The source build uses Git for Windows on PATH and a pinned Zig toolchain. Setup can download the Super source and compiler, or accept their ZIP files locally. [Upstream v1.0](https://github.com/stevemaughan/MChess-Pro-8.0-UCI-Compatible/releases/tag/v1.0) · [Pinned Super source](https://github.com/saintlouischess-eng/MChess-Pro-8-Super/tree/cecf94b3080caeb0a53d7537f19de2578511b7de)

For the screen, supply the following matching lossless images from material you may use locally:

1. The 640×480 English reference playing screen with White at the bottom after **1.g4 d5 2.a3 Bxg4**, at its original resolution and default colors. The upstream restoration identifies the reference image in its README. [Reference board](https://github.com/stevemaughan/MChess-Pro-8.0-UCI-Compatible/blob/06de342e04bbe97b0554d7222bb9a1287c578ee1/docs/images/emulator-3-first-search-move.png)
2. A second board capture with the kings on **d1/d8** and queens on **e1/e8**, or the four corresponding transparent 47×47 piece tiles. These preserve the king and queen designs on the opposite square colors.
3. A local copy of the **English DOS title screenshot**. The tested 367×271 historical PNG supplies the two emblems. Classic lays out the English text and verifies the resulting 640×480 screen pixel by pixel. A matching 640×480 Classic title capture also works. [Historical title reference](https://en.wikipedia.org/wiki/File:Title_Screen_From_MChess_Pro_Version_8.PNG)

There is no generic replacement theme. Setup checks the actual pixels and reports any mismatched file before changing the installed components. A user with only the upstream UCI executable will need matching artwork to complete this route.

### Command line

```powershell
& ".\MChess Pro 8 Super Classic.exe" --setup-components --classic-exe "D:\MyChess\Original Classic\MChess Pro 8 Super Classic.exe"
```

Alternatively use `--prepared <folder>`, or `--upstream-engine <exe> --capture <board.png> --alternate-board <alternate.png> --title <title.png>`. For a build using cached archives, add `--super-archive <source.zip> --zig-archive <compiler.zip>`. To install an isolated test instance, set `MCHESS_CLASSIC_COMPONENTS` to a dedicated folder and start the program with the same environment. These commands extract or rebuild only on the user's computer.

### Credits

Marty Hirsch created MChess. Sandro Necchi authored the opening book. Steve Maughan restored the native engine. The Engine Arena project developed Super's multicore support and this Windows interface. The rewrite's license specifies its scope and credits. The download distributes the GUI, the source/build instructions and the original book-protocol host. The historical artwork, book and evaluation data are supplied through the local setup. [Restoration license](https://github.com/stevemaughan/MChess-Pro-8.0-UCI-Compatible/blob/06de342e04bbe97b0554d7222bb9a1287c578ee1/LICENSE)
