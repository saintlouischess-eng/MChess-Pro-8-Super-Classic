"""Run actual Classic self-play in a disposable profile; save auditable evidence."""
import gc
import json
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk

import chess
import chess.pgn
from classic import Classic
from user_book import lesson_for


def run(output):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="MChess live learning ") as folder:
        root=tk.Tk();root.withdraw();app=Classic(root,folder)
        try:
            app.prefs.update(level="Fixed depth",depth=5,sound=False)
            app.prefs["engine"].update({"Threads":1,"Hash":60,"Ponder":False,"OwnBook":True})
            app.dismiss_splash()
            for seed in range(1,65):
                app.monitor();app.reset_board(chess.Board())
                app.prefs["engine"]["Seed"]=seed;app.apply_engine();app.self_play()
                limit=time.monotonic()+120
                while not app.end_result and time.monotonic()<limit:
                    root.update();time.sleep(.004)
                    if app.failure:raise RuntimeError(app.failure)
                    if app.cursor>=8:
                        complete=all(sum(bool(e and e["kind"]=="search") for e in app.book_trace[n::2])>=4 for n in (0,1))
                        if complete and not any(lesson_for(app.book_trace,app.start,side,1) for side in (True,False)):
                            break
                if not app.end_result:
                    if time.monotonic()>=limit:raise TimeoutError(app.notice)
                    print("Sample",seed,"no qualifying trend at ply",app.cursor,flush=True)
                    continue
                logged=[dict(l) for l in app.library.history(1)]
                print("Game",seed,"plies",app.cursor,"result",app.end_result,"lessons",len(logged),flush=True)
                if logged:
                    (output/"Self-play.pgn").write_text(app.pgn(),encoding="utf-8")
                    evidence={"seed":seed,"depth":5,"threads":1,"plies":app.cursor,
                              "result":app.end_result,"lessons":logged,"trace":app.book_trace}
                    lesson=logged[0]
                    replay=app.start.copy()
                    for move in app.moves:
                        if replay.epd()==lesson["pos"]:break
                        replay.push(move)
                    if replay.epd()!=lesson["pos"]:raise AssertionError("Could not replay lesson position")
                    app.close();app=None;root=None;gc.collect()
                    root=tk.Tk();root.withdraw();app=Classic(root,folder)
                    app.dismiss_splash();app.monitor()
                    app.load_doc(chess.pgn.Game.from_board(replay))
                    app.play_as(not replay.turn)
                    target=len(replay.move_stack)+1
                    deadline=time.monotonic()+15
                    while app.cursor<target and time.monotonic()<deadline:
                        root.update();time.sleep(.005)
                    if app.cursor!=target:raise RuntimeError("Revisit did not complete")
                    revisit=app.book_trace[-1]
                    evidence["restart_revisit"]=revisit
                    evidence["revisit_san"]=replay.san(app.moves[-1])
                    evidence["revisit_move_number"]=replay.fullmove_number
                    if lesson["grade"] and not app.book_panel.moves(replay.epd()):
                        assert revisit and revisit["kind"]=="book" and revisit["move"]==lesson["move"]
                    if not lesson["grade"]:
                        assert not(revisit and revisit["kind"]=="book" and revisit["move"]==lesson["move"])
                    (output/"Self-play learning.json").write_text(json.dumps(evidence,indent=2),encoding="utf-8")
                    print("After restart:",evidence["revisit_move_number"],evidence["revisit_san"],revisit,flush=True)
                    return
            raise RuntimeError("No learning threshold crossed in this sample")
        finally:
            if app:app.close()


if __name__=="__main__":run(sys.argv[1])
