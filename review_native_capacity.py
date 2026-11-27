"""Exercise both sides of a full private Classic memory through its UCI pipe."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import time

import chess

from review_native_position import classic, start, stats


PER_SIDE = 65_536
TOTAL = 2 * PER_SIDE


def write_snapshot(path, root, child):
    """1,024 pawn formations, repeated with both sides and 64 distinct clocks."""
    probes = []
    with path.open("w", encoding="ascii", newline="\n") as stream:
        for mask in range(1024):
            board = chess.Board()
            board.push_uci("h2h3")
            for side, shift in ((chess.WHITE, 0), (chess.BLACK, 5)):
                rank = 1 if side else 6
                step = 8 if side else -8
                for bit, file in enumerate((0, 1, 2, 5, 6)):
                    if mask & (1 << (shift + bit)):
                        origin = chess.square(file, rank)
                        board.set_piece_at(origin + step, board.remove_piece_at(origin))
            formation = board.board_fen()
            for clock in range(64):
                if mask == 1023 and clock == 63:
                    continue
                for side, move in (("w", "e2e4"), ("b", "e7e5")):
                    fen = f"{formation} {side} KQkq - {clock} 50"
                    stream.write(f"8 10 {move} {fen}\n")
                    if (mask, clock) in ((0, 0), (513, 32), (1023, 62)):
                        probes.append(fen)
        # The root and its Black child are the LAST record of each color.
        stream.write(f"8 925 a2a3 {root.fen()}\n8 925 a7a6 {child.fen()}\n")
    return probes


async def transfer(engine, verb, path, count, good=True, operations=None):
    size = str(count)
    if verb == "patch":
        if operations is None:
            operations = len(path.read_text(encoding="ascii").splitlines())
        size += f" {operations}"
    engine.memory(f"{verb} {size} {path}")
    lines = await engine.ready()
    if good:
        assert lines == [f"info string classic_memory_loaded entries {count}", "readyok"], lines
    else:
        assert len(lines) == 2 and "bad value" in lines[0] and lines[-1] == "readyok", lines


async def run():
    root = chess.Board()
    child = root.copy()
    child.push_uci("e2e4")
    other = root.copy()
    other.push_uci("d2d4")
    other_row = f"8 925 c7c5 {other.fen()}"
    with TemporaryDirectory(prefix="Classic native capacity ") as folder:
        full = Path(folder) / "full library.txt"
        delta = Path(folder) / "change set.txt"
        probes = write_snapshot(full, root, child)
        async with start(classic, threads=4) as engine:
            async def probe(fen, depth=1):
                return stats(await engine.search("position fen " + fen, depth=depth))

            begin = time.perf_counter()
            await transfer(engine, "load", full, TOTAL)
            load_seconds = time.perf_counter() - begin
            for fen in probes:
                s = await probe(fen)
                assert s["entries"] == TOTAL and s["root_hits"] == 1, (fen, s)
            s = await probe(root.fen(), depth=4)
            # Verification extensions depend on the line the workers visit.
            # review_native_position separately forces a position that requires one.
            assert s["root_hits"] and s["interior_hits"], s
            assert (await probe(child.fen()))["root_hits"] == 1

            # A full table still permits updating an existing key, and rejects overflow.
            engine.memory(f"add 8 925 a7a6 {child.fen()}")
            assert await engine.ready() == ["readyok"]
            engine.memory("add " + other_row)
            assert "bad value" in (await engine.ready())[0]
            for verb, contents, count in (
                    ("load", "", TOTAL + 1),
                    ("load", other_row, 2), ("load", other_row + "\n" + other_row, 2),
                    ("load", other_row + "\nnot a record", 2),
                    ("patch", f"remove {root.fen()}\nunknown", TOTAL - 1),
                    ("patch", f"remove {other.fen()}", TOTAL - 1),
                    ("patch", f"remove {root.fen()}\nremove {root.fen()}", TOTAL - 2),
                    ("patch", f"remove {root.fen()}", TOTAL)):
                delta.write_text(contents, encoding="ascii")
                await transfer(engine, verb, delta, count, good=False)
            # A lost update cannot be detected by final table size alone. Both
            # a fully lost file and a valid first row of two must be rejected.
            for actual in ("", f"add 8 925 e1e8 {root.fen()}\n"):
                delta.write_text(actual, encoding="ascii")
                await transfer(engine, "patch", delta, TOTAL, operations=2, good=False)
            engine.memory(f"patch {TOTAL} {delta}")
            assert "bad value" in (await engine.ready())[0]  # Absent operation count.
            await transfer(engine, "load", Path(folder) / "absent", TOTAL, good=False)
            s = await probe(root.fen())
            assert s["entries"] == TOTAL and s["root_hits"] == 1, s
            assert (await probe(other.fen()))["root_hits"] == 0

            # Queue a full-table exchange during a live SMP search. Worker shutdown
            # and bestmove must both precede the patch acknowledgement.
            delta.write_text(f"add {other_row}\nremove {root.fen()}\n", encoding="ascii")
            engine.send("position startpos")
            engine.send("go infinite")
            await engine.until("info string classic_completed depth 4 ")
            begin = time.perf_counter()
            engine.memory(f"patch {TOTAL} 2 {delta}")
            finish = await engine.ready()
            patch_seconds = time.perf_counter() - begin
            assert any(line.startswith("bestmove ") for line in finish[:-2]), finish
            assert finish[-2:] == [f"info string classic_memory_loaded entries {TOTAL}", "readyok"], finish
            assert (await probe(root.fen()))["root_hits"] == 0
            assert (await probe(other.fen()))["root_hits"] == 1
            assert (await probe(child.fen()))["root_hits"] == 1

            # Replacing by a shallower record is allowed for an authoritative patch.
            # A deliberately illegal reply makes the replacement observable in search.
            delta.write_text(f"add 4 0 e8e1 {other.fen()}\n", encoding="ascii")
            await transfer(engine, "patch", delta, TOTAL)
            s = await probe(other.fen())
            assert s["entries"] == TOTAL and s["root_hits"] == 0, s

            # Board hash, side and halfmove clock coincide exactly. Both en
            # passant contexts must coexist in the collision chain at capacity.
            ep = "r3k2r/pp3ppp/8/3pP3/8/8/PPP2PPP/R3K2R w KQkq d6 0 14"
            no_ep = ep.replace(" d6 ", " - ")
            delta.write_text(f"remove {probes[0]}\nremove {probes[1]}\n"
                             f"add 8 10 e5d6 {ep}\nadd 8 10 a2a3 {no_ep}\n", encoding="ascii")
            await transfer(engine, "patch", delta, TOTAL)
            assert (await probe(ep))["root_hits"] == (await probe(no_ep))["root_hits"] == 1
            delta.write_text(f"remove {ep}\n", encoding="ascii")
            await transfer(engine, "patch", delta, TOTAL - 1)
            assert (await probe(ep))["root_hits"] == 0 and (await probe(no_ep))["root_hits"] == 1
            engine.memory("clear")
            assert not any((await probe(root.fen())).values())

            # Repeated turnover in a small table exercises its tombstone reclamation.
            for i in range(12):
                old = root if i % 2 else child
                new = child if i % 2 else root
                move = "a7a6" if new.turn == chess.BLACK else "a2a3"
                remove = "" if i == 0 else f"remove {old.fen()}\n"
                delta.write_text(remove + f"add 8 925 {move} {new.fen()}\n", encoding="ascii")
                await transfer(engine, "patch", delta, 1)
                assert (await probe(new.fen()))["root_hits"] == 1
                assert (await probe(old.fen()))["root_hits"] == 0
            delta.write_text(f"remove {child.fen()}\n", encoding="ascii")
            await transfer(engine, "patch", delta, 0)
            assert not any((await probe(child.fen())).values())
            print(f"Verified {TOTAL:,} entries ({PER_SIDE:,} per side), loaded {full.stat().st_size:,} bytes "
                  f"in {load_seconds:.3f}s; four-worker stop and full-table exchange in {patch_seconds:.3f}s.")


if __name__ == "__main__":
    asyncio.run(run())
