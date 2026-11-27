"""One private UCI session. All subprocess I/O runs outside the Tk event loop."""
import asyncio
from contextlib import suppress
from pathlib import Path
from queue import SimpleQueue
import subprocess
import tempfile
import threading
from collections import deque

import chess.engine
from position_learning import DeferredPositionHints
from runtime_components import COMPONENT_ENGINE, component_dir


def engine_file():
    return component_dir() / COMPONENT_ENGINE


class LiveProtocol(chess.engine.UciProtocol):
    """Associate streamed search info with the go that produced it, including ponder hits."""
    next_request = None
    reporting = None
    event_sink = None
    trace = None

    def send_line(self, line):
        if self.trace is not None:self.trace.append(line)
        if line.startswith("go ") or line == "ponderhit":
            self.reporting = None if line.startswith("go ponder") else self.next_request
            if line!="ponderhit":
                self.exact_by_move={}
                self.completed_by_move={}
                self.memory_usage={}
        super().send_line(line)

    def _line_received(self,line):
        # Private diagnostics have their own lifetime. Mixing them into UCI's
        # last "info string" would obscure native opening-book and tablebase reports.
        prefix="info string classic_memory_loaded entries "
        if line.startswith(prefix):
            try:self.memory_receipt=int(line[len(prefix):])
            except ValueError:self.memory_receipt=None
            return
        if line.startswith("info string error:") and "Classic Memory" in line:
            self.memory_rejected=True
            return
        prefix="info string classic_completed "
        if line.startswith(prefix):
            parts=line[len(prefix):].split()
            fields=dict(zip(parts[::2],parts[1::2]))
            try:
                move=self.board.parse_uci(fields["move"])
                depth,cp,raw,nodes=(int(fields[k]) for k in ("depth","cp","raw","nodes"))
            except (KeyError,ValueError):return
            if hasattr(self,"completed_by_move") and move and abs(raw)<=19700 and abs(cp)<=9850:
                self.completed_by_move[move.uci()]={"depth":depth,"nodes":nodes,"pv":[move],
                    "raw_score":raw,"score":chess.engine.PovScore(chess.engine.Cp(cp),self.board.turn)}
            return
        prefix="info string classic_memory "
        if line.startswith(prefix):
            parts=line[len(prefix):].split()
            try:self.memory_usage={k:int(v) for k,v in zip(parts[::2],parts[1::2])}
            except ValueError:return
            if self.reporting is not None and self.event_sink:
                self.event_sink(("position_usage",self.reporting,self.memory_usage.copy()))
            return
        super()._line_received(line)

    def line_received(self, line):
        if line.startswith("info ") and self.event_sink and hasattr(self,"exact_by_move"):
            payload, marker, count = line[5:].rpartition(" rootmovecount ")
            info = chess.engine._parse_uci_info(payload if marker else line[5:], self.board, chess.engine.INFO_ALL)
            if marker and count.isdecimal() and "currmove" in info:
                total = int(count)
                if 1 <= info.get("currmovenumber", 0) <= total:
                    info["root_total"] = total
            if ("score" in info and info.get("pv") and info.get("depth",0)>=4
                    and info.get("nodes") and not (info.get("upperbound") or info.get("lowerbound"))):
                self.exact_by_move[info["pv"][0].uci()]=info
            if info and self.reporting is not None:
                self.event_sink(("info", self.reporting, info))
        elif self.reporting is not None and line.startswith("bestmove "):
            played=line.split()[1]
            self.finished_sample=(self.reporting,self.exact_by_move.get(played))
            self.finished_position=(self.reporting,self.completed_by_move.get(played),self.memory_usage.copy())
        super().line_received(line)


