"""Pipe-level regression checks for Classic's private native position learning."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import re
import subprocess
import time

import chess
from engine_bridge import engine_file


classic = engine_file()


class Engine:
    def __init__(self, process):
        self.process = process

    def send(self, line):
        self.process.stdin.write((line + "\n").encode())

    async def until(self, prefix):
        lines = []
        async with asyncio.timeout(45):
            while True:
                line = (await self.process.stdout.readline()).decode().strip()
                assert line, f"engine exited after {lines[-3:]}"
                lines.append(line)
                if line.startswith(prefix):
                    return lines

    async def ready(self):
        self.send("isready")
        return await self.until("readyok")

    def memory(self, cmd):
        self.send("setoption name Classic Memory value " + cmd)

    def learn(self, board, move, cp=925, depth=8):
        self.memory(f"add {depth} {cp} {move} {board.fen()}")

    async def search(self, command, depth=4, go=None):
        self.send("ucinewgame")
        self.send(command)
        await self.ready()
        self.send(go or f"go depth {depth}")
        lines = await self.until("bestmove")
        errors = [line for line in lines if "info string error:" in line]
        assert not errors, errors
        return lines


@asynccontextmanager
async def start(exe, threads=1):
    proc = await asyncio.create_subprocess_exec(str(exe), stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW)
    e = Engine(proc)
    try:
        e.send("uci")
        handshake = await e.until("uciok")
        assert any("option name Classic Memory" in line for line in handshake) == (exe == classic)
        for name, value in (("Hash", 60), ("Threads", threads), ("OwnBook", "false"),
                            ("Use Tablebases","false"), ("Seed",1)):
            e.send(f"setoption name {name} value {value}")
        await e.ready()
        yield e
    finally:
        if proc.returncode is None:
            e.send("quit")
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except TimeoutError:
                proc.kill()
                await proc.wait()


def stats(lines):
    data = next(line for line in lines if line.startswith("info string classic_memory "))
    return {k: int(v) for k, v in re.findall(r"(\w+) (\d+)", data)}


def result(lines):
    info = next(x for x in reversed(lines) if x.startswith("info depth ") and " score " in x)
    return (lines[-1], re.search(r"score (cp|mate) (-?\d+)", info).groups(),
            int(re.search(r"nodes (\d+)", info).group(1)), info.split(" pv ")[-1])


async def run(standalone):
    root = chess.Board()
    child = root.copy()
    child.push_uci("e2e4")
    position = "position startpos"
    async with start(standalone) as base:
        baseline = result(await base.search(position))
    async with start(classic) as e:
        off = await e.search(position)
        assert result(off) == baseline, (result(off), baseline)
        assert not any(stats(off).values())
        completion = [x for x in off if x.startswith("info string classic_completed")]
        assert completion and "depth 4" in completion[-1] and f"move {baseline[0].split()[1]}" in completion[-1]
        e.learn(root, "a2a3")
        e.learn(child, "a7a6", cp=925)
        trace = await e.search(position)
        learned = stats(trace)
        print("single worker", learned, result(trace), flush=True)
        assert learned["root_hits"] and learned["root_reorders"]
        assert learned["interior_hits"] and learned["interior_reorders"] and learned["verifications"]
        assert chess.Move.from_uci(trace[-1].split()[1]) in root.legal_moves
        # Input score is deliberately unrealistic. The position still gets a live score.
        assert abs(int(result(trace)[1][1])) < 400
        e.memory("clear")
        wrong_clock = child.copy()
        wrong_clock.halfmove_clock = 5
        e.learn(wrong_clock, "a7a6")
        bad_move = root.copy()
        e.learn(bad_move, "e1e8")
        refused = stats(await e.search(position))
        assert refused["entries"] == 2 and sum(refused.values()) == 2, refused
        e.memory("clear")
        returned = root.copy()
        returned.halfmove_clock = 4
        e.learn(returned, "a2a3")
        fresh = stats(await e.search("position fen " + returned.fen()))
        assert fresh["root_hits"] == 1
        repeated = stats(await e.search("position startpos moves g1f3 g8f6 f3g1 f6g8"))
        assert repeated["root_hits"] == 0
        high_clock = root.copy()
        high_clock.halfmove_clock = 82
        e.learn(high_clock, "a2a3")
        assert stats(await e.search("position fen " + high_clock.fen()))["root_hits"] == 0
        e.memory("clear")
        assert result(await e.search(position)) == baseline
        e.memory("add 2 925 a2a3 " + root.fen())
        assert any("bad value" in x for x in await e.ready())
        # The store also matches after a reversible move from a custom FEN.
        parent = chess.Board("r3k2r/ppp2ppp/2n5/3pp3/3PP3/2N5/PPP2PPP/R3K2R w KQkq - 11 14")
        after = parent.copy()
        after.push_uci("c3b1")
        e.learn(after, "c6b8")
        moved = await e.search("position fen " + parent.fen() + " moves c3b1")
        assert stats(moved)["root_hits"] == 1, stats(moved)
        for full, changed, move in [
            ("r3k2r/ppp2ppp/2n5/3pp3/3PP3/2N5/PPP2PPP/R3K2R w KQkq - 11 14",
             "r3k2r/ppp2ppp/2n5/3pp3/3PP3/2N5/PPP2PPP/R3K2R w KQk - 11 14", "c3b1"),
            ("r3k2r/pp3ppp/8/3pP3/8/8/PPP2PPP/R3K2R w KQkq d6 0 14",
             "r3k2r/pp3ppp/8/3pP3/8/8/PPP2PPP/R3K2R w KQkq - 0 14", "e5d6"),
        ]:
            e.memory("clear")
            e.learn(chess.Board(full), move)
            assert stats(await e.search("position fen " + full))["root_hits"] == 1
            assert stats(await e.search("position fen " + changed))["root_hits"] == 0
        # Super records a pseudo-legal target after a double push. The durable
        # key uses legally available en passant; an exposed king cancels that right.
        pinned_parent = chess.Board("k3r3/2pp1p2/8/4P3/8/8/2PP1P2/4K2R b K - 0 1")
        opened_rank = chess.Board("k7/2pp1p2/8/r3P2K/8/8/2PP1P2/6R1 b - - 0 1")
        for prior, push, reply in [(pinned_parent, "d7d5", "h1g1"),
                                   (pinned_parent.mirror(), "d2d4", "h8g8"),
                                   (opened_rank, "d7d5", "g1g2")]:
            pinned = prior.copy()
            pinned.push_uci(push)
            assert pinned.has_pseudo_legal_en_passant() and not pinned.has_legal_en_passant()
            e.memory("clear")
            e.learn(pinned, reply)
            replay = "position fen " + prior.fen() + " moves " + push
            assert stats(await e.search(replay))["root_hits"] == 1
            # A caller supplying the raw target also imports as the same record.
            e.memory(f"add 8 925 {reply} {pinned.fen(en_passant='fen')}")
            normalized = stats(await e.search("position fen " + pinned.fen()))
            assert normalized["entries"] == normalized["root_hits"] == 1, normalized
        # If either of TWO potential capturers is legal, the target still matters.
        either = chess.Board("k3r3/2pp1p2/8/2P1P3/8/8/2PP1P2/4K2R b K - 0 1")
        before = either.fen()
        either.push_uci("d7d5")
        assert {m.uci() for m in either.generate_legal_ep()} == {"c5d6"}
        e.memory("clear")
        e.learn(either, "h1g1")
        assert stats(await e.search("position fen " + before + " moves d7d5"))["root_hits"] == 1
        either.ep_square = None
        assert stats(await e.search("position fen " + either.fen()))["root_hits"] == 0
        e.memory("clear")
        e.learn(root, "a2a3")
        by_nodes = await e.search(position, go="go nodes 64")
        assert not any("classic_completed" in x for x in by_nodes)
    async with start(classic, threads=4) as e:
        e.learn(child, "a7a6")
        team = await e.search(position)
        counts = stats(team)
        print("four workers", counts, result(team), flush=True)
        assert counts["interior_hits"] and counts["verifications"]
        assert counts["root_hits"] == 0
    # Reload an actual completed score for Black after 3.Nc3. Start fresh for each
    # search. The parent has no record. The two sides deliberately use opposite POVs.
    parent_command = "position startpos moves e2e4 e7e6 d2d4 d7d5"
    french_child = chess.Board()
    for move in "e2e4 e7e6 d2d4 d7d5 b1c3".split():
        french_child.push_uci(move)
    async with start(classic) as e:
        unlearned = result(await e.search(parent_command))
        lines = await e.search("position fen " + french_child.fen(), depth=6)
        record = next(line for line in reversed(lines) if line.startswith("info string classic_completed "))
        fields = dict(zip(record.split()[3::2], record.split()[4::2]))
        assert fields["move"] == "d5e4" and fields["cp"] == "-16" and fields["raw"] == "-32", record
        e.learn(french_child, fields["move"], cp=int(fields["cp"]), depth=int(fields["depth"]))
        applied = await e.search(parent_command)
        learned_result = result(applied)
        assert stats(applied)["root_hits"] == 0 and stats(applied)["verifications"] >= 1
        assert unlearned[0].split()[1] == "b1c3" and learned_result[0].split()[1] == "e4e5"
    async with start(standalone) as e:
        deep = result(await e.search(parent_command, depth=6))
        assert learned_result[:2] == deep[:2]
        print("French Defense", record, "ordinary", unlearned, "learned", learned_result,
              stats(applied), "standalone depth 6", deep, flush=True)
    async with start(classic, threads=32) as e:
        e.learn(root, "a2a3")
        e.learn(child, "a7a6")
        for i in range(2):
            lines = await e.search(position)
            counts = stats(lines)
            assert counts["entries"] == 2 and counts["root_hits"] == 1 and counts["interior_hits"] > 0
            assert counts["verifications"] > 0 and chess.Move.from_uci(lines[-1].split()[1]) in root.legal_moves
            print("32 workers", i + 1, counts, flush=True)
        e.send("ucinewgame")
        e.send(position)
        await e.ready()
        e.send("go infinite")
        prefix = await e.until("info string classic_completed depth 4 ")
        t0 = time.monotonic()
        e.send("stop")
        suffix = await asyncio.wait_for(e.until("bestmove"), 5)
        assert stats(prefix + suffix)["verifications"] > 0
        assert chess.Move.from_uci(suffix[-1].split()[1]) in root.legal_moves
        print("32 workers stop latency ms", round((time.monotonic() - t0) * 1000), flush=True)
        timed = await e.search(position, go="go movetime 60")
        assert chess.Move.from_uci(timed[-1].split()[1]) in root.legal_moves
        e.memory("clear")
        clean = stats(await e.search(position))
        assert not any(clean.values()), clean
    print("Native Classic memory checks passed", flush=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="path to the separate Super 1.0 generic Win64 engine")
    asyncio.run(run(parser.parse_args().baseline))
