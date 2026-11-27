"""Run a full-capacity Classic profile, with synthetic fixtures and live native searches."""
import argparse
from collections import deque
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
from unittest.mock import patch

import chess
import chess.engine

from classic import Classic
from engine_bridge import EngineBridge, LiveProtocol, engine_file
from position_learning import DeferredPositionHints, PositionLearning
from review_native_capacity import PER_SIDE, TOTAL, write_snapshot
from review_runtime_tests import RuntimeChecks


SAVED = PER_SIDE + 32
ROOT_FEN = "r3k2r/ppp2ppp/2n5/3pp3/3PP3/2N5/PPP2PPP/R3K2R w KQkq - 11 14"


def seed(profile, root, child):
    path = profile.parent / "synthetic-positions.txt"
    write_snapshot(path, root, child)

    def rows():
        with path.open(encoding="ascii") as stream:
            for i, line in enumerate(stream, 1):
                depth, cp, uci, fen = line.strip().split(" ", 3)
                yield i, fen, uci, int(depth), int(cp)

    with closing(PositionLearning(profile)) as store:
        assert store.set_limits(PER_SIDE, SAVED), store.limits_error
        with store.db as db:
            db.executemany("INSERT INTO positions(id,pos,side,samples) VALUES(?,?,?,1)",
                           ((i, fen.rsplit(" ", 1)[0], int(fen.split()[1] == "w")) for i, fen, *_ in rows()))
            db.executemany("""INSERT INTO samples(id,entry,game,fen,move,depth,nodes,score,previous_cp,
                               raw_score,previous_raw,reason) VALUES(?,?,'capacity fixture',?,?,?,1000,?,?,?,?,'Score drop')""",
                           ((i, i, fen, uci, depth, cp, cp + 300, 2 * cp, 2 * (cp + 300))
                            for i, fen, uci, depth, cp in rows()))
            db.execute("UPDATE positions SET latest=id")
        assert store.stats()["total"] == TOTAL


@contextmanager
def session(profile, first, report):
    checks = RuntimeChecks()
    checks.idles = deque()
    receive = LiveProtocol._line_received

    def receive_and_log(protocol, line):
        if line.startswith("info string classic_memory_loaded entries "):
            report["native_pid"] = protocol.transport.get_pid()
            report.setdefault("receipts", []).append(line)
        return receive(protocol, line)

    start = time.perf_counter()
    with patch.object(LiveProtocol, "_line_received", receive_and_log):
        window = tk.Tk()
        window.withdraw()
        bridge = EngineBridge(trace=True)
        app = None
        try:
            app = Classic(window, profile, bridge)
            if first:
                app.prefs.update(level="Fixed depth", depth=4, sound=False)
                app.prefs["engine"].update(Threads=1, Hash=60, Ponder=False, OwnBook=False, Seed=17)
            assert app.prefs["level"] == "Fixed depth" and app.prefs["depth"] == 4
            assert app.prefs["position_learning"] and app.prefs["engine"]["Seed"] == 17
            app.monitor()
            assert isinstance(app.position_hints(), DeferredPositionHints)
            app.dismiss_splash()
            checks.wait_engine(app, lambda: app.ready and bool(app.applied) and not app.config_pending, timeout=180)
            assert app.position_hints() is bridge.loaded_memory and len(bridge.loaded_memory) == TOTAL
            assert app.applied["Threads"] == 1 and not app.applied["OwnBook"]
            report["open_validate_sync_seconds"] = round(time.perf_counter() - start, 3)
            report["preferences"] = {"active_per_color": app.experience.capacity,
                                     "saved_per_color": app.experience.stats()["saved_capacity"],
                                     "position_learning": app.prefs["position_learning"],
                                     "depth": app.prefs["depth"], "seed": app.applied["Seed"]}
            yield app, checks
            prefix = "setoption name Classic Memory value "
            report["transfers"] = [line[len(prefix):].split(" ", 3)[:3] if line.startswith(prefix + "patch ")
                                   else line[len(prefix):].split(" ", 2)[:2]
                                   for line in bridge.trace if line.startswith(prefix)]
        finally:
            if app is not None:
                app.close()
            else:
                bridge.close()
                window.destroy()
            assert not bridge.thread.is_alive()