class EngineBridge:
    def __init__(self, executable=None, trace=False):
        self.executable = Path(executable or engine_file())
        self.events = SimpleQueue()
        self.loop = asyncio.new_event_loop()
        self.requests = asyncio.Queue()
        self.closed = False
        self.session_task = None
        self.trace = deque(maxlen=250) if trace else None
        self.loaded_memory=()
        self.last_memory_read=None
        self.thread = threading.Thread(target=self._thread_main, name="MChess UCI", daemon=True)
        self.thread.start()

    def send(self, kind, *args):
        if not self.closed and self.thread.is_alive():
            with suppress(RuntimeError):
                self.loop.call_soon_threadsafe(self.requests.put_nowait, (kind, args))

    def close(self):
        if self.closed:
            return
        self.closed = True
        def stop():
            if self.session_task and not self.session_task.done():
                self.session_task.cancel()
        with suppress(RuntimeError):self.loop.call_soon_threadsafe(stop)
        self.thread.join(timeout=4)

    def _thread_main(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.session_task=self.loop.create_task(self._session())
            self.loop.run_until_complete(self.session_task)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self.events.put(("fatal", None, str(exc) or type(exc).__name__))
        finally:
            self.loop.close()

    async def _session(self):
        transport, protocol = await LiveProtocol.popen(str(self.executable),
            creationflags=subprocess.CREATE_NO_WINDOW, cwd=str(self.executable.parent))
        task = None
        active_token = None
        wait_request = None
        try:
            protocol.trace=self.trace
            await asyncio.wait_for(protocol.initialize(), 20)
            if "Super" not in protocol.id.get("name","") or protocol.options["Threads"].max != 32:
                raise RuntimeError("The embedded engine did not identify as MChess Pro 8 Super.")
            protocol.event_sink = self.events.put
            if "Classic Memory" not in protocol.options:
                raise RuntimeError("This Classic engine lacks position-learning support.")
            options={k:v for k,v in protocol.options.items() if k!="Classic Memory"}
            self.events.put(("ready", None, (protocol.id["name"], options)))
            while True:
                wait_request = asyncio.create_task(self.requests.get())
                done, _ = await asyncio.wait([wait_request, protocol.returncode],
                                              return_when=asyncio.FIRST_COMPLETED)
                if protocol.returncode in done:
                    raise RuntimeError(f"MChess stopped unexpectedly (exit {protocol.returncode.result()}).")
                kind, args = wait_request.result()
                if kind == "force":
                    if args[0] == active_token and protocol.reporting == active_token:
                        protocol.send_line("stop")
                    elif args[0] == active_token and task and not task.done():
                        # Initialization can precede the first go by a few milliseconds.
                        self.loop.call_later(.05, self.requests.put_nowait, (kind, args))
                    continue
                if kind == "quit":
                    break
                if task and not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        # Restart may cancel this session while idle is stopping a search.
                        if asyncio.current_task().cancelling():
                            raise
                protocol.next_request = active_token = None
                if kind in ("idle", "configure"):
                    protocol.reporting = None
                    await asyncio.wait_for(protocol.ping(), 10)
                    if kind == "configure":
                        generation, settings, ponder, *memory = args
                        await protocol.configure(settings)
                        protocol._setoption("Ponder", ponder)
                        try:await self._sync_memory(protocol,memory[0] if memory else ())
                        except (OSError,ValueError) as exc:
                            self.events.put(("config_error",generation,str(exc)));continue
                        await asyncio.wait_for(protocol.ping(), 45)
                        self.events.put(("configured", generation, {k:v for k,v in protocol.config.items() if k!="Classic Memory"}))
                else:
                    token, board, limit, settings, game, ponder, *memory = args
                    try:await self._sync_memory(protocol,memory[0] if memory else ())
                    except (OSError,ValueError) as exc:
                        self.events.put(("error",token,str(exc)));continue
                    protocol.next_request = active_token = token
                    task = asyncio.create_task(self._search(protocol, kind, token, board,
                                                            limit, settings, game, ponder))
        finally:
            if wait_request and not wait_request.done():
                wait_request.cancel()
                with suppress(asyncio.CancelledError):
                    await wait_request
            if task and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            try:
                await asyncio.wait_for(protocol.quit(), 2)
            except (TimeoutError, chess.engine.EngineTerminatedError, BrokenPipeError):
                pass
            finally:
                transport.close()

    async def _sync_memory(self,protocol,entries):
        if isinstance(entries,DeferredPositionHints):
            request=entries
            if self.last_memory_read is not None and self.last_memory_read[0] is request:
                payload=self.last_memory_read[1]
            else:
                payload=await asyncio.to_thread(request.resolve)
                self.last_memory_read=(request,payload) if not payload.error else None
                self.events.put(("position_snapshot",request,payload))
            entries=payload.entries
        else:
            self.last_memory_read=None
        entries=tuple(entries)
        if entries is self.loaded_memory or entries==self.loaded_memory:return
        old=self.loaded_memory
        rows_to_add=entries
        rows_to_remove=()
        operation="load"
        if old and entries:
            old_set,new_set=set(old),set(entries)
            add=new_set-old_set
            remove=old_set-new_set
            if not (remove or add):
                self.loaded_memory=entries
                return
            if len(remove)+len(add)<=2048 and len(remove)+len(add)<len(entries):
                operation="patch"
                updated_keys={row[0].rsplit(" ",1)[0] for row in add}
                rows_to_remove=[row for row in remove if row[0].rsplit(" ",1)[0] not in updated_keys]
                rows_to_add=add
        # The UCI thread reads the private transfer file after pondering has stopped.
        # Its positive receipt is the commit point for this Python-side snapshot.
        await asyncio.wait_for(protocol.ping(),15)
        path=None
        try:
            with tempfile.NamedTemporaryFile("w",encoding="utf-8",newline="\n",prefix="mcp8-memory-",suffix=".txt",delete=False) as out:
                path=Path(out.name)
                for fen,_,_,_ in rows_to_remove:out.write(f"remove {fen}\n")
                prefix="add " if operation=="patch" else ""
                for fen,uci,depth,cp in rows_to_add:out.write(f"{prefix}{depth} {cp} {uci} {fen}\n")
            protocol.memory_receipt=None;protocol.memory_rejected=False
            expected_rows=f" {len(rows_to_remove)+len(rows_to_add)}" if operation=="patch" else ""
            try:
                protocol.send_line(f"setoption name Classic Memory value {operation} {len(entries)}{expected_rows} {path}")
                await asyncio.wait_for(protocol.ping(),90)
            except BaseException:
                # The command might have committed even if its receipt was lost.
                self.loaded_memory=None
                raise
            if protocol.memory_rejected:
                raise ValueError("Super could not load the position memory. The game is paused.")
            if protocol.memory_receipt!=len(entries):
                self.loaded_memory=None
                raise ValueError("Super did not confirm the memory transfer. Resume to reload the full set.")
            self.loaded_memory=entries
        finally:
            if path is not None:
                # On Windows a still-stopping native worker can briefly have this
                # file open when the app exits. Never mask the transfer result.
                with suppress(OSError):path.unlink(missing_ok=True)

    async def _search(self, protocol, kind, token, board, limit, settings, game, ponder):
        try:
            if kind == "analysis":
                analysis = await protocol.analysis(board, limit, game=game, options=settings)
                try:
                    await analysis.wait()
                finally:
                    analysis.stop()
                self.events.put(("finished", token, None))
            else:
                result = await protocol.play(board, limit, game=game, options=settings,
                                             ponder=ponder, info=chess.engine.INFO_ALL)
                finished=getattr(protocol,"finished_sample",(None,None))
                result.info["classic_search_sample"]=finished[1] if finished[0]==token else None
                position=getattr(protocol,"finished_position",(None,None,{}))
                if position[0]==token:
                    result.info["classic_position_sample"]=position[1]
                    result.info["classic_memory_usage"]=position[2]
                self.events.put(("best", token, result))
        except (chess.engine.EngineError, ValueError, OSError) as exc:
            self.events.put(("error", token, str(exc)))
