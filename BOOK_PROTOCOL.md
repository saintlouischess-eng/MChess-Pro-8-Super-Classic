# Classic book reader

`classic-book-host.exe` is a standalone Windows x64 program. It opens a local book provider and accepts chess positions on standard input. Any local program can use the protocol. A client can also implement the protocol with its own book. The Windows edition of Classic includes both this helper and its book provider. Developers can also run the helper independently with the path to a provider.

```powershell
.\classic-book-host.exe "C:\path to local components\book_display.dll"
```

The program writes `READY 1` when the provider opens successfully. Send one ASCII command per line, with a literal **tab** between fields. Every command receives one line in response. LF and CRLF are accepted. The first four FEN fields are required. The halfmove clock and move number may also be supplied. Use orthodox chess positions with ordinary KQkq castling rights. An en passant square is used for lookup when the moving side can make a pseudo-legal en passant capture.

| Command and its tab-separated fields | Reply |
| --- | --- |
| `LIST`, FEN | `MOVES` followed by zero or more space-separated `uci:grade` entries in book display order. The client checks legality in the supplied position. |
| `PICK`, FEN, mode, seed, candidates | `PICKED` followed by a space, the selected UCI move or `-`, another space, and the updated unsigned 32-bit seed. |
| `QUIT` | `BYE`. The process exits. Closing standard input also exits. |

For `PICK`, send `Tournament`, `Standard`, or `Variety` with the capitalization shown. Supply a decimal seed from 0 through 4294967295. Candidates are legal moves in the supplied position, each followed by a colon and a grade from 0 through 7. Separate candidates with single spaces, preserving their order. For an empty list, keep the final tab and leave the last field empty. Promotions use standard lowercase UCI suffixes, for example `a7a8n:7`. The reader accepts up to 256 candidates and 8,191 bytes per line including an optional carriage return.

For example, this PowerShell session requests a forced knight promotion from a local provider. PowerShell's backtick-t produces the tab characters.

```powershell
$fen = "7k/P7/8/8/8/8/8/7K w - - 0 1"
@("PICK`t$fen`tTournament`t42`ta7a8n:7", "QUIT") | .\classic-book-host.exe ".\book_display.dll"
```

The three output lines are `READY 1`, `PICKED a7a8n 42`, and `BYE`. A rejected command produces `ERROR` followed by a short description. The next command can still be submitted. A failure to open the provider or find its entry points produces an error on stdout and a nonzero exit code.

## Building the reader

Run `python build_book_host.py` from the Classic source directory with x86-64 MinGW-w64 GCC available. Use `--cc` to select a compiler or `--out` to select a destination. The build compiles only `native/book_host.c`. It uses Windows system import libraries for Kernel32 and Shell32 and links without a C runtime. The reader, this protocol document and its build script are available under the [Zero-Clause BSD license](native/BOOK_HOST_LICENSE.txt).
