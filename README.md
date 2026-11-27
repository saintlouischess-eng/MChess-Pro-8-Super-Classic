# MChess Pro 8 Super Classic for Windows 10 and 11 (x64)

Classic brings the 640×480 MChess DOS playing screen to Windows x64, with the Super engine, its original opening book, and persistent learning. The familiar pieces, board colors, menu lettering, opening display, clocks, startup screen and move sounds are part of the playing interface.

## Download and play

[**Download MChess Pro 8 Super Classic for Windows**](https://github.com/saintlouischess-eng/MChess-Pro-8-Super-Classic/releases/latest/download/MChess-Pro-8-Super-Classic-Windows-x64.exe)

1. Double-click the downloaded EXE.
2. At the DOS title screen, click or press any key.
3. Play White by clicking a piece and its destination, or choose **Actions → Continuous self play** to watch Super play both sides. Press **Space** to pause. Select the same menu option again to stop.

The single EXE includes the Super engine, DOS pieces and splash screen, opening book, sounds, and endgame tables. It plays offline on the first launch. If you prefer the ZIP, extract it and double-click **MChess Pro 8 Super Classic.exe** inside.

You can also drag pieces, or type a move and press Enter. F1 shows the keyboard controls. Under Actions you can trade sides, enter both sides yourself, take moves back and replay them. Closing the window saves the session. A restored game waits for your input.

Settings → Engine options reads the local engine’s UCI declarations. It provides threads, hash, ponder, move overhead, native book enablement and mode, seed, and tablebases. The first start uses one thread, 60 MiB, the original tournament book, and tablebases. Selecting **Engine defaults** restores the UCI binary’s defaults, including its book-off setting. Seed changes affect the next fresh game. Classic runs a generic Win64 engine based on the Super source, with a native extension for position learning. It closes its engine and book reader when you exit.

Levels offers fixed time, fixed depth, game clocks with increment, repeating tournament time controls and fixed nodes. Display includes board orientation, coordinates, move highlighting, move notation, square colors and nodes per second. Settings includes sound and a sound test. Analysis can request a hint, analyze continuously or run an EPD file and save the move and bm/am result for each position. File loads and saves PGN and FEN and reads EPD. The opening index accepts ECO codes or names and loads the move sequence. The board editor supports piece placement, castling rights, side to move and en passant. Modern settings and game recovery are stored in %LOCALAPPDATA%\MChess Pro 8 Super Classic.

## Playing, study and recovery

Both clocks wait for the first legal move. With a game clock and increment, the first player receives the usual increment when the move is played, then the opponent's clock starts. Super can think immediately when it plays the opening move.

**Actions → Continuous self play** lets Super play a series of games with the current level, clock, engine settings and opening variety. Classic writes each finished game to its own PGN in the window’s recovery folder under `self-play-games` before resetting the board. Press Space to pause or resume. Select Continuous self play again to stop. Ordinary **Self play** plays a single game. A recovered continuous session opens paused so a restart cannot silently start playing.

Each open Classic window has its own game recovery and settings slot. Additional windows share the personal opening-book database. F6 analyzes the displayed game position, including a resignation or time forfeit with legal moves left on the board. F4 requests a searched hint. EPD suites temporarily display their test positions; stopping or finishing restores the playing game paused. Copy FEN and Save FEN use the position on screen.

In a live game Classic adjudicates a threefold repetition when the third occurrence is on the board, and the fifty-move rule after 100 halfmoves. A saved PGN retains its recorded result while you review earlier moves. Loading an unfinished PGN for study keeps claimable draws available for continuation.

## Opening editor and learning

**Book → Vary self-play openings** is enabled on first launch. With an automatic book seed, a self-play game from the starting position remembers the book paths of the last 24 games in that window's recovery slot. At each book position it avoids the last reply played along that path when another eligible move exists, then favors the least-used alternatives. MChess breaks ties with its native book weights and a per-game random stream. Rotation ends at the first exit from book. Tournament, Standard, Variety, personal grades and forced moves still determine which moves qualify. You can turn rotation off for the original draw behavior or enter a fixed seed for reproducible games. Games against a person use the ordinary book selection.

Open **Book → Edit opening book**. Choose an existing user book or create one. Select any legal move on the board or in the list, choose a grade and click **Save grade**. Double click a move to explore the replies. **Enter variation** accepts a legal SAN or coordinate line. **Add played line** starts with the moves on your score sheet. Both can store moves for White, Black or both. **Find saved move** returns to any manual entry. A personal edit takes precedence over a learned decision. Grade 0 excludes a move from the book; Super can still discover it during a normal search. Grade 7 forces a move. A new forced move replaces the previous force at that position. **Remove my edit** restores the underlying grade.

The original book and user repertoire are combined by default. Turn off **Include original MChess book** to play your repertoire on its own. Turning off **Use opening book** bypasses book play entirely. Positions retain side to move, castling and legal en passant rights, so equivalent move orders share an entry.

**Book learning** is on by default. Classic records the first sustained group of four searched turns for each engine side after book play. After an on-board finish or resignation it can add the first searched move as grade 4, or exclude the last book move. **Learning history** shows the exact position, move, scores and result, and lets you undo or restore a lesson. A time forfeit, PGN import, analysis, hints and manual move entry do not teach moves. Switching learning off bypasses learned grades as well as collection. Personal data resides in `opening-books.sqlite3` alongside the saved game in the Windows user profile.

After an interrupted book edit, Classic checks SQLite recovery on a temporary copy before reopening the personal database. SQLite retains committed grades and lessons and rolls back unfinished edits. If another window holds an exclusive lock, play can continue with the original book when enabled. Classic retries personal-book access as moves are looked up or when you open the editor. If recovery fails, Classic leaves the database and its transaction files in place. Settings → About shows the file path and the reason. [SQLite recovery and locking](https://www.sqlite.org/lockingv3.html)

Marty Hirsch described adding moves after favorable, mostly improving evaluations and removing them after a poor book exit that deteriorated. He reported different cutoffs for White and Black. The published account gives the direction of the tests; Classic uses reconstruction values. From Super's perspective, adding requires an initial score of at least −15 cp for White or −35 for Black and a fourth score of at least +65 or +45, respectively. Improvement must reach 40 cp, with at least two nondecreasing steps and no individual fall over 20 cp. Excluding requires an initial score at most +35 or +20, a fourth score at most −65 or −80, and a decline of at least 65 cp. Each score must be an exact UCI report for the played move at depth four or greater. The final result is recorded for inspection. [Hirsch, *Machine Learning in MChess Professional*, p. 135, quoted in Book Learning](https://www.chessprogramming.org/Book_Learning#MChess)

This is a reconstruction in Classic. Its user books use SQLite and have no DOS .M80 import/export. Classic uses the native grade weighting and move-choice routines for modified positions and for varied self-play book openings. Other unmodified positions go directly to the local Super engine. The separately distributed UCI engine does not read Classic's user books.

## Position learning

**Settings → Position learning** is enabled on first launch, independently of the opening book. In games against Super and in self-play, Classic compares completed searches from the same player's successive turns. A deterioration of more than 58 internal MChess score units (about 0.29 pawn) can make the position eligible. When the new score is at least 252 units (+1.26 pawns), the DOS code also requires the previous score to exceed the new score plus one fifth of it, rounded toward zero. Classic uses the native raw scores for this decision.

Super records the played move, the position before it, the completed depth, nodes, and mover-relative evaluation. Classic accepts qualifying completed iterations of depth four or more. It skips book and tablebase shortcuts, mate scores, repeated positions and positions near the fifty-move boundary. The last two turns' scoring context is recovered with the saved game. Another game's deeper evidence can improve an entry.

**Settings → Position memory limits** controls the shared profile. **Active positions per side** defaults to **4,096** and accepts **1–65,536**. **DOS 256** selects the reported historical capacity. When White's active slots fill, a newly learned White position displaces the White position whose latest accepted learning evidence is oldest. Black has its own slots. With unlimited saved history, the displaced entry and its search evidence are retained for review. Raising the active limit restores the most recently learned capacity retirements first. Manually disabled entries stay disabled.

**Saved positions per side** defaults to **0 (unlimited)**. A finite limit counts distinct stored positions of each color, including active, archived and manually disabled entries. The limit must be at least the active setting. When space is needed, Classic permanently removes the oldest unprotected inactive entries and their search histories first, followed by the oldest eligible active entry if necessary. Manually disabled records stay protected. If they occupy every saved slot, a new position must wait for space. Reducing a limit that would delete existing evidence shows the exact numbers for White and Black before saving. Updating an older profile preserves its evidence.

The dialog shows the main SQLite file's size and space available for reuse inside it. Limits are expressed in positions. One position can accumulate multiple search observations, and deleting old positions normally makes disk pages reusable for future learning. A count limit therefore does not imply a fixed file size in MiB.

At the next search, the Classic engine checks the actual pieces, side, castling rights, en passant and halfmove count before using a memory. It can search the saved legal move earlier, including when it encounters the position deeper in a different line. At a shallow node where the live search disagrees with a deeper remembered score by at least 30 centipawns, it can verify the position one ply deeper. The move and score the engine returns come from a live search. Checking is bounded and obeys the engine's clocks and stop command.

**Settings → Learned positions** shows the board, move, depth, previous and current evaluations, and recent native search usage. You can copy a FEN, disable an individual entry, or re-enable it. Turning position learning off bypasses collection and use. Analysis and hints can consult memory; ordinary play and self-play supply its evidence. EPD batches run without this memory. The SQLite data belongs to the common Windows user profile and survives application updates.

The score-drop gate and separate switch are documented in the [MChess restoration source](https://github.com/stevemaughan/MChess-Pro-8.0-UCI-Compatible/blob/06de342e04bbe97b0554d7222bb9a1287c578ee1/src/gamemove.zig#L1339-L1348). A [reverse-engineering report](https://www.schachcomputer.info/showthread.php?p=144122#post144122) describes 256 records per side and insertion into the DOS hash table. Classic reconstructs the feature with a private search cache, live verification, and its own file format. DOS `LEARNW.M80` and `LEARNB.M80` files are not interchangeable with this database.

## Historical references and scope

- [Marty Hirsch's original interface, captured by Steve Maughan](https://github.com/stevemaughan/MChess-Pro-8.0-UCI-Compatible). The canvas follows the 640×480 VGA layout. All twelve original designs were extracted from the capture, and the reference-position reconstruction checks all 64 squares exactly.
- [Antonio Geusa's MChess Professional 8 recording](https://www.youtube.com/watch?v=Qw2WyKuK6ck). The playing screen identifies itself as M-CHESS 8. The original footage supplied the four missing square-color outlines for kings and queens. Palette classification and agreement across multiple frames recovered the masks. The complementary black and gold masks agree on every pixel for both pieces. The title artwork was redrawn from its observed block shapes. The Italian prompt is presented in English. The panel layout, move list, player clocks and navigation arrows follow the recording. The two ordinary move sounds were resynthesized at approximately 587 and 784 Hz for 145 ms, checked against moves around 1:40 and 2:27. The low tone accompanies the human and the high tone the reply in the recording. Self-play alternates by color. Other sound cues are recreations. No recording or narration is included.
- [Port and UCI documentation](https://github.com/stevemaughan/MChess-Pro-8.0-UCI-Compatible) and [Super release](https://github.com/saintlouischess-eng/MChess-Pro-8-Super/releases/tag/super-v1.0). Original engine and DOS artwork by Marty Hirsch and the MChess team, opening book by Sandro Necchi, native engine by Steve Maughan, Super multicore work by the Engine Arena project. The engine and its original data retain their existing terms. The built-in book is read-only. Personal grades and learning are stored separately. PGN, editable FEN, EPD and the opening index provide Windows equivalents for everyday play and study. The submenus and dialogs are reconstructed controls.
- The engine contains 66 original three- and four-piece table files. KPPK and KPKP were excluded upstream. The GUI forwards the tablebase switch. Continuous analysis follows the engine's documented infinite-search behavior. There are no external table downloads.
- [Lichess opening classifications](https://github.com/lichess-org/chess-openings) (CC0). These supply display names and selectable lines. Wording can differ from the DOS opening names. The original move list and its grades come from MChess's display routine.
- Legal move handling, PGN and UCI transport use python-chess 1.11.2. Raster composition uses Pillow and the Windows OEM font when available. Third-party notices are embedded. PC speaker-style cues are synthesized.

## Rebuild and verify

The source kit includes the GUI source and a hash-locked offline Python build environment. Developers can rebuild the Windows application using the release executable or a prepared component directory. [Developer build instructions](BUILD.md)

The GUI supports `--self-test <evidence-folder>` to run offscreen interactive and engine checks with a temporary game profile.

Use `--position-learning-rehearsal <evidence-folder>` for a separate end-to-end check. It runs a genuine self-play search and starts fresh application processes to probe the learned position and its parent with learning on and off. It saves the position, scores, nodes, process IDs, native diagnostics and a PGN in the evidence folder.

Use `--position-capacity-rehearsal <evidence-folder>` to exercise the largest active setting on a disposable database. This load test uses synthetic legal position fixtures, reopens the profile, and checks that the native engine can use the last entries and replace one at full capacity.
