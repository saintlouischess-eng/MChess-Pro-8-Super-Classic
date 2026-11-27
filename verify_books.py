"""Functional checks used by the one-file app's isolated verifier."""
import sqlite3

import chess
import chess.engine

from book_editor import BookEditor
from user_book import GRADES, key, lesson_for, parse_line


def verify_books(app,check,until):
    app.prefs["sound"]=False
    app.monitor();app.reset_board(chess.Board())
    app.prefs["engine"].update({"Threads":1,"Hash":60,"OwnBook":True,"Ponder":False,"Seed":19,"Book":"Tournament"})
    app.prefs.update(level="Fixed depth",depth=4,learning=True)
    app.apply_engine();until(lambda:app.applied.get("OwnBook") is True)
    book=app.library.create("Verification repertoire");app.set_active_book(book)
    def do_edit():
        editor=BookEditor(app)
        def save():
            editor.tree.selection_set("a2a3");editor.select();editor.grade.set(GRADES[7]);editor.save()
            editor.follow()
            editor.tree.selection_set("a7a6");editor.select();editor.grade.set(GRADES[7]);editor.save()
            editor.dlg.destroy()
        app.root.after(80,save);editor.run()
    app.modal(do_edit)
    check("book editor saves White and Black without moving the playing board",app.cursor==0)
    app.self_play();until(lambda:app.cursor>=2);app.pause()
    check("self-play uses the edited two-ply line",app.moves[:2]==[chess.Move.from_uci(s) for s in ("a2a3","a7a6")])
    b=chess.Board();panel=app.book_panel
    a3=b.parse_san("a3");e4=b.parse_san("e4")
    check("named user books stay separate",all(r.manual is None for r in app.library.entries(1,b,panel.moves(b.epd()))))
    app.prefs["include_factory"]=False
    check("personal-only repertoire hides unedited factory moves",
          [(r.move,r.grade) for r in app.entries(b) if r.grade is not None]==[(a3,7)])
    app.prefs["include_factory"]=True
    app.library.grade_moves(book,[(b,e4)],7)
    rows=app.entries(b)
    check("changing forced move leaves only one forced candidate",
          [r.move for r in rows if r.grade==7]==[e4] and next(r.grade for r in rows if r.move==a3)==6)
    try:
        app.library.grade_moves(book,[(b,a3),(b,chess.Move.from_uci("a7a5"))],2)
    except ValueError:pass
    check("invalid variation rolls back every edit",next(r.manual for r in app.entries(b) if r.move==a3)==6)
    app.library.grade_moves(book,[(b,e4)],None)
    check("remove manual grade restores original move grade",next(r for r in app.entries(b) if r.move==e4).manual is None)
    moves=app.entries(b)
    app.library.grade_moves(book,[(b,r.move) for r in moves],0)
    app.monitor();app.reset_board(b);app.play_as(chess.BLACK)
    until(lambda:app.cursor==1)
    check("all excluded causes an actual engine search",bool(app.info.get("nodes",0)) and
          not str(app.info.get("string","")).startswith("book move:"))
    app.monitor()
    tr1=parse_line(b,"1. Nf3 d5 2. g3")
    tr2=parse_line(b,"1. g3 d5 2. Nf3")
    p1,m1=tr1[-1];p2,m2=tr2[-1];p1.push(m1);p2.push(m2)
    app.library.grade_moves(book,[(p1,p1.parse_san("c5"))],7)
    check("opening edits survive a move order transposition",key(p1)==key(p2) and
          any(r.move==p2.parse_san("c5") and r.manual==7 for r in app.entries(p2)))
    check("underpromotion survives native graded selection",
          panel.choose((prom:=chess.Board("7k/P7/8/8/8/8/8/7K w - - 0 1")),
                       [(prom.parse_uci("a7a8n"),7)],"Tournament",42)[0].uci()=="a7a8n")
    check("variety-only grade follows original native mode rules",panel.choose(b,[(a3,1)],"Standard",5)[0] is None
          and panel.choose(b,[(a3,1)],"Variety",5)[0]==a3)

    learn=app.library.create("Verification learning");app.set_active_book(learn)
    # Recorded protocol-shaped fixtures isolate both sides of the decision rules.
    # A separate live rehearsal exercises these rules on unmodified Super games.
    line=parse_line(b,"1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7")
    def traces(scores):
        events=[]
        for i,(pos,m) in enumerate(line):
            if i%2:events.append(None);continue
            if i==0:info={"string":"book move: original"}
            else:info={"depth":6,"nodes":2000,"pv":[m],"score":chess.engine.PovScore(chess.engine.Cp(scores[i//2-1]),True)}
            events.append(app.book_event(pos,m,info))
        return events
    app.mode="Play"
    loss=traces([10,-12,-43,-96]);gain=traces([5,25,46,85])
    check("mixed search trend cannot add a move",lesson_for(traces([0,80,1,86]),b,True,learn) is None)
    check("missing or imported scores cannot teach a book move",lesson_for([None]*len(line),b,True,learn) is None)
    app.reset_board(b)
    for pos,m in line:
        app.moves.append(m);app.comments.append("");app.board.push(m);app.cursor+=1
    app.book_trace=loss;app.end_result=("0-1","test result")
    app.queue_learning("0-1");app.queue_learning("0-1")
    hist=app.library.history(learn)
    check("poor post-book scores suppress the last book move exactly once",
          len(hist)==1 and hist[0]["move"]=="e2e4" and hist[0]["grade"]==0)
    app.reset_board(b);app.play_as(chess.BLACK);until(lambda:app.cursor>=1)
    check("learned suppression changes the next live opening",app.moves[0].uci()=="d2d4")
    app.monitor();app.library.activate_lesson(learn,hist[0]["id"],False)
    check("undo restores factory grade",next(r.grade for r in app.entries(b) if r.move==e4)==6)
    app.library.activate_lesson(learn,hist[0]["id"],True)
    app.prefs["learning"]=False
    check("switching learning off bypasses the learned book",next(r.grade for r in app.entries(b) if r.move==e4)==6)
    app.prefs["learning"]=True
    proposal=lesson_for(gain,b,True,learn)
    check("improving scores add the first searched reply",proposal[0]["move"]=="g1f3" and proposal[1]==4)
    black_events=[None]*len(line)
    # Exercise the same evidence capture while Black is actually assigned to Super.
    app.mode="Play"
    for i in (1,3,5,7,9):
        pos,m=line[i]
        info={"string":"book move: original"} if i==1 else {"depth":6,"nodes":3000,"pv":[m],"score":chess.engine.PovScore(chess.engine.Cp(-(i-1)*12),True)}
        black_events[i]=app.book_event(pos,m,info)
    check("Black learns from its own perspective",lesson_for(black_events,b,False,learn)[0]["move"]=="b8c6")
    app.library.record(learn,"good-fixture",True,"1-0",proposal)
    pos,m=line[2]
    app.library.grade_moves(learn,[(pos,m)],0)
    check("a human edit overrides an automatic lesson",next(r for r in app.entries(pos) if r.move==m).grade==0)
    app.library.grade_moves(learn,[(pos,m)],None)
    app.save_settings()
    with sqlite3.connect(app.folder/"opening-books.sqlite3") as db:
        check("portable kit creates durable user book data",db.execute("PRAGMA integrity_check").fetchone()[0]=="ok")
    return learn