def probe(app, checks, board):
    app.monitor()
    app.reset_board(board)
    app.play_as(not board.turn)
    checks.wait_engine(app, lambda: app.cursor == 1)
    assert app.moves[0] in board.legal_moves and app.info["depth"] == 4
    evidence = {"fen": board.fen(), "move": app.moves[0].uci(), "nodes": app.info["nodes"],
                "usage": dict(app.position_usage)}
    assert evidence["usage"]["entries"] == TOTAL and evidence["usage"]["root_hits"] == 1
    return evidence


def inspect_dialog(app, total):
    summary = []

    def inspect(parent, dialog, tree):
        try:
            body = tree.master.master
            label, = body.grid_slaves(row=0, column=0)
            summary.append(str(dialog.getvar(label.cget("textvariable"))))
            assert len(tree.get_children()) == 128
        finally:
            dialog.destroy()

    with patch("position_window.show", inspect):
        app.show_learned_positions()
    text, = summary
    for color in ("White", "Black"):
        assert f"{color} {PER_SIDE:,} / {PER_SIDE:,} active" in text, text
    assert f"{total:,} saved positions" in text, text
    return text


def run(output: Path):
    root = chess.Board(ROOT_FEN)
    child = root.copy()
    child.push_uci("a2a3")
    added = chess.Board()
    added.push_uci("d2d4")
    report = {"fixture": "Synthetic legal board and score fixtures inserted into a disposable Classic database. "
                         "The recorded replacement also uses synthetic search evidence. Probes run native searches.",
              "engine_sha256": hashlib.sha256(engine_file().read_bytes()).hexdigest(), "first": {}, "reopened": {}}
    with tempfile.TemporaryDirectory(prefix="Classic capacity rehearsal ") as scratch:
        profile = Path(scratch) / "profile"
        start = time.perf_counter()
        seed(profile, root, child)
        report["seed_seconds"] = round(time.perf_counter() - start, 3)
        first = report["first"]
        with session(profile, True, first) as (app, checks):
            first["before"] = app.experience.stats()
            first["dialog"] = inspect_dialog(app, TOTAL)
            first["last_white"] = probe(app, checks, root)
            # The other 131,070 fixtures have the full starting material. This
            # sparse root can reach only the final Black fixture as a learned child.
            assert first["last_white"]["usage"]["interior_hits"] > 0
            first["last_black"] = probe(app, checks, child)
            move = added.parse_uci("c7c5")
            sample = {"depth": 8, "nodes": 1000, "pv": [move], "raw_score": 10,
                      "score": chess.engine.PovScore(chess.engine.Cp(5), added.turn)}
            start = time.perf_counter()
            assert app.experience.record("synthetic qualifying replacement", added, move, sample, 105, 210)
            first["added_black"] = probe(app, checks, added)
            first["record_patch_and_probe_seconds"] = round(time.perf_counter() - start, 3)
            first["after"] = app.experience.stats()
            stats = first["after"]
            assert stats["active"] == TOTAL and stats["total"] == TOTAL + 1 and stats["retired"] == 1
            assert stats["white_saved"] == PER_SIDE and stats["black_saved"] == PER_SIDE + 1
            retired = app.experience.db.execute("SELECT id,side,inactive_reason FROM positions WHERE active=0").fetchone()
            assert tuple(retired) == (2, int(chess.BLACK), "Capacity") and len(app.experience.evidence(2)) == 1
            first["retired"] = dict(retired)
        with session(profile, False, report["reopened"]) as (app, checks):
            reopened = report["reopened"]
            reopened["dialog"] = inspect_dialog(app, TOTAL + 1)
            reopened["inventory"] = app.experience.stats()
            reopened["added_black"] = probe(app, checks, added)
            assert reopened["preferences"] == first["preferences"]
            assert reopened["inventory"]["retired"] == 1 and reopened["inventory"]["pruned"] == 0
        load = ["load", str(TOTAL)]
        receipt = f"info string classic_memory_loaded entries {TOTAL}"
        assert first["transfers"] == [load, ["patch", str(TOTAL), "2"]] and first["receipts"] == [receipt, receipt]
        assert reopened["transfers"] == [load] and reopened["receipts"] == [receipt]
        assert first["native_pid"] != reopened["native_pid"]
    output.mkdir(parents=True, exist_ok=True)
    (output / "position-capacity.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    run(parser.parse_args().output)
