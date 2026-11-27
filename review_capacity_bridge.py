"""Check large memory transfers through the production bridge and private engine."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

import chess
import chess.engine

from engine_bridge import EngineBridge, LiveProtocol
from review_native_capacity import TOTAL, write_snapshot


class WireLog:
    """Observe real files and replies, with one optional truncated-file fault."""

    prefix = "setoption name Classic Memory value "

    def __init__(self, stack):
        self.commands = []
        self.replies = []
        self.truncate_next_patch = False
        send = LiveProtocol.send_line
        receive = LiveProtocol._line_received

        def outgoing(protocol, line):
            if line.startswith(self.prefix):
                operation, size, filename = line[len(self.prefix):].split(" ", 2)
                if operation == "patch":
                    expected_operations, filename = filename.split(" ", 1)
                path = Path(filename)
                with path.open(encoding="utf-8") as source:
                    if operation == "patch":
                        rows = tuple(row.rstrip("\n") for row in source)
                        n = len(rows)
                        assert n == int(expected_operations)
                    else:
                        rows = ()
                        n = sum(1 for _ in source)
                self.commands.append((operation, int(size), n, rows, path))
                if self.truncate_next_patch:
                    assert operation == "patch" and n == 2
                    path.write_text(rows[0] + "\n", encoding="utf-8")
                    self.truncate_next_patch = False
            return send(protocol, line)

        def incoming(protocol, line):
            if (line.startswith("info string classic_memory_loaded ") or
                    (line.startswith("info string error:") and "Classic Memory" in line)):
                self.replies.append(line)
            return receive(protocol, line)

        stack.enter_context(patch.object(LiveProtocol, "send_line", outgoing))
        stack.enter_context(patch.object(LiveProtocol, "_line_received", incoming))


def wait(bridge, event, token=None):
    deadline = time.monotonic() + 45
    while True:
        kind, generation, data = bridge.events.get(timeout=max(0, deadline - time.monotonic()))
        if kind == event and generation == token:
            return data
        assert kind not in ("fatal", "config_error", "error"), (kind, generation, data)


def run():
    with TemporaryDirectory(prefix="Classic bridge capacity ") as folder, ExitStack() as stack:
        wire = WireLog(stack)
        # Isolate all bridge-created transfer files from other running windows.
        stack.enter_context(patch("tempfile.tempdir", folder))
        source = Path(folder) / "test fixture.txt"
        root = chess.Board()
        child = root.copy()
        child.push_uci("e2e4")
        other = root.copy()
        other.push_uci("d2d4")
        write_snapshot(source, root, child)
        with source.open(encoding="ascii") as lines:
            fields = (line.rstrip("\n").split(" ", 3) for line in lines)
            library = tuple((fen, uci, int(depth), int(cp)) for depth, cp, uci, fen in fields)
        assert len(library) == TOTAL
        bridge = EngineBridge(trace=True)
        stack.callback(bridge.close)
        name, _ = wait(bridge, "ready")
        settings = {"Threads": 1, "Hash": 60, "OwnBook": False, "Use Tablebases": False, "Seed": 1}

        def search(token, board, hints):
            bridge.send("play", token, board, chess.engine.Limit(depth=4), {}, token, False, hints)
            result = wait(bridge, "best", token)
            assert result.move in board.legal_moves
            return result.info["classic_memory_usage"]

        def configured(token, hints, good=True):
            previous = len(wire.commands)
            bridge.send("configure", token, settings, False, hints)
            message = wait(bridge, "configured" if good else "config_error", token)
            assert len(wire.commands) == previous + 1
            if good:
                assert wire.replies[-1] == f"info string classic_memory_loaded entries {len(hints)}"
            else:
                assert "could not load" in message and "bad value" in wire.replies[-1]
            operation, count, rows, contents, path = wire.commands[-1]
            assert count == len(hints)
            assert path.parent == Path(folder) and not path.exists()
            assert not list(Path(folder).glob("mcp8-memory-*.txt"))
            return operation, rows, contents

        begin = time.perf_counter()
        assert configured(1, library) == ("load", TOTAL, ())
        setup_seconds = time.perf_counter() - begin
        initial = search(2, root, library)
        assert (initial["entries"] == TOTAL and initial["root_hits"] and initial["interior_hits"]
                and initial["verifications"]), initial

        # Retire White's final record. Keep Black's and add a different position.
        new_hint = (other.fen(), "c7c5", 8, 925)
        revised = library[:-2] + (library[-1], new_hint)
        operation, rows, contents = configured(3, revised)
        assert (operation, rows) == ("patch", 2)
        assert set(contents) == {f"remove {root.fen()}", f"add 8 925 c7c5 {other.fen()}"}
        assert search(4, root, revised)["root_hits"] == 0
        assert search(5, other, revised)["root_hits"] == 1

        refined = revised[:-1] + ((other.fen(), "c7c6", 9, -15),)
        assert configured(6, refined) == ("patch", 1, (f"add 9 -15 c7c6 {other.fen()}",))
        assert search(7, other, refined)["root_hits"] == 1

        # Lose the final line of two updates to existing keys. Neither old
        # legal reply may be replaced by the deliberately unusable new move.
        wire.truncate_next_patch = True
        bad_patch = refined[:-2] + ((child.fen(), "e8e1", 4, 0), (other.fen(), "e8e1", 4, 0))
        operation, rows, _ = configured(12, bad_patch, good=False)
        assert (operation, rows) == ("patch", 2) and not wire.truncate_next_patch
        before = len(wire.commands)
        for token, board in ((13, child), (14, other)):
            retained = search(token, board, refined)
            assert retained["entries"] == TOTAL and retained["root_hits"] == 1
        assert len(wire.commands) == before

        # A valid row precedes the malformed FEN. A following search uses the
        # previous Python snapshot and native table without issuing any repair.
        corrupt = (refined[-1], ("malformed FEN", "e2e4", 8, 0))
        assert configured(8, corrupt, good=False) == ("load", 2, ())
        before = len(wire.commands)
        retained = search(9, other, refined)
        assert len(wire.commands) == before and retained["entries"] == TOTAL and retained["root_hits"] == 1

        assert configured(10, ()) == ("load", 0, ())
        assert not any(search(11, child, ()).values())
        assert len(wire.commands) == len(wire.replies) == 6
        assert len([line for line in bridge.trace if line.startswith(wire.prefix)]) == 6
        print(f"{name}: {TOTAL:,} records through EngineBridge in {setup_seconds:.3f}s, "
              f"root hits {initial['root_hits']}, interior hits {initial['interior_hits']}, "
              f"verifications {initial['verifications']}.")
        print("Transfers: full 131072, patch 2, patch 1, rejected patch 1/2, rejected full 2, full 0. "
              "All six transfer files removed.")


if __name__ == "__main__":
    run()
