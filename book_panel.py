"""Access a local book through the standalone FEN/UCI book protocol."""
from functools import lru_cache
from pathlib import Path
from queue import Empty, Queue
import subprocess
from threading import RLock, Thread

import chess

from screen import ASSETS


def _read_responses(output, responses):
    try:
        for line in output:
            responses.put(line.rstrip("\r\n"))
    finally:
        responses.put(None)


class BookPanel:
    def __init__(self, component_dir=None):
        provider = Path(component_dir or ASSETS).resolve() / "book_display.dll"
        self._lock = RLock()
        self._responses = Queue()
        self._process = subprocess.Popen(
            [str(ASSETS / "classic-book-host.exe"), str(provider)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="ascii", creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self._reader = Thread(target=_read_responses, args=(self._process.stdout, self._responses),
                              name="Classic book reader", daemon=True)
        self._reader.start()
        self.moves = lru_cache(maxsize=1024)(self._moves)
        try:
            reply = self._receive()
            if reply != "READY 1":
                raise RuntimeError(f"Cannot start Classic's book reader for {provider}. {reply}")
        except BaseException:
            self.close()
            raise

    def _receive(self):
        try:
            line = self._responses.get(timeout=5)
        except Empty:
            raise TimeoutError("Classic's local book reader did not respond within five seconds.") from None
        if line is None:
            raise RuntimeError("Classic's local book reader exited before sending a response.")
        return line

    def _request(self, *fields):
        with self._lock:
            if self._process is None:
                raise RuntimeError("Classic's local book reader is closed.")
            try:
                self._process.stdin.write("\t".join(fields) + "\n")
                self._process.stdin.flush()
                reply = self._receive()
            except (OSError, RuntimeError):
                self.close()
                raise
            if reply.startswith("ERROR "):
                raise ValueError(reply[6:])
            return reply.split()

    def _moves(self, epd):
        board = chess.Board(epd + " 0 1")
        kind, *entries = self._request("LIST", board.fen(en_passant="xfen"))
        if kind != "MOVES":
            raise RuntimeError("Unexpected response to the book move lookup.")
        result = []
        for entry in entries:
            uci, grade = entry.split(":")
            move = chess.Move.from_uci(uci)
            if move in board.legal_moves:
                result.append((move, int(grade)))
        return result

    def choose(self, board, moves, mode, seed):
        entries = " ".join(f"{move.uci()}:{grade}" for move, grade in moves)
        kind, uci, next_seed = self._request(
            "PICK", board.fen(en_passant="xfen"), mode, str(seed & 0xffffffff), entries,
        )
        if kind != "PICKED":
            raise RuntimeError("Unexpected response to the graded book move selection.")
        return (None if uci == "-" else chess.Move.from_uci(uci)), int(next_seed)

    def close(self):
        with self._lock:
            process, self._process = self._process, None
            if process is None:
                return
            self.moves.cache_clear()
            try:
                process.stdin.close()
            except OSError:
                pass
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            self._reader.join()
            process.stdout.close()
