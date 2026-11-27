"""Focused VGA and Tk control checks with a temporary profile and no engine process."""
from queue import Queue
import tempfile
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import chess
from PIL import Image, ImageChops

from book_editor import BookEditor, learning_history
from classic import Classic
from dialogs import fit_dialog
from user_book import key


def descendants(parent):
    for child in parent.winfo_children():
        yield child
        yield from descendants(child)


class DisplayTests(unittest.TestCase):
    def test_dos_footer_matches_sapphire_frame_and_speed_mode(self):
        app = self.app
        app.evaluation = "+0.67"
        app.info = {"nodes": 650909, "nps": 2130745}
        app.prefs.update(level="Seconds per move", seconds=5, total_positions=True)

        def assert_row(image, y, reference):
            expected = Image.new("RGB", (152, 16), "#102061")
            for i, char in enumerate(reference):
                if char != " ":
                    expected.paste("#f2f2f2", (8*i, 0, 8*i+8, 16), app.screen.glyph(char))
            actual = image.crop((480, y, 632, y+16))
            self.assertIsNone(ImageChops.difference(actual, expected).getbbox(), reference)

        image = app.screen.render(app)
        assert_row(image, 431, "Evaluation   + 0.67")
        assert_row(image, 447, "Positions   650,909")
        assert_row(image, 463, "5   sec    per move")
        app.prefs["total_positions"] = False
        assert_row(app.screen.render(app), 447, "NPS       2,130,745")

    def setUp(self):
        profile=tempfile.TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        self.root=tk.Tk()
        self.root.geometry("+50000+50000")
        bridge=SimpleNamespace(events=Queue(),send=lambda *_:None,close=lambda:None)
        self.app=Classic(self.root,profile.name,bridge)
        self.addCleanup(self.app.close)
        self.app.prefs["sound"]=False
        self.app.showing_splash=False
        self.app.mode="Monitor"
        self.app.ready=True
        self.root.geometry("990x699+50000+50000")
        self.root.update()
        self.app.paint()

    def key(self,symbol,char="",state=0):
        self.app.keyboard(SimpleNamespace(widget=self.app.canvas,keysym=symbol,char=char,state=state))

    def type_move(self,text):
        for char in text:self.key(char,char)
        self.key("Return")

    def coords(self,x,y):
        a=self.app
        return dict(x=a.ox+int((x+0.5)*a.scale),y=a.oy+int((y+0.5)*a.scale))

    def square(self,name):
        a=self.app;s=chess.parse_square(name)
        col,row=chess.square_file(s),7-chess.square_rank(s)
        if a.flipped:col,row=7-col,7-row
        return self.coords(22+47*col+23,25+47*row+23)

    def mouse(self,event,name):
        self.app.canvas.event_generate(event,**self.square(name))

    def test_fractional_hit_testing_matches_displayed_board_pixels(self):
        a=self.app
        # Color each source pixel by its own x (then y) coordinate and ask
        # Pillow which source pixel is actually displayed after resizing.
        for axis,base in (("x",640),("y",480)):
            width=round(a.scale*base)
            strip=Image.new("I",(base,1));strip.putdata(range(base))
            resized=strip.resize((width,1),Image.Resampling.NEAREST)
            for p in range(width):
                event=SimpleNamespace(x=a.ox+(p if axis=="x" else 0),y=a.oy+(p if axis=="y" else 0))
                pixel=a.point(event)[0 if axis=="x" else 1]
                # At an exact tie PIL's floating-point accumulator may round
                # to either neighbor. Check that on-board ties hit the same square.
                mapped=resized.getpixel((p,0))
                if (2*p+1)*base % (2*width):
                    self.assertEqual(pixel,mapped)
                else:
                    origin=22 if axis=="x" else 25
                    if origin<=mapped<origin+376:self.assertEqual((pixel-origin)//47,(mapped-origin)//47)
        self.assertIsNone(a.screen.square_at(*a.point(SimpleNamespace(x=a.ox-1,y=a.oy+100)),False))

    def test_click_drag_cancel_flip_and_illegal_move(self):
        a=self.app
        self.mouse("<ButtonPress-1>","e2");self.mouse("<ButtonRelease-1>","e2")
        self.mouse("<ButtonPress-1>","e4");self.mouse("<ButtonRelease-1>","d4")
        self.assertEqual(a.cursor,0)
        self.mouse("<ButtonPress-1>","e4");self.mouse("<ButtonRelease-1>","e4")
        self.assertEqual(a.moves[0].uci(),"e2e4")
        a.prefs["flipped"]=True
        self.mouse("<ButtonPress-1>","c7");self.mouse("<Motion>","c5")
        self.assertIsNotNone(a.drag_position)
        image=a.screen.render(a).copy()
        self.assertEqual(a.board.piece_type_at(chess.C7),chess.PAWN)
        self.assertEqual(a.board.piece_type_at(chess.C5),None)
        self.mouse("<ButtonRelease-1>","c5")
        self.assertEqual(a.moves[-1].uci(),"c7c5")
        # Away from the source outline, a hovering sprite and a placed piece
        # have the same original artwork on a target of the same square color.
        after=a.screen.render(a)
        f=7-chess.square_file(chess.C5);r=chess.square_rank(chess.C5)
        box=(22+47*f,25+47*r,69+47*f,72+47*r)
        self.assertIsNone(ImageChops.difference(image.crop(box),after.crop(box)).getbbox())
        self.mouse("<ButtonPress-1>","b1");self.mouse("<ButtonRelease-1>","b3")
        self.assertEqual((a.cursor,a.notice),(2,"Illegal move"))
        self.key("Escape")
        self.assertIsNone(a.selected)

    def test_keyboard_castling_san_coordinate_null_and_menus(self):
        a=self.app
        for text,uci in (("o-o","e1g1"),("O-O-O","e1c1"),("0-0","e1g1")):
            a.reset_board(chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"))
            self.type_move(text)
            self.assertEqual(a.moves[0].uci(),uci)
        a.reset_board(chess.Board())
        self.type_move("nf3");self.type_move("e7e5");self.type_move("--")
        self.assertEqual([m.uci() for m in a.moves],["g1f3","e7e5"])
        self.assertIn("Illegal move",a.notice)
        self.key("f","f",8);self.assertEqual(a.menu,1)
        self.key("Right");self.assertEqual(a.menu,2)
        self.key("Down");self.assertEqual(a.menu_row,1)
        self.key("F10");self.assertIsNone(a.menu)
        self.key("F10")
        with patch.object(a,"save_pgn") as save:
            self.key("s",state=4);save.assert_called_once()
        self.assertIsNone(a.menu)

    def test_score_terminal_and_black_to_move(self):
        a=self.app
        a.reset_board(chess.Board("r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 0 42"))
        self.assertEqual(a.score_rows(),[[42,"...","_"]])
        self.type_move("o-o")
        self.assertEqual(a.score_rows(),[[42,"...","O-O"],[43,"_",""]])
        a.end_result=("1/2-1/2","Insufficient Material 1/2-1/2")
        self.assertEqual(a.score_rows(),[[42,"...","O-O"]])
        for detailed in (True,False):
            a.prefs["detailed"]=detailed
            self.assertIn("1/2-1/2",a.banner())
            self.assertEqual(a.status_line(),"Insufficient Material 1/2-1/2")
        a.end_result=None;a.job="hint"
        self.assertEqual(a.banner(),"Finding a hint...")

    def test_book_and_score_scroll_independently_and_stop_at_full_pages(self):
        a=self.app
        moves=a.book_moves()
        self.assertEqual(len(moves),20)
        a.canvas.event_generate("<MouseWheel>",delta=-480,**self.coords(520,230))
        self.assertEqual((a.book_scroll,a.scrollback),(5,0))
        a.canvas.event_generate("<MouseWheel>",delta=120,**self.coords(520,230))
        self.assertEqual(a.book_scroll,2)
        a.canvas.event_generate("<ButtonPress-1>",**self.coords(510,183))
        self.assertEqual(a.moves,[moves[2][0]])
        a.reset_board(chess.Board())
        a.labels=[(n,c,"e4" if c else "e5") for n in range(1,30) for c in (True,False)]
        a.cursor=len(a.labels);a.board.fullmove_number=30
        a.canvas.event_generate("<MouseWheel>",delta=12000,**self.coords(520,90))
        self.assertEqual(a.scrollback,24)
        a.prefs["detailed"]=False
        a.change_scroll(1);self.assertEqual(a.scrollback,10)
        a.change_scroll(-100);self.assertEqual(a.scrollback,0)
        a.reset_board(chess.Board())

    def test_native_book_columns_after_a_move_and_after_navigation(self):
        a=self.app
        def panel():
            with patch.object(a.screen,"text",wraps=a.screen.text) as draw:
                a.screen.render(a)
            return {(x,y,str(label)) for (x,y,label,*_),kwargs in draw.call_args_list}
        first=panel()
        self.assertIn((520,160,"Book Moves"),first)
        self.assertIn((536-5*8,176,"d2-d4"),first)
        self.assertFalse(any(560<=x<=624 and 176<=y<=400 for x,y,_ in first))
        a.push(a.board.parse_san("e4"))
        black=a.book_moves()
        reply=black[0][0]
        label=a.display_move(a.board,reply)
        a.prefs["flipped"]=True
        second=panel()
        self.assertIn((536-5*8,176,"d2-d4"),second)
        self.assertIn((624-len(label)*8,176,label),second)
        a.canvas.event_generate("<MouseWheel>",delta=-120,**self.coords(510,190))
        a.canvas.event_generate("<ButtonPress-1>",**self.coords(510,183))
        self.assertEqual((a.cursor,a.book_scroll),(1,0))
        a.canvas.event_generate("<ButtonPress-1>",**self.coords(595,183))
        self.assertEqual(a.moves[-1],reply)
        a.navigate(-2)
        self.assertEqual(a.book_scroll,0)
        self.assertFalse(any(560<=x<=624 and 176<=y<400 for x,y,_ in panel()))

    def test_black_to_move_analysis_uses_black_column_first(self):
        a=self.app
        a.mode="Analysis"
        a.pv_board=chess.Board()
        a.pv_board.push_san("e4")
        a.pv_words=["e7-e5","Ng1-f3","Nb8-c6"]
        with patch.object(a.screen,"text",wraps=a.screen.text) as draw:
            a.screen.render(a)
        fields={(x,y,str(label)) for (x,y,label,*_),kwargs in draw.call_args_list}
        self.assertIn((528,160,"Analysis"),fields)
        self.assertIn((568,176,"e7-e5"),fields)
        self.assertIn((504,192,"Ng1-f3"),fields)
        self.assertIn((568,192,"Nb8-c6"),fields)

    def test_book_grade_letters_and_personal_exclusions(self):
        a=self.app
        grades={0:"x",1:"e",2:"2",3:"d",4:"c",5:"b",6:"a",7:"r"}
        a.prefs["include_factory"]=False
        for grade,move in enumerate(list(a.board.legal_moves)[:8]):
            a.library.grade_moves(a.active_book,[(a.board,move)],grade)
        moves=a.book_moves()
        with patch.object(a.screen,"text",wraps=a.screen.text) as draw:
            a.screen.render(a)
        fields={(x,y,str(label)) for (x,y,label,*_),kwargs in draw.call_args_list}
        self.assertEqual(len(moves),8)
        for i,(_,grade) in enumerate(moves):
            self.assertIn((472,176+i*16,grades[grade]),fields)

    def test_browse_sole_book_move_requires_confirmation(self):
        a=self.app
        move=a.board.parse_san("e4")
        a.library.grade_moves(a.active_book,[(a.board,move)],6)
        a.prefs["include_factory"]=False
        self.assertEqual(a.book_moves(),[(move,6)])
        visited=[]
        def choose(label,expected_buttons):
            def interact(parent,dlg,focus):
                try:
                    widgets=list(descendants(dlg))
                    listing=next(w for w in widgets if isinstance(w,tk.Listbox))
                    self.assertEqual(listing.get(0,"end"),("e2-e4    grade 6",))
                    buttons={w.cget("text"):w for w in widgets if isinstance(w,ttk.Button)}
                    self.assertEqual(set(buttons),set(expected_buttons))
                    self.assertEqual(a.cursor,0)
                    visited.append(label);buttons[label].invoke()
                finally:
                    if dlg.winfo_exists():dlg.destroy()
            with patch("dialogs.show",interact):a.browse_book()
        a.mode="Self play";a.job="play"
        initial=(a.game_id,a.board.fen(),a.token,a.unsaved,a.clock_mark)
        choose("Close",["Close"])
        self.assertEqual(a.job,"play")
        self.assertEqual((a.game_id,a.board.fen(),a.token,a.unsaved,a.clock_mark),initial)
        a.mode="Monitor";a.job=None
        choose("Cancel",["Play move","Cancel"])
        self.assertEqual((a.game_id,a.board.fen(),a.token,a.unsaved,a.clock_mark),initial)
        self.assertEqual(a.moves,[])
        choose("Play move",["Play move","Cancel"])
        self.assertEqual(visited,["Close","Cancel","Play move"])
        self.assertEqual(a.moves,[move])
        self.assertEqual(a.select_line(["one game"],"Open game",str),"one game")

    def test_epd_board_and_indicators_use_suite_position(self):
        a=self.app
        self.type_move("e4")
        a.end_result=("1-0","White won 1-0");a.notice=""
        b=chess.Board("r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 0 14")
        a.mode="EPD";a.suite={"positions":[(b,{},"castle test")],"index":0}
        before=a.screen.render(a).copy()
        self.assertEqual((a.banner(),a.status_line()),("EPD 1/1","castle test"))
        for region in ((464,32,632,48),(448,53,632,149),(410,152,453,410)):
            self.assertEqual(len(before.crop(region).getcolors()),1)
        self.key("Home");self.mouse("<ButtonPress-1>","e8")
        a.canvas.event_generate("<ButtonPress-1>",**self.coords(432,395))
        self.assertEqual(a.cursor,1);self.assertIsNone(a.selected)
        a.mode="Monitor";a.suite=None;a.reset_board(b)
        after=a.screen.render(a)
        self.assertIsNone(ImageChops.difference(before.crop((22,25,398,401)),after.crop((22,25,398,401))).getbbox())

    def test_editor_fits_small_monitor_and_skips_double_click_on_header(self):
        a=self.app
        editor=BookEditor(a)
        try:
            with patch("dialogs.work_area",return_value=(9000,5000,9640,5480)):
                fit_dialog(a.root,editor.dlg)
            editor.dlg.deiconify();editor.dlg.update()
            self.assertLess(editor.dlg.winfo_width(),640)
            self.assertLess(editor.dlg.winfo_height(),480)
            scrolls=[w for w in descendants(editor.dlg) if isinstance(w,ttk.Scrollbar) and w.winfo_ismapped()]
            self.assertEqual({str(w.cget("orient")) for w in scrolls},{"horizontal","vertical"})
            viewport=next(w for w in descendants(editor.dlg) if isinstance(w,tk.Canvas) and w!=editor.canvas)
            done=next(w for w in descendants(editor.dlg) if isinstance(w,ttk.Button) and w.cget("text")=="Done")
            done.event_generate("<FocusIn>");editor.dlg.update()
            self.assertTrue(viewport.xview()[0]>0)
            self.assertLessEqual(done.winfo_rootx()+done.winfo_width(),viewport.winfo_rootx()+viewport.winfo_width())
            self.assertLessEqual(done.winfo_rooty()+done.winfo_height(),viewport.winfo_rooty()+viewport.winfo_height())
            self.assertTrue(editor.tree.selection())
            editor.follow_row(SimpleNamespace(x=5,y=3))
            self.assertEqual(len(editor.board.move_stack),0)
            row=editor.tree.get_children()[0]
            x,y,w,h=editor.tree.bbox(row)
            editor.follow_row(SimpleNamespace(x=x+8,y=y+h//2))
            self.assertEqual(editor.board.peek().uci(),row)
        finally:editor.dlg.destroy()

    def test_learning_history_renders_scores_and_undo_restore(self):
        a=self.app
        event={"pos":key(a.board),"move":"e2e4"}
        a.library.record(a.active_book,"test",True,"1-0",(event,4,[0,20,45,80]))
        checked=[]
        def inspect(dlg_parent,dlg,focus):
            try:
                children=list(descendants(dlg))
                tree=next(w for w in children if isinstance(w,ttk.Treeview))
                item,=tree.get_children()
                self.assertEqual(tree.set(item,"scores"),"+0, +20, +45, +80")
                for label,state in (("Undo lesson","Undone"),("Restore lesson","Enabled")):
                    next(w for w in children if isinstance(w,ttk.Button) and w.cget("text")==label).invoke()
                    self.assertEqual(tree.set(item,"status"),state)
                checked.append(True)
            finally:dlg.destroy()
        with patch("book_editor.show",inspect):learning_history(a)
        self.assertEqual(checked,[True])


if __name__=="__main__":
    unittest.main(verbosity=2)
