"""Retry live search observations after contention on Classic's shared position database."""
from collections import deque
import json
from pathlib import Path
import time
import uuid

import chess
import chess.engine

from position_learning import _raw_matches, sample_cp


class PositionOutbox:
    """A window owns its slot exclusively, including the pending observations saved here."""

    def __init__(self, slot_folder):
        self.folder = Path(slot_folder) / "pending-position-learning"
        self._pending = deque(sorted(self.folder.glob("*.json")))
        self._unsaved = {}
        self._next_try = 0.0

    def _persist(self, path, data):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
            temp.replace(path)
        except OSError:
            # A temporarily unwritable slot can still deliver the observation from memory.
            return False
        return True

    def record(self, store, game_id, board, move, exact_info, previous_cp=None, previous_raw=None):
        saved = store.record(game_id, board, move, exact_info, previous_cp, previous_raw)
        if saved or not store.busy:
            return saved
        # A previous call may have left the store busy before this sample was even examined.
        cp = sample_cp(board, move, exact_info)
        if (cp is None or not isinstance(game_id, str) or not game_id.strip()
                or (previous_cp is not None and (type(previous_cp) is not int or abs(previous_cp) > 9850))
                or not _raw_matches(previous_cp, previous_raw)):
            return False
        data = {
            "game": game_id, "start": board.root().fen(en_passant="fen"),
            "moves": [m.uci() for m in board.move_stack], "fen": board.fen(en_passant="fen"),
            "move": move.uci(), "score": cp, "raw_score": exact_info.get("raw_score"),
            "depth": exact_info["depth"], "nodes": exact_info["nodes"],
            "previous_cp": previous_cp, "previous_raw": previous_raw,
        }
        path = self.folder / f"{time.time_ns():020d}-{uuid.uuid4().hex}.json"
        if not self._persist(path, data):
            self._unsaved[path] = data
        self._pending.append(path)
        return False

    @staticmethod
    def _restore(data):
        board = chess.Board(data["start"])
        if not board.is_valid() or not isinstance(data["moves"], list):
            raise ValueError("Invalid starting position or move history")
        for uci in data["moves"]:
            move = board.parse_uci(uci)
            if not move:
                raise ValueError("A null move cannot occur in a played game")
            board.push(move)
        if board.fen(en_passant="fen") != data["fen"]:
            raise ValueError("Move history disagrees with saved position")
        move = board.parse_uci(data["move"])
        cp = data["score"]
        if type(cp) is not int:
            raise ValueError("Invalid saved score")
        sample = {"pv": [move], "score": chess.engine.PovScore(chess.engine.Cp(cp), board.turn),
                  "raw_score": data["raw_score"], "nodes": data["nodes"], "depth": data["depth"]}
        return data["game"], board, move, sample, data["previous_cp"], data["previous_raw"]

    def tick(self, store):
        """Attempt at most one queued observation per pass. A healthy empty queue costs no I/O."""
        if not self._pending or time.monotonic() < self._next_try:
            return False
        self._next_try = time.monotonic() + 1.0
        path = self._pending[0]
        data = self._unsaved.get(path)
        if data is not None and self._persist(path, data):
            del self._unsaved[path]
        if store.unavailable and not store.busy:
            return False
        try:
            if data is None:
                data = json.loads(path.read_text(encoding="utf-8"))
            args = self._restore(data)
        except FileNotFoundError:
            self._pending.popleft()
            return False
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            # Leave an unreadable observation untouched and continue with the rest of the slot.
            self._pending.popleft()
            return False
        except OSError:
            return False
        saved = store.record(*args)
        if store.unavailable or store.busy:
            return False
        # A crash after the commit and before unlink is harmless: (position, game) is unique.
        try:
            path.unlink(missing_ok=True)
        except OSError:
            return saved
        self._unsaved.pop(path, None)
        self._pending.popleft()
        self._next_try = 0.0
        return saved
