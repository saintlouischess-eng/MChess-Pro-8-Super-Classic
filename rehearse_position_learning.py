"""Exercise Classic's live position learning, restart, and native search in disposable profiles."""
import argparse
from collections import deque
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback

import chess

from engine_bridge import EngineBridge, engine_file
from review_runtime_tests import RuntimeChecks


DEFAULT_OUTPUT = Path.cwd() / "position-learning-evidence"
DEPTH = 5


@contextmanager
def classic_session(profile, enabled):
    checks = RuntimeChecks()
    checks.idles = deque()
    checks.folder = profile
    bridge = EngineBridge(trace=True)
    try:
        app = checks.open_app(bridge)
        app.monitor()
        app.prefs.update(level="Fixed depth", depth=DEPTH, sound=False)
        app.prefs["engine"].update(Threads=1, Hash=60, Ponder=False, OwnBook=False, Seed=17)
        if app.prefs["position_learning"] != enabled:
            app.toggle_position_learning()
        app.dismiss_splash()
        checks.wait_engine(app, lambda: app.ready and not app.config_pending and bool(app.applied))
        assert app.applied["Threads"] == 1 and not app.applied["OwnBook"]
        yield app, checks
    finally:
        checks.doCleanups()
        bridge.close()
        assert not bridge.thread.is_alive()
    assert app.experience.db is None and app.library.db is None


def train(profile):
    with classic_session(profile, True) as (app, checks):
        assert not app.experience.history()
        app.reset_board(chess.Board())
        app.self_play()
        while not app.experience.history() and not app.end_result and app.cursor < 120:
            previous_ply = app.cursor
            checks.wait_engine(app, lambda: app.cursor > previous_ply or app.paused, timeout=25)
            if app.paused:
                raise RuntimeError(f"Self-play paused on ply {previous_ply}: {app.notice}")
        app.monitor()
        rows = [dict(row) for row in app.experience.history()]
        assert len(rows) == 1, f"Expected first live score drop, got {len(rows)} entries after {app.cursor} plies"
        record = rows[0]
        assert record["reason"] == "Score drop" and record["game"] == app.game_key
        assert record["depth"] == DEPTH and record["nodes"] > 0
        assert record["previous_raw"] - record["raw_score"] > 58
        if record["raw_score"] >= 252:
            assert record["raw_score"] + record["raw_score"] // 5 < record["previous_raw"]
        board = app.board.copy()
        learned_move = board.pop()
        assert learned_move.uci() == record["move"] and board.fen() == record["fen"]
        current_ply = app.cursor - 1
        assert app.position_trace[current_ply] == [record["score"], record["raw_score"]]
        assert app.position_trace[current_ply - 2] == [record["previous_cp"], record["previous_raw"]]
        parent_move = board.pop()
        return record, board.fen(), parent_move.uci(), app.pgn(), app.cursor


def probe(profile, fen, enabled):
    with classic_session(profile, enabled) as (app, checks):
        rows = app.experience.history()
        assert len(rows) == 1
        record = rows[0]
        expected_hint = (record["fen"], record["move"], record["depth"], record["score"])
        assert app.experience.hints() == [expected_hint]
        assert list(app.position_hints()) == ([expected_hint] if enabled else [])
        board = chess.Board(fen)
        app.reset_board(board)
        app.play_as(not board.turn)
        checks.wait_engine(app, lambda: app.cursor == 1)
        move = app.moves[0]
        assert move in board.legal_moves
        assert app.info.get("nodes", 0) > 0 and app.info["depth"] == DEPTH
        usage = dict(app.position_usage)
        usage.pop("last_saved", None)
        assert usage["entries"] == int(enabled)
        if not enabled:
            assert usage["root_hits"] == usage["interior_hits"] == 0
        return {"fen": fen, "move": move.uci(), "san": board.san(move), "nodes": app.info["nodes"],
                "depth": app.info["depth"], "native_diagnostics": usage}


def launch_worker(role, profile, result, fen=None):
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--position-learning-rehearsal"]
    else:
        cmd = [sys.executable, str(Path(__file__).resolve())]
    cmd.extend(["--worker", role, "--profile", str(profile), "--result", str(result)])
    if fen:
        cmd.extend(["--fen", fen])
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    finished = subprocess.run(cmd, env=env, timeout=300, capture_output=True, text=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    report = json.loads(result.read_text(encoding="utf-8")) if result.is_file() else {}
    if finished.returncode or "error" in report or not report:
        raise RuntimeError(f"{role} worker failed: {report.get('error') or finished.stderr or finished.returncode}")
    return report


def run(output):
    with tempfile.TemporaryDirectory(prefix="mcp8-live-position-") as scratch:
        work = Path(scratch)
        training = work / "training"
        trained = launch_worker("train", training, work / "train.json")
        record, parent_fen, parent_move, pgn, plies = trained["data"]
        parent = chess.Board(parent_fen)
        parent.push_uci(parent_move)
        assert parent.fen() == record["fen"]
        probes = {}
        # Snapshot the closed training profile before any subsequent search can refine a record.
        for label in ("child_off", "parent_off", "parent_on"):
            shutil.copytree(training, work / label)
        for label, position, enabled in (("child_on", record["fen"], True), ("child_off", record["fen"], False),
                                         ("parent_on", parent_fen, True), ("parent_off", parent_fen, False)):
            profile = training if label == "child_on" else work / label
            probes[label] = launch_worker("on" if enabled else "off", profile, work / (label + ".json"), position)
        worker_ids = {trained["app_pid"], *(p["app_pid"] for p in probes.values())}
        assert len(worker_ids) == 5
        assert probes["child_on"]["native_diagnostics"]["root_hits"] > 0
        parent_usage = probes["parent_on"]["native_diagnostics"]
        assert parent_usage["root_hits"] == 0 and parent_usage["interior_hits"] > 0
        evidence = {
            "engine": engine_file().name,
            "engine_sha256": hashlib.sha256(engine_file().read_bytes()).hexdigest(),
            "depth": DEPTH, "threads": 1, "own_book": False, "training_plies": plies,
            "training_process": trained["app_pid"], "learned": record, "parent_move_to_learned_position": parent_move,
            "fresh_process_probes": probes,
        }
        output.mkdir(parents=True, exist_ok=True)
        (output / "self-play.pgn").write_text(pgn, encoding="utf-8")
        (output / "position-learning.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print(f"{plies} self-play plies, {record['move']} learned at depth {record['depth']}, "
              f"{probes['child_on']['native_diagnostics']['root_hits']} root hits, "
              f"{parent_usage['interior_hits']} interior hits. Evidence in {output}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=DEFAULT_OUTPUT)
    parser.add_argument("--worker", choices=("train", "on", "off"), help=argparse.SUPPRESS)
    parser.add_argument("--profile", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--result", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--fen", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker is None:
        run(args.output)
        return
    if args.profile is None or args.result is None or (args.worker != "train" and args.fen is None):
        parser.error("worker requires profile, result, and a probe position when applicable")
    try:
        if args.worker == "train":
            result = {"data": train(args.profile)}
        else:
            result = probe(args.profile, args.fen, args.worker == "on")
        result["app_pid"] = os.getpid()
    except Exception:
        args.result.write_text(json.dumps({"error": traceback.format_exc()}), encoding="utf-8")
        raise
    args.result.write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
