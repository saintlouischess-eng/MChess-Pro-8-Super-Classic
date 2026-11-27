"""End-to-end verification of the packaged GUI, using an isolated profile."""
import hashlib
import gc
import io
import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
import traceback
import unittest
import wave
import winsound
from tkinter import ttk

import chess
import chess.pgn

from classic import Classic, TITLE
from engine_bridge import EngineBridge, engine_file
from screen import ASSETS


def run(folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    report={"checks":[]}
    app=None
    try:
        with tempfile.TemporaryDirectory(prefix="mcp8-gui-qa-") as temp:
            root=tk.Tk()
            root.geometry("+50000+50000")
            app=Classic(root,temp,EngineBridge(trace=True))
            root.geometry("960x720+50000+50000")
            errors=[]
            root.report_callback_exception=lambda t,v,tb:errors.append("".join(traceback.format_exception(t,v,tb)))
            app.prefs["sound"]=False
            def check(name,ok):
                if not ok:raise AssertionError(name)
                report["checks"].append(name)
                (folder/"Verification.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
            def until(predicate,timeout=12):
                deadline=time.monotonic()+timeout
                while not predicate():
                    root.update()
                    if errors:raise AssertionError(errors[0])
                    if app.failure:raise RuntimeError(app.failure)
                    if time.monotonic()>deadline:raise TimeoutError(f"Game stalled: job={app.job}, notice={app.notice}, cursor={app.cursor}, mode={app.mode}, info={app.info}")
                    time.sleep(.012)
                root.update()
            until(lambda:app.ready and bool(app.applied),25)
            report["engine_sha256"]=hashlib.sha256(engine_file().read_bytes()).hexdigest()
            check("local Super engine handshake and eight live UCI options",len(app.schema)==8)
            check("default book and embedded tablebases enabled",app.applied["OwnBook"] and app.applied["Use Tablebases"])
            root.update_idletasks();app.paint()
            check("DOS title screen waits for input",app.showing_splash and app.clock_mark is None and not app.moves)
            app.screen.render(app).save(folder/"Startup screen.png")
            app.mouse_down(type("Click",(),{"x":0,"y":0})())
            check("click dismisses title without moving a piece",not app.showing_splash and app.cursor==0)
            books=app.book_moves()
            check("original book first choices and grades",len(books)==20 and [(m.uci(),g) for m,g in books[:2]]==[("d2d4",6),("e2e4",6)])
            app.screen.render(app).resize((960,720),0).save(folder/"Starting board.png")
            def widgets(parent):
                for w in parent.winfo_children():
                    yield w
                    yield from widgets(w)
            seen=[]
            def configure_dialog():
                dlg=next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
                spins=[w for w in widgets(dlg) if isinstance(w,ttk.Spinbox)]
                for w in spins:
                    seen.append(int(w.cget("to")))
                    if int(w.cget("to"))==32:w.set(2)
                next(w for w in widgets(dlg) if isinstance(w,ttk.Button) and w.cget("text")=="OK").invoke()
            root.after(80,configure_dialog);app.engine_dialog()
            until(lambda:app.applied.get("Threads")==2)
            check("engine dialog exposes 32 threads and 4096 MiB",32 in seen and 4096 in seen)
            def click(x,y):
                px=app.ox+round(x*app.scale);py=app.oy+round(y*app.scale)
                app.canvas.event_generate("<ButtonPress-1>",x=px,y=py)
                app.canvas.event_generate("<ButtonRelease-1>",x=px,y=py)
                root.update()
            def square(s):
                sq=chess.parse_square(s);f=chess.square_file(sq);r=chess.square_rank(sq)
                click(22+47*(7-f if app.flipped else f)+22,25+47*(r if app.flipped else 7-r)+22)
            app.prefs["level"]="Fixed depth";app.prefs["depth"]=4
            square("e2");square("e4")
            until(lambda:app.cursor==2)
            check("mouse move and legal engine reply",app.moves[0].uci()=="e2e4" and app.board.is_valid())
            app.prefs["engine"].update({"Threads":4,"Hash":128,"Ponder":True,"Book":"Variety","Seed":23,
                                        "OwnBook":False,"Move Overhead":35,"Use Tablebases":False})
            app.apply_engine()
            until(lambda:all(app.applied.get(k)==v for k,v in app.prefs["engine"].items()))
            check("all eight requested settings acknowledged after readyok",True)
            app.enter(next(iter(app.board.legal_moves)))
            until(lambda:app.cursor==4 and any(s.startswith("go ponder") for s in app.bridge.trace))
            position=next(s for s in reversed(app.bridge.trace) if s.startswith("position "))
            predicted=chess.Move.from_uci(position.split()[-1])
            check("ponder starts on the engine's predicted reply",predicted in app.board.legal_moves)
            app.enter(predicted)
            until(lambda:app.cursor==6)
            check("actual ponderhit delivered", "ponderhit" in app.bridge.trace)
            app.analyze();until(lambda:app.info.get("depth",0)>=4)
            check("analysis streams depth, nodes and a legal PV",app.info.get("nodes",0)>0 and app.info["pv"][0] in app.board.legal_moves)
            app.screen.render(app).resize((960,720),0).save(folder/"Live analysis.png")
            app.monitor()
            check("analysis stops without playing its best move",app.cursor==6)
            app.prefs["engine"]["Use Tablebases"]=True;app.apply_engine()
            until(lambda:app.applied.get("Use Tablebases") is True)
            app.self_play();until(lambda:app.cursor>=12);app.pause()
            end=app.cursor;until(lambda:app.job is None)
            for _ in range(10):root.update();time.sleep(.025)
            check("self play, pause and stale-search protection",app.cursor==end and app.paused and app.board.is_valid())
            app.navigate(-1);app.navigate(1)
            check("take back and forward",app.cursor==end and app.board.move_stack==app.moves)
            exported=app.pgn();game=chess.pgn.read_game(io.StringIO(exported))
            check("PGN replay with identical final position",not game.errors and game.end().board().fen()==app.board.fen())
            app.load_doc(game);app.autosave()
            check("saved session and reopening a PGN",(Path(temp)/"session.json").is_file() and app.cursor==end)
            app.mode="Monitor";app.paused=False
            for fen,uci in [("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1","e1g1"),
                            ("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 2","e5d6"),
                            ("7k/P7/8/8/8/8/8/7K w - - 0 1","a7a8n")]:
                app.reset_board(chess.Board(fen));check("special move "+uci,app.push(chess.Move.from_uci(uci)))
            app.reset_board(chess.Board("7k/8/5KQ1/8/8/8/8/8 w - - 0 1"))
            app.prefs["level"]="Seconds per move";app.prefs["seconds"]=1
            app.self_play();until(lambda:bool(app.end_result))
            check("actual engine self-play finishes a legal checkmate",app.board.is_checkmate() and app.end_result[0]=="1-0")
            app.mode="Monitor";app.reset_board(chess.Board())
            app.toggle("flipped");square("a2");square("a4")
            check("reversed-board mouse coordinates",app.moves==[chess.Move.from_uci("a2a4")])
            app.toggle("flipped")
            click(92,8)
            check("File menu opens from DOS menu strip",app.menu==1)
            app.menu=None
            app.prefs.update(level="Game clock",minutes=2,increment=2)
            app.reset_board(chess.Board());app.mode="Play";app.human=chess.WHITE;app.schedule()
            check("fresh timed board waits for the first legal move",app.clock_mark is None and app.time_left()==[120.,120.])
            app.enter(chess.Move.from_uci("d2d4"))
            check("opening move receives its increment and starts Black's clock",
                  app.clock_mark is not None and app.clocks[1]==122. and app.elapsed[1]==0.)
            app.clock_mark-=1.1
            app.pause()
            check("game clock charges active side after the opening move",118.5<app.clocks[0]<119.1 and app.clocks[1]==122.)
            for file in (ASSETS/"sounds").glob("*.wav"):
                with wave.open(str(file)) as audio:
                    if audio.getnframes()<300:raise AssertionError(file.name)
            check("two reference move tones and seven additional cues",len(list((ASSETS/"sounds").glob("*.wav")))==9)
            with wave.open(str(ASSETS/"sounds/human.wav")) as audio:
                check("classic beep duration matches reference",.14<=audio.getnframes()/audio.getframerate()<=.16)
            winsound.PlaySound(str(ASSETS/"sounds/human.wav"),winsound.SND_FILENAME|winsound.SND_NODEFAULT)
            check("Windows WAV playback accepts reference move tone",True)
            app.close();app=None;root=None;gc.collect()
            root=tk.Tk();root.geometry("+50000+50000");app=Classic(root,temp)
            until(lambda:app.ready and bool(app.applied))
            check("relaunch restores moves, clocks and engine settings",app.cursor==1 and app.moves[0].uci()=="d2d4"
                  and app.paused and app.applied["Hash"]==128 and app.applied["Threads"]==4)
            app.dismiss_splash()
            from verify_books import verify_books
            active=verify_books(app,check,until)
            app.close();app=None;root=None;gc.collect()
            root=tk.Tk();root.geometry("+50000+50000");app=Classic(root,temp)
            until(lambda:app.ready and bool(app.applied))
            app.dismiss_splash()
            check("selected book and learned suppression survive restart",app.active_book==active and
                  next(r for r in app.entries(chess.Board()) if r.move.uci()=="e2e4").learned==0)
            app.monitor();app.reset_board(chess.Board());app.play_as(chess.BLACK)
            until(lambda:app.cursor==1)
            check("restarted engine actually uses learned repertoire",app.moves[0].uci()=="d2d4")
            app.close();app=None;root=None;gc.collect()
            check("no GUI callback errors",not errors)
            from review_game_tests import GameRecords
            from review_display_tests import DisplayTests
            from review_runtime_tests import RuntimeChecks
            from review_selfplay_openings import SelfPlayOpenings
            from review_startup_defaults import StartupDefaultsTests
            from review_first_move_clock import FirstMoveClockTests
            from review_position_gui_tests import PositionGuiTests
            from review_position_limits_gui_tests import PositionLimitsGuiTests
            from review_position_capacity_tests import CapacityTests
            from review_continuous_play import ContinuousSelfPlay
            for cls in (GameRecords,DisplayTests,RuntimeChecks,StartupDefaultsTests,SelfPlayOpenings,FirstMoveClockTests,PositionGuiTests,PositionLimitsGuiTests,CapacityTests,ContinuousSelfPlay):
                for case in unittest.defaultTestLoader.loadTestsFromTestCase(cls):
                    outcome=unittest.TestResult()
                    case.run(outcome)
                    if outcome.failures or outcome.errors:
                        raise AssertionError((outcome.failures+outcome.errors)[0][1])
                    check(case.shortDescription() or case.id().split(".")[-1].removeprefix("test_").replace("_"," "),True)
                    gc.collect()
        report["passed"]=True
    except Exception:
        report["passed"]=False;report["error"]=traceback.format_exc()
    finally:
        if app is not None:
            try:app.close()
            except Exception:pass
        (folder/"Verification.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    return 0 if report["passed"] else 1
