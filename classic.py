"""MChess Pro 8 Super • stand-alone Windows playing interface."""
from pathlib import Path
from queue import Empty
import json
import io
import os
import secrets
import sqlite3
import tempfile
import time
import uuid
import csv
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, simpledialog
import winsound

import chess
import chess.engine
import chess.pgn
from PIL import Image, ImageTk

from dialogs import fields, setup_position
from book_panel import BookPanel
from opening_rotation import RecentOpenings
from book_editor import BookEditor, learning_history
from user_book import UserBooks, key as book_key, lesson_for
from position_learning import PositionLearning, sample_cp
from position_outbox import PositionOutbox
from position_window import position_history, position_limits
from engine_bridge import EngineBridge
from runtime_components import bundled_component_dir, component_dir, components_ready
from screen import ASSETS, DEFAULT_COLORS, MENU_NAMES, MENU_X, NAVY, Screen
from profile_state import SessionSlot, preferences, valid_session, keep_unreadable

TITLE = "MChess Pro 8 Super"
LEVELS = ("Seconds per move","Fixed depth","Game clock","Tournament clock","Fixed nodes")
ENGINE_DEFAULT = {"Hash":60, "Threads":1, "OwnBook":False, "Book":"Tournament",
                  "Use Tablebases":True, "Seed":-1, "Ponder":False, "Move Overhead":30}
DEFAULTS = {"engine":dict(ENGINE_DEFAULT, OwnBook=True), "level":LEVELS[0],"seconds":5,
            "depth":8,"minutes":5,"increment":0,"period":40,"nodes":100000,
            "coords":True,"show_last":False,"show_targets":False,"show_search":True,
            "sound":True,"san":False,"total_positions":False,"detailed":True,"flipped":False,
            "player":"Player","splash":True,"classic_tones":True,"colors":list(DEFAULT_COLORS),
            "active_book":1,"learning":True,"include_factory":True,"vary_selfplay":True,
            "position_learning":True}


def write_file(path,text):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temp.write_text(text,encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def move_label(board, move, san=False):
    if san or board.is_castling(move):
        return board.san(move)
    symbol=board.piece_at(move.from_square).symbol().upper()
    join="x" if board.is_capture(move) else "-"
    label=("" if symbol=="P" else symbol)+chess.square_name(move.from_square)+join+chess.square_name(move.to_square)
    if move.promotion:label+="="+chess.piece_symbol(move.promotion).upper()
    if board.gives_check(move):
        label += board.san(move)[-1]
    return label


def board_result(board,auto_claim=True):
    outcome=board.outcome()
    if outcome is None:
        if not auto_claim:return None
        if board.is_fifty_moves():reason="Fifty Moves"
        elif board.is_repetition(3):reason="Threefold Repetition"
        else:return None
        return ("1/2-1/2",reason+" 1/2-1/2")
    result=outcome.result()
    return (result,outcome.termination.name.replace("_"," ").title()+" "+result)


class Classic:
    def __init__(self, root, state_dir=None, bridge=None):
        self.root=root
        self.profile=Path(state_dir) if state_dir else Path(os.environ["LOCALAPPDATA"])/"MChess Pro 8 Super Classic"
        self.slot=SessionSlot(self.profile)
        self.folder=self.slot.folder
        self.prefs=json.loads(json.dumps(DEFAULTS))
        self.protect_settings=False;self.recovery_note=""
        settings_path=self.folder/"settings.json"
        try:
            source=settings_path
            if self.slot.number>1 and not source.exists():source=self.profile/"settings.json"
            saved=json.loads(source.read_text(encoding="utf-8"))
            if not isinstance(saved,dict):raise ValueError("Invalid settings file")
            self.prefs=preferences(DEFAULTS,saved,LEVELS)
        except FileNotFoundError:pass
        except (OSError,ValueError,TypeError):
            try:self.recovery_note="Original settings preserved at "+str(keep_unreadable(source))
            except OSError:
                self.protect_settings=True;self.recovery_note="Could not read or back up settings.json. New settings apply only in this window."
        if self.prefs["level"] not in LEVELS:self.prefs["level"]=LEVELS[0]
        components = component_dir()
        self.screen=Screen(components / "graphics")
        self.book_panel=BookPanel(components)
        self.library=UserBooks(self.profile)
        self.experience=PositionLearning(self.profile)
        self.position_outbox=PositionOutbox(self.folder)
        self.position_usage={}
        self.last_position_learned=""
        if not self.library.unavailable:
            try:
                if self.prefs["active_book"] not in self.library.books():self.prefs["active_book"]=1
            except sqlite3.DatabaseError as exc:self.library.disable(exc)
        self.showing_splash=self.prefs["splash"]
        self.eco=json.loads((ASSETS/"eco.json").read_text(encoding="utf-8"))
        self.root.title(TITLE+"  |  Classic Windows"+(f"  |  Game {self.slot.number}" if self.slot.number>1 else ""))
        self.root.iconbitmap(default=str(components / "graphics" / "classic.ico"))
        w=max(640,min(1024,root.winfo_screenwidth()-100,int((root.winfo_screenheight()-115)*4/3)))
        self.root.geometry(f"{w}x{w*3//4}");self.root.minsize(640,480)
        self.canvas=tk.Canvas(root,bg=NAVY,highlightthickness=0,takefocus=True)
        self.canvas.pack(fill="both",expand=True)
        self.surface=self.canvas.create_image(0,0,anchor="nw")
        self.ox=self.oy=0;self.scale=1;self.photo=None
        self.menu=None;self.menu_row=0;self.typed="";self.notice="";self.notice_until=0
        self.recent_openings=RecentOpenings()
        self.bridge=bridge or EngineBridge()
        self.ready=False;self.failure="";self.schema={};self.applied={};self.config_id=0;self.config_pending=False
        self.protect_recovery=False
        self.token=0;self.game_id=0;self.job=None;self.suspended=False
        self.mode="Play";self.human=chess.WHITE;self.paused=False;self.closed=False;self.suite=None
        self.clock_mark=None;self.scrollback=0;self.book_scroll=0;self.changed=True;self.painted_clock=None
        self.selected=None;self.targets=set();self._menu_timer=None
        self.menus=self.make_menus()
        self.doc=chess.pgn.Game()
        self.reset_board(chess.Board())
        self.restore_session()
        self.canvas.bind("<Configure>",lambda _:self.dirty())
        self.canvas.bind("<ButtonPress-1>",self.mouse_down)
        self.canvas.bind("<ButtonRelease-1>",self.mouse_up)
        self.canvas.bind("<Motion>",self.motion)
        self.canvas.bind("<Button-3>",lambda _:self.clear_input())
        self.canvas.bind("<MouseWheel>",self.wheel)
        root.bind("<KeyPress>",self.keyboard)
        root.protocol("WM_DELETE_WINDOW",self.close)
        self.canvas.focus_set()
        self._timer=root.after(15,self.tick)

    def __getattr__(self,name):
        if name in ("flipped","colors","coords","show_last","show_targets","show_search"):
            return self.prefs[name]
        raise AttributeError(name)

    def make_menus(self):
        def item(label,fn,check=None):return (label,fn,check)
        return [
            [item("New game   Ctrl+N",self.new_game),item("Trade sides   F2",self.trade),
             item("Play White",lambda:self.play_as(chess.WHITE)),item("Play Black",lambda:self.play_as(chess.BLACK)),
             item("Self play   Ctrl+A",self.self_play,lambda:self.mode=="Self play" and not self.continuous_selfplay),
             item("Continuous self play",self.toggle_continuous_selfplay,lambda:self.continuous_selfplay),
             item("Monitor / enter moves",self.monitor,lambda:self.mode=="Monitor"),
             item("Pause / resume   Space",self.pause,lambda:self.paused),
             item("Move now   F3",self.move_now),item("Take back   Left",lambda:self.navigate(-1)),
             item("Forward   Right",lambda:self.navigate(1)),item("Set up position...",self.setup),
             item("Resign game...",self.resign)],
            [item("New game   Ctrl+N",self.new_game),item("Open game PGN...   Ctrl+O",self.open_pgn),
             item("Save game PGN...   Ctrl+S",self.save_pgn),item("Open position FEN / EPD...",self.open_position),
             item("Save position FEN...",self.save_fen),item("Paste FEN...",self.paste_fen),
             item("Copy FEN",self.copy_fen),item("Exit   Alt+F4",self.close)],
            [item(level+"...",lambda l=level:self.level_dialog(l),lambda l=level:self.prefs["level"]==l) for level in LEVELS],
            [item("Reverse board   F5",lambda:self.toggle("flipped"),lambda:self.flipped),
             item("Coordinates",lambda:self.toggle("coords"),lambda:self.coords),
             item("Last move",lambda:self.toggle("show_last"),lambda:self.show_last),
             item("Legal move dots",lambda:self.toggle("show_targets"),lambda:self.show_targets),
             item("Search information",lambda:self.toggle("show_search"),lambda:self.show_search),
             item("Clocks and variation panel",lambda:self.toggle("detailed"),lambda:self.prefs["detailed"]),
             item("Nodes per second",lambda:self.toggle("total_positions"),lambda:not self.prefs["total_positions"]),
             item("Short algebraic notation",lambda:self.toggle("san"),lambda:self.prefs["san"]),
             item("Startup title screen",lambda:self.toggle("splash"),lambda:self.prefs["splash"]),
             item("Light square color...",lambda:self.pick_color(0)),item("Dark square color...",lambda:self.pick_color(1)),
             item("Original DOS colors",self.reset_colors),item("Full screen   F11",self.fullscreen)],
            [item("Engine options...",self.engine_dialog),item("Restart engine",self.restart_engine),
             item("Position learning",self.toggle_position_learning,lambda:self.prefs["position_learning"]),
             item("Learned positions...",self.show_learned_positions),
             item("Position memory limits...",self.configure_position_limits),
             item("Player name...",self.player_name),
             item("Sound effects",lambda:self.toggle("sound"),lambda:self.prefs["sound"]),
             item("Classic move tones",lambda:self.toggle("classic_tones"),lambda:self.prefs["classic_tones"]),
             item("Test sound",self.test_sound),item("Keyboard help   F1",self.help),
             item("About MChess...",self.about)],
            [item("Opening information",self.opening_info),item("Find an opening...",self.choose_opening),
             item("Edit opening book...",self.edit_book)],
            [item("Use opening book",lambda:self.engine_setting("OwnBook",not self.prefs["engine"]["OwnBook"]),lambda:self.prefs["engine"]["OwnBook"])]+
            [item(v,lambda x=v:self.choose_book(x),lambda x=v:self.prefs["engine"]["Book"]==x) for v in ("Tournament","Standard","Variety")]+
            [item("Browse book moves...",self.browse_book),
             item("Edit opening book...",self.edit_book),
             item("Include original MChess book",lambda:self.switch_book_option("include_factory"),lambda:self.prefs["include_factory"]),
             item("Vary self-play openings",lambda:self.switch_book_option("vary_selfplay"),lambda:self.prefs["vary_selfplay"]),
             item("Book learning",self.toggle_learning,lambda:self.prefs["learning"] and not self.library.unavailable),
             item("Learning history...",lambda:self.personal_book_dialog(lambda:learning_history(self)))],
            [item("Analyze position   F6",self.analyze,lambda:self.mode=="Analysis"),
             item("Hint   F4",self.hint),item("Show principal variation...",self.show_pv),
             item("Analyze EPD file...",self.analyze_epd),item("Stop analysis",self.stop_analysis)]
        ]

    def item_label(self,item):
        label,_,check=item
        return (("* " if check() else "  ")+label) if check else label

    def reset_board(self,board,*,continuous=False):
        self.stop_work()
        self.continuous_selfplay=continuous
        self.next_selfplay_at=None
        self.game_id+=1;self.board=board.copy(stack=False);self.start=self.board.copy(stack=False)
        self.moves=[];self.cursor=0;self.labels=[];self.openings=[self.eco.get(self.board.epd())]
        self.game_key=uuid.uuid4().hex;self.book_trace=[];self.book_rng=None;self.learning_due=None
        self.position_trace=[]
        limit=self.prefs["minutes"]*60.
        self.clocks=[limit,limit];self.clock_history=[self.clocks.copy()]
        self.elapsed=[0.,0.];self.elapsed_history=[self.elapsed.copy()]
        self.headers={};self.comments=[];self.recorded_result=None;self.unsaved=False
        self.player_roles=["unknown","unknown"];self.update_players()
        self.doc=chess.pgn.Game();self.doc.setup(self.start)
        if continuous:self.start_continuous_record()
        self.clock_mark=None;self.typed="";self.scrollback=0;self.book_scroll=0;self.clear_input()
        self.notice="";self.clear_info();self.dirty()

    def clear_info(self):
        self.info={};self.pv_board=None;self.considering="";self.planning="";self.depth="";self.evaluation=""
        self.pv_words=[]

    def dirty(self):
        self.changed=True

    def clear_input(self):
        self.selected=None;self.targets=set();self.drag_origin=None;self.drag_position=None
        self.pressed_target=None;self.typed="";self.dirty()

    def flash(self,msg):
        self.notice=msg;self.notice_until=time.monotonic()+3;self.dirty()

    def beep(self,kind,test=False):
        if self.prefs["sound"] or test:
            try:winsound.PlaySound(str(ASSETS/"sounds"/(kind+".wav")),winsound.SND_FILENAME|winsound.SND_ASYNC|winsound.SND_NODEFAULT)
            except RuntimeError:pass

    def test_sound(self):
        if self.prefs["classic_tones"]:
            self.beep("human",test=True);self.root.after(330,lambda:self.beep("computer",test=True))
        else:self.beep("check",test=True)

    def dismiss_splash(self):
        self.showing_splash=False;self.schedule();self.dirty()

    def last_squares(self):
        if not self.cursor:return ()
        move=self.moves[self.cursor-1]
        return (move.from_square,move.to_square)

    def score_rows(self):
        rows=[]
        for number,color,label in self.labels[:self.cursor]:
            if not rows or rows[-1][0]!=number:rows.append([number,"...",""])
            rows[-1][1 if color else 2]=label
        if not self.end_result:
            number=self.board.fullmove_number
            if not rows or rows[-1][0]!=number:rows.append([number,"...",""])
            rows[-1][1 if self.board.turn else 2]="_"
        return rows

    def refresh_labels(self):
        b=self.start.copy();self.labels=[]
        for m in self.moves:
            self.labels.append((b.fullmove_number,b.turn,move_label(b,m,self.prefs["san"])));b.push(m)
        self.dirty()

    def clock_visible(self):
        return self.prefs["level"] in ("Game clock","Tournament clock")

    def time_left(self):
        times=self.clocks.copy()
        if self.clock_mark is not None and self.clock_visible():
            color=self.board.turn
            times[color]=max(0.,times[color]-(time.monotonic()-self.clock_mark))
        return times

    def elapsed_now(self):
        times=self.elapsed.copy()
        if self.clock_mark is not None:times[int(self.board.turn)]+=time.monotonic()-self.clock_mark
        return times

    def clock_label(self,color):
        seconds=(max(0,int(self.time_left()[int(color)]+.999)) if self.clock_visible()
                 else int(self.elapsed_now()[int(color)]))
        return f"{seconds//3600}:{seconds//60%60:02}:{seconds%60:02}"

    def freeze_clock(self):
        self.clocks=self.time_left();self.elapsed=self.elapsed_now();self.clock_mark=None

    def level_fields(self):
        p=self.prefs
        if p["level"] == "Seconds per move":
            seconds = str(p["seconds"])
            return seconds.ljust(max(4, len(seconds) + 1)) + "sec", "per move"
        return {"Fixed depth": ("Fixed depth", str(p["depth"])),
                "Game clock": (f"{p['minutes']} min", f"+ {p['increment']} sec"),
                "Tournament clock": ("1 move" if p['period'] == 1 else f"{p['period']} moves", f"/ {p['minutes']}m"),
                "Fixed nodes": (f"{p['nodes']:,}", "node" if p['nodes'] == 1 else "nodes")}[p["level"]]

    def limit(self):
        p=self.prefs;mode=p["level"]
        if mode==LEVELS[0]:return chess.engine.Limit(time=p["seconds"])
        if mode==LEVELS[1]:return chess.engine.Limit(depth=p["depth"])
        if mode==LEVELS[4]:return chess.engine.Limit(nodes=p["nodes"])
        black,white=self.time_left()
        inc=p["increment"] if mode=="Game clock" else 0
        left=p["period"]-(self.board.fullmove_number-1)%p["period"] if mode=="Tournament clock" else None
        return chess.engine.Limit(white_clock=max(.001,white),black_clock=max(.001,black),
                                  white_inc=inc,black_inc=inc,remaining_moves=left)

    def has_search_info(self):
        return bool(self.info.get("currmove") or self.info.get("nodes") or self.info.get("nps"))

    def counter_fields(self,book):
        if self.has_search_info():
            key = "nodes" if self.prefs["total_positions"] else "nps"
            value = self.info.get(key)
            if value is None:
                return "", ""
            return ("Positions" if key == "nodes" else "NPS"), f"{value:,}"
        if self.mode in ("Analysis", "EPD") or self.job == "hint":
            return "", ""
        if self.cursor == 0 and self.start.fen() == chess.STARTING_FEN:
            return "NORMAL", "STYLE"
        mode = self.prefs["engine"]["Book"]
        threshold = 1 if mode == "Variety" else 2
        if self.prefs["engine"]["OwnBook"] and (any(grade >= threshold for _,grade in book)
                or self.info.get("string","").startswith("book move:")):
            name = "Wide variety" if mode == "Variety" else mode
            if not self.prefs["include_factory"] and not self.library.unavailable:
                try:
                    name = self.library.books().get(self.active_book, "Personal")
                except sqlite3.DatabaseError:
                    name = "Personal"
            return name.upper()[:14], "BOOK"
        return "", ""

    def status_line(self):
        if self.notice and time.monotonic()<self.notice_until:return self.notice
        if self.mode=="EPD" and self.suite:
            positions=self.suite["positions"]
            index=self.suite["index"]
            return positions[index][2] if index<len(positions) else "EPD analysis complete"
        if self.library.unavailable:return "Personal book unavailable - see Settings / About"
        if self.prefs["position_learning"] and self.experience.unavailable and not self.experience.busy:
            return "Position memory unavailable - see Learned positions"
        if self.end_result:
            result,reason=self.end_result
            return reason if result in reason else f"{reason} {result}"
        if self.failure:return "Engine error - see Settings / About"
        if self.cursor == 0 and self.board.fen() == chess.STARTING_FEN:
            return "The initial position."
        entry=self.openings[self.cursor]
        return " ".join(entry[:2]) if entry else "Custom position"

    def banner(self):
        if self.mode=="EPD" and self.suite:
            count=len(self.suite["positions"])
            number=min(count,self.suite["index"]+1)
            return f"EPD {number}/{count}"+(" paused" if self.paused else "")
        if self.end_result:
            result,reason=self.end_result
            if self.job=="analysis":return f"Analyzing {result}"
            if self.job=="hint":return f"Finding hint {result}"
            caption=reason if result in reason else f"{reason} {result}"
            return caption if len(caption)<=(21 if self.prefs["detailed"] else 27) else result
        if self.failure:return "Engine unavailable"
        if not self.ready:return "Loading MChess..."
        if self.paused:return "Paused"
        if self.job=="hint":return "Finding a hint..."
        if self.mode=="Analysis":return "Analyzing"
        if self.mode=="Monitor":return "Monitor"
        if self.job=="play":return ("White" if self.board.turn else "Black")+" thinking"
        return ("White" if self.board.turn else "Black")+" to move"

    def stop_work(self):
        self.token+=1;self.job=None
        self.bridge.send("idle")

    def settings(self):
        opts=dict(self.prefs["engine"]);ponder=opts.pop("Ponder")
        return opts,ponder

    def start_job(self,kind):
        self.token+=1;self.job=kind;self.clear_info()
        opts,ponder=self.settings()
        limit=self.limit() if kind=="play" else chess.engine.Limit(time=min(5,self.prefs["seconds"]))
        if kind in ("analysis","hint"):
            opts["OwnBook"]=False
        if kind=="analysis":limit=None
        if kind=="play" and opts["OwnBook"]:
            rows=self.entries(self.board)
            prefix=self.selfplay_prefix() if self.prefs["vary_selfplay"] and opts["Seed"]<0 and rows else None
            if prefix is not None or not self.prefs["include_factory"] or any(r.manual is not None or r.learned is not None for r in rows):
                if self.book_rng is None:
                    seed=opts["Seed"]
                    self.book_rng=secrets.randbits(16) if seed<0 else seed
                moves=[(r.move,r.grade) for r in rows if r.grade is not None]
                candidates=self.recent_openings.candidates(self.game_key,prefix,moves,opts["Book"]) if prefix is not None else moves
                move,self.book_rng=self.book_panel.choose(self.board,candidates,opts["Book"],self.book_rng)
                if move is None and candidates!=moves:
                    move,self.book_rng=self.book_panel.choose(self.board,moves,opts["Book"],self.book_rng)
                if move:
                    if self.mode!="Self play":self.bridge.send("idle")
                    source="Classic self-play book" if prefix is not None else "Classic user book"
                    info={"string":"book move: "+source,"nodes":0,"depth":1,"pv":[move]}
                    self.bridge.events.put(("info",self.token,info))
                    self.bridge.events.put(("best",self.token,chess.engine.PlayResult(move,None,info)))
                    self.dirty();return
                # With all candidates excluded, hand this position to the search.
                # Suppress its embedded book for this go so it cannot replay the old book entry.
                opts["OwnBook"]=False
        self.bridge.send(kind,self.token,self.board.copy(),limit,opts,self.game_id,
                         ponder and self.mode=="Play" and kind=="play",self.position_hints())
        self.dirty()

    def selfplay_prefix(self):
        if (self.mode!="Self play" or self.cursor>=self.recent_openings.max_plies
                or self.start.fen()!=chess.STARTING_FEN):return None
        prefix=tuple(move.uci() for move in self.moves[:self.cursor])
        return prefix if self.recent_openings.follows(self.game_key,prefix) else None

    def schedule(self):
        if self.closed or self.showing_splash or self.failure or not self.ready or self.config_pending or self.suspended or self.paused or self.job:return
        if self.mode=="EPD":
            if self.suite:self.next_epd()
            return
        if self.mode=="Analysis":
            if any(self.board.legal_moves):self.start_job("analysis")
            return
        if self.end_result:
            self.prepare_next_selfplay()
            return
        if self.detect_end():return
        if self.mode=="Monitor":return
        # Super may search the opening move immediately. The game clock starts
        # on the next side's turn, after a legal move is on the score sheet.
        if self.cursor > 0 and self.clock_mark is None:
            self.clock_mark=time.monotonic()
        if self.mode=="Self play" or self.board.turn!=self.human:self.start_job("play")

    def display_board(self):
        if self.mode=="EPD" and self.suite and self.suite["index"]<len(self.suite["positions"]):
            return self.suite["positions"][self.suite["index"]][0]
        return self.board

    @property
    def end_result(self):
        return self.recorded_result if self.cursor==len(self.moves) else None

    @end_result.setter
    def end_result(self,result):
        self.recorded_result=result

    def detect_end(self):
        if self.cursor!=len(self.moves):return False
        result=board_result(self.board,auto_claim=self.mode in ("Play","Self play"))
        if not result:return False
        self.recorded_result=result
        self.freeze_clock();self.stop_work();self.beep("end");self.dirty()
        self.queue_learning(result[0])
        self.prepare_next_selfplay()
        return True

    def resign(self):
        if self.mode!="Play" or self.end_result or self.cursor!=len(self.moves):
            self.flash("Resign is available in a live game against Super");return
        if not self.modal(lambda:messagebox.askyesno(TITLE,"Resign your game against Super?",parent=self.root)):return
        self.freeze_clock();self.stop_work()
        result="0-1" if self.human else "1-0"
        reason=("White" if self.human else "Black")+" resigned"
        self.headers.update(Termination="normal",TerminationDetails=reason)
        self.recorded_result=(result,reason+" "+result)
        self.unsaved=True;self.beep("end");self.queue_learning(result);self.autosave();self.dirty()

    def discard_future(self):
        if self.cursor<len(self.moves):
            if self.recorded_result and self.continuous_selfplay:
                self.game_key=uuid.uuid4().hex
                self.next_selfplay_at=None
                self.headers.pop("ClassicGameId",None);self.doc.headers.pop("ClassicGameId",None)
                self.start_continuous_record()
            del self.moves[self.cursor:];del self.labels[self.cursor:];del self.comments[self.cursor:]
            del self.clock_history[self.cursor+1:];del self.openings[self.cursor+1:]
            del self.elapsed_history[self.cursor+1:]
            del self.book_trace[self.cursor:]
            del self.position_trace[self.cursor:]
            self.learning_due=None
            for name in ("Termination","TerminationDetails","PlyCount"):
                self.headers.pop(name,None);self.doc.headers.pop(name,None)
            self.headers["Result"]="*";self.recorded_result=None

    def push(self,move,by_engine=False,report=None):
        if self.end_result or move not in self.board.legal_moves:return False
        if self.mode in ("Play","Self play") and self.clock_visible() and self.time_left()[int(self.board.turn)]<=0:
            self.flag();return False
        self.freeze_clock();b=self.board
        self.discard_future()
        if by_engine and report and str(report.get("string","")).startswith("book move:") and not report.get("nodes"):
            prefix=self.selfplay_prefix()
            if prefix is not None:self.recent_openings.remember(self.game_key,(*prefix,move.uci()))
        if self.mode in ("Play","Self play"):self.update_players()
        self.book_trace.append(self.book_event(b,move,report) if by_engine else None)
        self.position_trace.append(self.position_event(b,move,report) if by_engine else None)
        self.moves.append(move);self.comments.append("")
        self.labels.append((b.fullmove_number,b.turn,move_label(b,move,self.prefs["san"])))
        sound="promotion" if move.promotion else "castle" if b.is_castling(move) else "capture" if b.is_capture(move) else "move"
        if self.mode in ("Play","Self play") and self.prefs["level"]=="Game clock":self.clocks[int(b.turn)]+=self.prefs["increment"]
        if self.mode in ("Play","Self play") and self.prefs["level"]=="Tournament clock" and b.fullmove_number%self.prefs["period"]==0:
            self.clocks[int(b.turn)]+=self.prefs["minutes"]*60
        b.push(move);self.cursor+=1;self.clock_history.append(self.clocks.copy());self.elapsed_history.append(self.elapsed.copy())
        self.openings.append(self.eco.get(b.epd(),self.openings[-1]))
        self.clear_input();self.scrollback=0;self.book_scroll=0;self.unsaved=True;self.end_result=None;self.notice=""
        if not self.detect_end():
            if self.prefs["classic_tones"]:
                high=(b.turn==chess.WHITE) if self.mode=="Self play" else by_engine
                self.beep("computer" if high else "human")
            else:self.beep("check" if b.is_check() else sound)
        self.autosave();self.schedule();self.dirty()
        return True

    def flag(self):
        loser=self.board.turn;self.freeze_clock();self.clocks[int(loser)]=0
        self.discard_future()
        result="1/2-1/2" if self.board.has_insufficient_material(not loser) else ("0-1" if loser else "1-0")
        reason=("White" if loser else "Black")+" flag"
        self.headers.update(Termination="time forfeit",TerminationDetails=reason)
        self.recorded_result=(result,reason+" "+result)
        self.stop_work();self.beep("end");self.unsaved=True;self.autosave();self.dirty()
        self.prepare_next_selfplay()

    def on_event(self,event):
        kind,token,data=event
        if kind=="ready":
            _,self.schema=data;self.ready=True
            for name,opt in self.schema.items():
                try:self.prefs["engine"][name]=opt.parse(self.prefs["engine"].get(name,opt.default))
                except (ValueError,chess.engine.EngineError):self.prefs["engine"][name]=opt.default
            self.request_configuration()
        elif kind=="fatal":
            self.failure=data;self.job=None;self.freeze_clock();self.paused=True
            self.flash("Engine unavailable - see Settings / About")
        elif kind=="position_snapshot":
            self.experience.adopt_snapshot(token,data)
        elif kind=="config_error":
            if token!=self.config_id:return
            self.config_pending=False;self.paused=True;self.freeze_clock();self.flash(data)
        elif kind=="configured":
            if token!=self.config_id:return
            self.applied=data;self.config_pending=False;self.schedule()
        elif token!=self.token:return
        elif kind=="position_usage":
            self.position_usage=data
        elif kind=="error":
            self.job=None;self.freeze_clock();self.paused=True;self.flash(data)
        elif kind=="info":
            board=self.display_board()
            # A PV or score update can announce a new depth before its first root move.
            if data.get("depth",self.info.get("depth")) != self.info.get("depth") or "currmove" in data:
                for key in ("currmove","currmovenumber","root_total"):
                    self.info.pop(key,None)
            self.info.update(data);self.pv_board=board.copy(stack=False)
            self.depth=str(self.info.get("depth",""))
            pv=self.info.get("pv") or []
            active=self.info.get("currmove")
            self.considering=move_label(board,active,self.prefs["san"]) if active in board.legal_moves else ""
            ordinal,total = self.info.get("currmovenumber"),self.info.get("root_total")
            if self.considering and isinstance(ordinal,int) and isinstance(total,int) and 1 <= ordinal <= total:
                self.considering = f"{self.considering:<8}({ordinal:2d}/{total:2d})"
            score=self.info.get("score")
            if score:
                v=score.white()
                self.evaluation=f"M{v.mate():+d}" if v.is_mate() else f"{v.score()/100:+.2f}"
            self.pv_words=[];b=board.copy(stack=False)
            for m in pv[:22]:
                if m not in b.legal_moves:break
                self.pv_words.append(move_label(b,m,self.prefs["san"]));b.push(m)
            self.planning=self.pv_words[0] if self.pv_words else ""
        elif kind=="best":
            job=self.job;self.job=None
            if job=="epd":
                self.epd_result(data.move)
            elif data.move not in self.board.legal_moves:
                self.paused=True;self.freeze_clock();self.flash("Engine returned no legal move")
            elif job=="hint":
                self.flash("Hint: "+self.board.san(data.move))
                if self.mode=="Analysis":self.schedule()
            elif job=="play":
                self.push(data.move,by_engine=True,report=data.info)
        elif kind=="finished":
            self.job=None
        self.dirty()

    def tick(self):
        if self.closed:return
        if self.prefs["position_learning"] and self.position_outbox.tick(self.experience):
            self.flash("Saved pending position memory")
        for _ in range(250):
            try:event=self.bridge.events.get_nowait()
            except Empty:break
            self.on_event(event)
            if self.mode=="Self play" and event[0]=="best":
                # Show each instantly available book move on the board before
                # consuming the next one in this same UI callback.
                break
        if self.clock_mark is not None:
            times=self.time_left() if self.clock_visible() else self.elapsed_now()
            if self.clock_visible() and times[int(self.board.turn)]<=0:self.flag()
            labels=tuple(map(int,times))
            if self.painted_clock!=labels:self.dirty();self.painted_clock=labels
        if self.notice and time.monotonic()>=self.notice_until:self.notice="";self.dirty()
        if (self.next_selfplay_at is not None and time.monotonic()>=self.next_selfplay_at
                and self.continuous_selfplay and self.mode=="Self play" and self.end_result
                and not (self.showing_splash or self.paused or self.suspended or self.menu is not None
                         or self.failure or self.config_pending or self.job) and self.ready):
            self.reset_board(chess.Board(),continuous=True)
            self.autosave()
            self.schedule()
        if self.changed:self.paint()
        self._timer=self.root.after(55,self.tick)

    def paint(self):
        w,h=max(1,self.canvas.winfo_width()),max(1,self.canvas.winfo_height())
        self.scale=min(w/640,h/480)
        width,height=max(1,round(640*self.scale)),max(1,round(480*self.scale))
        self.ox=(w-width)//2;self.oy=(h-height)//2
        frame=self.screen.render(self).resize((width,height),Image.Resampling.NEAREST)
        self.photo=ImageTk.PhotoImage(frame);self.canvas.itemconfig(self.surface,image=self.photo)
        self.canvas.coords(self.surface,self.ox,self.oy);self.changed=False

    def point(self,event):
        # Nearest-neighbor resizing samples the center of each output pixel.
        w=max(1,round(640*self.scale));h=max(1,round(480*self.scale))
        return ((2*(event.x-self.ox)+1)*640//(2*w),(2*(event.y-self.oy)+1)*480//(2*h))

    def menu_at(self,x):
        for i,left in enumerate(MENU_X):
            if left-7<=x<left+len(MENU_NAMES[i])*8+7:return i
        return None

    def mouse_down(self,event):
        self.canvas.focus_set()
        if self.showing_splash:self.dismiss_splash();return
        self.drag_origin=None;self.drag_position=None;self.pressed_target=None
        x,y=self.point(event)
        if 0<=y<16:
            new=self.menu_at(x)
            self.menu=None if new==self.menu else new
            self.menu_row=0;self.dirty();return
        if self.menu is not None:
            left,top,width,height=self.screen.menu_geom(self)
            row=(y-top-3)//18
            if left<=x<left+width and 0<=row<len(self.menus[self.menu]) and y<top+height:
                self.invoke(row)
            else:self.menu=None;self.dirty()
            return
        if self.mode=="EPD":return
        if self.prefs["detailed"]:
            for label,cx,cy in self.screen.arrows:
                if abs(x-cx)<=19 and abs(y-cy)<=15:
                    if label=="back":self.navigate(-1)
                    elif label=="forward":self.navigate(1)
                    else:
                        book=self.book_moves()
                        if book:self.scroll_book(-3 if label=="up" else 3,book)
                        else:self.change_scroll(3 if label=="up" else -3)
                    return
            left=self.screen.book_left[self.board.turn]
            capacity=self.screen.book_rows(self)
            if (left<=x<self.screen.book_right[self.board.turn]+8
                    and self.screen.book_first_y<=y<self.screen.book_first_y+16*capacity and self.can_enter()):
                moves=self.book_moves()
                i=self.screen.book_offset(self.book_scroll,len(moves),capacity)+(y-self.screen.book_first_y)//16
                if i<len(moves):self.enter(moves[i][0]);return
        sq=self.screen.square_at(x,y,self.flipped)
        if sq is None:return
        if not self.can_enter():
            self.flash("Pause or use Monitor to enter moves");return
        if self.selected is not None and sq in self.targets:
            self.pressed_target=sq;return
        p=self.board.piece_at(sq)
        if p and p.color==self.board.turn:
            self.selected=sq;self.drag_origin=sq;self.drag_anchor=(x,y);self.typed=""
            self.targets={m.to_square for m in self.board.legal_moves if m.from_square==sq}
            self.dirty()
        elif self.selected is not None:
            self.attempt(self.selected,sq)
        else:self.clear_input()

    def mouse_up(self,event):
        sq=self.screen.square_at(*self.point(event),self.flipped)
        src=self.drag_origin;target=self.pressed_target
        self.drag_origin=None;self.drag_position=None;self.pressed_target=None
        if self.menu is not None:return
        if target is not None and sq==target and self.selected is not None:
            self.attempt(self.selected,sq)
        elif src is not None and sq is not None and sq!=src:
            self.attempt(src,sq)
        if src is not None:self.dirty()

    def motion(self,event):
        x,y=self.point(event)
        if self.menu is None:
            if self.drag_origin is not None:
                dx,dy=self.drag_anchor
                if self.drag_position or abs(x-dx)+abs(y-dy)>4:
                    self.drag_position=(x,y) if self.screen.square_at(x,y,self.flipped) is not None else None
                    self.dirty()
            return
        old=(self.menu,self.menu_row)
        if 0<=y<16:
            new=self.menu_at(x)
            if new is not None and new!=self.menu:self.menu=new;self.menu_row=0
        else:
            left,top,width,height=self.screen.menu_geom(self)
            row=(y-top-3)//18
            if left<=x<left+width and 0<=row<len(self.menus[self.menu]) and y<top+height:self.menu_row=row
        if old!=(self.menu,self.menu_row):self.dirty()

    def wheel(self,event):
        if self.menu is not None or self.showing_splash or self.mode=="EPD" or not event.delta:return
        x,y=self.point(event)
        if not 404<=x<638:return
        step=3*max(1,abs(event.delta)//120)*(1 if event.delta>0 else -1)
        detailed=self.prefs["detailed"]
        if 48<=y<(152 if detailed else 380):self.change_scroll(step)
        elif (detailed and self.screen.book_left[self.board.turn]<=x<self.screen.book_right[self.board.turn]+8
              and 157<=y<self.screen.book_first_y+16*self.screen.book_rows(self)):
            self.scroll_book(-step,self.book_moves())

    def scroll_book(self,step,book):
        capacity=self.screen.book_rows(self)
        current=self.screen.book_offset(self.book_scroll,len(book),capacity)
        self.book_scroll=self.screen.book_offset(current+step,len(book),capacity);self.dirty()

    def change_scroll(self,step):
        limit=max(0,len(self.score_rows())-self.screen.score_capacity(self.prefs["detailed"]))
        self.scrollback=max(0,min(limit,min(self.scrollback,limit)+step));self.dirty()

    def invoke(self,row):
        action=self.menus[self.menu][row][1];self.menu=None;self.dirty()
        action()

    def keyboard(self,event):
        if event.widget not in (self.root,self.canvas):return
        key=event.keysym;low=key.lower();alt=event.state & (0x0008|0x20000)
        if alt and key=="F4":self.close();return "break"
        if self.showing_splash:self.dismiss_splash();return "break"
        if alt:
            for i,letter in enumerate("afldsoby"):
                if low==letter:self.menu=i;self.menu_row=0;self.dirty();return "break"
            return "break"
        if event.state & 4:
            if self.mode=="EPD" and low in ("z","y"):return "break"
            actions={"n":self.new_game,"o":self.open_pgn,"s":self.save_pgn,"a":self.self_play,
                     "z":lambda:self.navigate(-1),"y":lambda:self.navigate(1)}
            if low in actions:
                self.menu=None;self.dirty();actions[low]()
            return "break"
        if self.menu is not None:
            if key in ("Escape","F10"):self.menu=None
            elif key in ("Left","Right"):
                self.menu=(self.menu+(1 if key=="Right" else -1))%len(self.menus);self.menu_row=0
            elif key in ("Up","Down"):
                self.menu_row=(self.menu_row+(1 if key=="Down" else -1))%len(self.menus[self.menu])
            elif key in ("Return","KP_Enter"):self.invoke(self.menu_row)
            self.dirty();return "break"
        if self.mode=="EPD" and key in ("Left","Right","Home","End"):return "break"
        actions={"F1":self.help,"F2":self.trade,"F3":self.move_now,"F4":self.hint,"F5":lambda:self.toggle("flipped"),
                 "F6":self.analyze,"F10":self.open_actions,"F11":self.fullscreen,"space":self.pause,
                 "Left":lambda:self.navigate(-1),"Right":lambda:self.navigate(1),
                 "Home":lambda:self.navigate(-self.cursor),"End":lambda:self.navigate(len(self.moves)-self.cursor)}
        if key in actions:actions[key]();return "break"
        if key=="Escape":self.clear_input()
        elif key=="BackSpace":self.typed=self.typed[:-1];self.dirty()
        elif key in ("Return","KP_Enter") and self.typed:
            text=self.typed.strip().replace("0","O").replace("o","O")
            if self.can_enter():
                try:
                    try:move=self.board.parse_san(text)
                    except ValueError:
                        if text[0] in "kqrbn":move=self.board.parse_san(text[0].upper()+text[1:])
                        else:move=self.board.parse_uci(text.lower().replace("-","").replace("x",""))
                    if not move:raise ValueError("null move")
                    self.enter(move)
                except ValueError:self.beep("error");self.flash("Illegal move: "+self.typed)
            self.typed="";self.dirty()
        elif len(event.char)==1 and event.char in "abcdefgh12345678KQRBNPkqrbnpOox-0=+#" and len(self.typed)<12 and self.can_enter():
            self.typed+=event.char;self.dirty()
        return "break"

    def open_actions(self):
        self.menu=0;self.menu_row=0;self.dirty()

    def can_enter(self):
        return self.mode!="EPD" and not self.end_result and (self.paused or self.mode in ("Monitor","Analysis") or
                 (self.mode=="Play" and self.board.turn==self.human))

    def attempt(self,src,dst):
        options=[m for m in self.board.legal_moves if m.from_square==src and m.to_square==dst]
        if not options:self.beep("error");self.flash("Illegal move");return
        if len(options)>1:
            available=("Queen","Rook","Bishop","Knight")
            response=self.modal(lambda:fields(self.root,"Promote pawn",[("p","Promote to","combo",available)],{"p":"Queen"}))
            if not response:return
            promote=dict(zip(available,(chess.QUEEN,chess.ROOK,chess.BISHOP,chess.KNIGHT)))[response["p"]]
            options=[m for m in options if m.promotion==promote]
        self.enter(options[0])

    def allow_branch(self):
        return self.cursor==len(self.moves) or messagebox.askyesno(TITLE,"Replace the remaining moves with a new line from this position?",parent=self.root)

    def enter(self,move):
        if not self.can_enter() or not self.allow_branch():return
        if self.job:self.stop_work()
        self.clear_info();self.push(move)

    def modal(self,operation):
        prev=self.suspended;self.suspended=True;self.freeze_clock();self.stop_work()
        try:return operation()
        finally:
            self.suspended=prev;self.root.after_idle(self.schedule);self.dirty()

    def mode_set(self,mode,*,continuous=False):
        self.suite=None
        self.freeze_clock();self.stop_work();self.clear_input();self.clear_info()
        was_continuous=self.continuous_selfplay
        self.mode=mode;self.paused=False
        self.continuous_selfplay=continuous;self.next_selfplay_at=None
        if not self.recorded_result:self.update_players()
        if continuous:self.start_continuous_record()
        if continuous or was_continuous:self.autosave()
        self.schedule();self.dirty()

    def play_as(self,color):
        if not self.allow_branch():return
        self.human=color;self.mode_set("Play")

    def trade(self):self.play_as(not self.human)
    def self_play(self):
        if self.mode=="Self play" and not self.continuous_selfplay:self.monitor()
        elif self.allow_branch():self.mode_set("Self play")

    def toggle_continuous_selfplay(self):
        if self.continuous_selfplay:
            self.monitor()
        else:
            if self.end_result:
                if not self.modal(self.confirm_replace):return
                self.reset_board(chess.Board())
            elif not self.allow_branch():return
            self.mode_set("Self play",continuous=True)

    def start_continuous_record(self):
        if self.headers.get("Date","????.??.??")=="????.??.??":
            self.headers["Date"]=time.strftime("%Y.%m.%d")
        self.headers["ClassicSelfPlayStartPly"]=str(self.cursor)

    def archive_selfplay(self):
        folder=self.folder/"self-play-games"
        folder.mkdir(parents=True,exist_ok=True)
        # Legacy recovery files may contain a free-form game key. Derive a safe,
        # stable filename so recovery or a repeated completion cannot duplicate a PGN.
        name=uuid.uuid5(uuid.NAMESPACE_URL,"mcp8-classic/self-play/"+self.game_key).hex
        target=folder/(name+".pgn")
        result,reason=self.end_result
        self.headers["TerminationDetails"]=reason.removesuffix(" "+result)
        self.headers["ClassicGameId"]=name
        pgn=self.pgn().encode("utf-8")
        if not target.exists():
            temporary=None
            try:
                with tempfile.NamedTemporaryFile(dir=folder,suffix=".tmp",delete=False) as stream:
                    temporary=Path(stream.name)
                    stream.write(pgn);stream.flush();os.fsync(stream.fileno())
                try:temporary.rename(target)  # Windows refuses to replace an existing file.
                except FileExistsError:pass
            finally:
                if temporary is not None:temporary.unlink(missing_ok=True)
        if target.read_bytes()!=pgn:
            raise OSError(f"An existing game has different contents: {target}")
        self.unsaved=False

    def prepare_next_selfplay(self):
        if (not self.continuous_selfplay or self.mode!="Self play" or not self.end_result
                or self.next_selfplay_at is not None or self.paused):return
        try:self.archive_selfplay()
        except OSError as exc:
            self.paused=True;self.autosave();self.flash(f"PGN save failed: {exc}");return
        if self.learning_due:
            self.finish_learning()
            if self.learning_due:
                self.paused=True;self.flash("Book learning pending. Resume to retry.")
                self.autosave();return
        self.next_selfplay_at=time.monotonic()+1
        self.autosave()

    def monitor(self):self.mode_set("Monitor")
    def analyze(self):self.mode_set("Analysis")

    def stop_analysis(self):
        if self.suite:self.end_epd("EPD stopped. Game restored.")
        else:self.monitor()

    def pause(self):
        if self.paused:
            if self.mode in ("Play","Self play") and not self.allow_branch():return
            self.paused=False;self.schedule()
        else:
            self.freeze_clock();self.stop_work();self.paused=True
        self.dirty()

    def move_now(self):
        if self.mode=="EPD" or self.end_result or not self.ready or self.config_pending:return
        if self.job=="play":self.bridge.send("force",self.token);return
        if not self.allow_branch():return
        self.human=not self.board.turn;self.mode_set("Play")

    def hint(self):
        if self.mode=="EPD" or not self.ready or self.config_pending or not any(self.board.legal_moves):return
        if self.job=="play":self.flash("See the current line under Analysis");return
        self.stop_work();self.start_job("hint")

    def navigate(self,delta):
        if self.suite:return
        cursor=max(0,min(len(self.moves),self.cursor+delta))
        if cursor==self.cursor:return
        self.freeze_clock();self.stop_work();self.paused=True
        self.clock_history[self.cursor]=self.clocks.copy()
        self.elapsed_history[self.cursor]=self.elapsed.copy()
        while self.cursor>cursor:self.board.pop();self.cursor-=1
        while self.cursor<cursor:self.board.push(self.moves[self.cursor]);self.cursor+=1
        self.clocks=self.clock_history[self.cursor].copy();self.elapsed=self.elapsed_history[self.cursor].copy()
        self.clear_input();self.clear_info();self.scrollback=0;self.book_scroll=0;self.dirty()

    def confirm_replace(self):
        if not self.unsaved:return True
        choice=messagebox.askyesnocancel(TITLE,"Save the current game before replacing it?",parent=self.root)
        return choice is False or (choice is True and self.save_pgn())

    def new_game(self):
        if not self.modal(self.confirm_replace):return
        self.suite=None
        self.human=chess.WHITE;self.mode="Play";self.paused=False
        self.reset_board(chess.Board());self.autosave();self.schedule()

    def engine_setting(self,name,value):
        self.prefs["engine"][name]=value;self.apply_engine()

    def choose_book(self,value):
        self.prefs["engine"]["OwnBook"]=True;self.engine_setting("Book",value)

    @property
    def active_book(self):
        return self.prefs["active_book"]

    def set_active_book(self,which):
        self.prefs["active_book"]=which;self.book_scroll=0;self.save_settings();self.dirty()

    def toggle_learning(self):
        self.personal_book_dialog(lambda:self.switch_book_option("learning"))

    def position_hints(self):
        if not self.prefs["position_learning"]:return ()
        return self.experience.search_snapshot()

    def toggle_position_learning(self):
        self.freeze_clock();self.stop_work();self.toggle("position_learning")
        if self.prefs["position_learning"]:self.experience.retry(force=True)
        self.position_usage={}
        if self.ready:self.request_configuration()
        if self.experience.unavailable and self.prefs["position_learning"]:
            self.flash("Position memory unavailable - see Learned positions")
        self.dirty()

    def show_learned_positions(self):
        self.modal(lambda:position_history(self))

    def configure_position_limits(self):
        self.modal(lambda:position_limits(self,self.root))

    def position_event(self,board,move,report):
        if not self.prefs["position_learning"] or self.mode not in ("Play","Self play") or not report:return None
        sample=report.get("classic_position_sample")
        cp=sample_cp(board,move,sample)
        if cp is None:return None
        previous=self.position_trace[self.cursor-2] if self.cursor>=2 else None
        prior_cp,prior_raw=previous if previous is not None else (None,None)
        learned=self.position_outbox.record(self.experience,self.game_key,board,move,sample,prior_cp,prior_raw)
        if learned:self.last_position_learned=f"{board.fullmove_number}{'.' if board.turn else '...'}{board.san(move)}"
        return [cp,sample.get("raw_score")]

    def switch_book_option(self,name):
        self.freeze_clock();self.stop_work();self.toggle(name);self.schedule()

    def edit_book(self):
        self.personal_book_dialog(lambda:BookEditor(self).run())

    def book_warning(self):
        return ("Personal opening books and learning are unavailable in this window. "
                "The original opening book can still be used when enabled.\n\n"
                +str(self.library.path)+"\n"+self.library.unavailable)

    def personal_book_dialog(self,operation):
        was_unavailable=self.library.unavailable
        self.library.retry(force=True)
        if self.library.unavailable:
            self.modal(lambda:messagebox.showwarning("Personal opening books",self.book_warning(),parent=self.root))
            return
        if was_unavailable and self.learning_due:self.finish_learning()
        self.modal(operation)

    def entries(self,board):
        base=self.book_panel.moves(board.epd(en_passant="xfen"))
        was_unavailable=self.library.unavailable
        rows=self.library.entries(self.active_book,board,base,self.prefs["learning"],self.prefs["include_factory"])
        if was_unavailable and not self.library.unavailable and self.learning_due:self.finish_learning()
        return rows

    def book_moves(self,board=None):
        if not self.prefs["engine"]["OwnBook"] or self.mode in ("Analysis","EPD") or self.job=="hint":return []
        if self.job=="play" and self.has_search_info():return []
        return [(r.move,r.grade) for r in self.entries(self.board if board is None else board) if r.grade is not None]

    def display_move(self,board,move):
        return move_label(board,move,self.prefs["san"])

    def book_event(self,b,move,info):
        if (not info or not self.prefs["learning"] or not self.prefs["engine"]["OwnBook"] or self.library.unavailable
                or self.mode not in ("Play","Self play")):return None
        event={"book":self.active_book,"pos":book_key(b),"move":move.uci()}
        if not info.get("nodes") and str(info.get("string","")).lower().startswith("book move:"):
            return dict(event,kind="book")
        # The ordinary UCI summary merges fields from different info lines.
        # Learn only from an individual exact report for the move actually played.
        if "classic_search_sample" in info:
            info=info["classic_search_sample"] or {}
        pv=info.get("pv") or []
        if (not pv or pv[0]!=move or info.get("depth",0)<4 or info.get("upperbound")
                or info.get("lowerbound") or info.get("score") is None or not info.get("nodes")):return None
        score=info["score"].pov(b.turn).score(mate_score=10000)
        return dict(event,kind="search",score=score)

    def queue_learning(self,result):
        if (self.mode not in ("Play","Self play") or not self.prefs["learning"]
                or not self.prefs["engine"]["OwnBook"] or self.library.unavailable or self.cursor!=len(self.moves)):return
        self.learning_due=(self.active_book,result)
        self.autosave()
        self.finish_learning()

    def finish_learning(self):
        if not self.learning_due or self.library.unavailable:return
        book,result=self.learning_due
        try:
            for side in (chess.WHITE,chess.BLACK):
                proposal=lesson_for(self.book_trace,self.start,side,book)
                if proposal and self.library.record(book,self.game_key,side,result,proposal):
                    self.flash("Book updated - see Learning history")
            self.learning_due=None;self.autosave()
        except sqlite3.Error as exc:
            self.flash("Opening book write failed: "+str(exc))

    def browse_book(self):
        position=self.display_board().copy(stack=False)
        game_id,cursor=self.game_id,self.cursor
        moves=[(r.move,r.grade) for r in self.entries(position) if r.grade is not None]
        if not moves:
            messagebox.showinfo("MChess opening book","No entry for this position.",parent=self.root);return
        choice=self.select_line(moves,"MChess opening book",lambda m:f"{move_label(position,m[0],self.prefs['san'])}    grade {m[1]}",
                                auto_select_single=False,action="Play move" if self.can_enter() else None)
        if choice is None:return
        # The game and its clock continue while the player inspects this position.
        if self.game_id!=game_id or self.cursor!=cursor or self.board!=position or not self.can_enter():
            self.flash("This book move is no longer available.");return
        self.enter(choice[0])

    def player_name(self):
        value=self.modal(lambda:simpledialog.askstring("Player name","Name on the score sheet",initialvalue=self.prefs["player"],parent=self.root))
        if value and value.strip():
            self.prefs["player"]=value.strip()[:48]
            if not self.recorded_result:self.update_players()
            self.save_settings();self.dirty()

    def update_players(self):
        if self.player_roles is None:return  # Keep names from an imported game.
        if self.mode=="Self play":self.player_roles=["engine","engine"]
        elif self.mode=="Play":
            self.player_roles=["human" if color==self.human else "engine" for color in (chess.BLACK,chess.WHITE)]
        elif not self.moves:self.player_roles=["unknown","unknown"]
        names={"engine":TITLE,"human":self.prefs["player"],"unknown":"?"}
        for color,tag in ((chess.BLACK,"Black"),(chess.WHITE,"White")):
            self.headers[tag]=names[self.player_roles[color]]

    def side_name(self,color):
        defined=self.headers.get("White" if color else "Black","?")
        if defined==TITLE:return "M-CHESS 8"
        if defined not in ("?",""):return defined
        return "White" if color else "Black"

    def apply_engine(self):
        self.freeze_clock();self.stop_work();self.request_configuration()
        self.save_settings();self.dirty()

    def request_configuration(self):
        self.config_id+=1;self.config_pending=True
        self.bridge.send("configure",self.config_id,*self.settings(),self.position_hints())

    def restart_engine(self):
        self.freeze_clock();self.stop_work();self.paused=True
        self.bridge.close()
        self.ready=False;self.applied={};self.schema={};self.config_pending=False;self.failure=""
        self.bridge=EngineBridge()
        self.flash("Engine restarting. Press Space to resume.")

    def engine_dialog(self):
        if not self.schema:
            messagebox.showinfo(TITLE,self.failure or "The local Super engine is starting.",parent=self.root);return
        labels={"Threads":"Search threads","Hash":"Hash memory (MiB)","OwnBook":"Use opening book","Book":"Opening book mode",
                "Use Tablebases":"Use embedded 3 and 4 piece tables","Seed":"Book seed (−1 = automatic)",
                "Ponder":"Ponder on opponent’s time","Move Overhead":"Move overhead (ms)"}
        specs=[];defaults={}
        for key in (*labels,*(k for k in self.schema if k not in labels)):
            opt=self.schema.get(key)
            if not opt:continue
            choices=opt.var if opt.type=="combo" else (opt.min,opt.max) if opt.type=="spin" else None
            specs.append((key,labels.get(key,key),opt.type,choices));defaults[key]=opt.default
        result=self.modal(lambda:fields(self.root,"MChess Pro 8 Super options",specs,self.prefs["engine"],defaults))
        if result:self.prefs["engine"]=result;self.apply_engine()

    def level_dialog(self,mode):
        limits={"seconds":("Seconds per move",1,86400),"depth":("Plies",1,30),
                "minutes":("Minutes per side",1,1440),"increment":("Seconds added per move",0,3600),
                "period":("Moves per time control",1,200),"nodes":("Nodes per move",1,2000000000)}
        names={LEVELS[0]:["seconds"],LEVELS[1]:["depth"],LEVELS[2]:["minutes","increment"],
               LEVELS[3]:["minutes","period"],LEVELS[4]:["nodes"]}[mode]
        specs=[(k,limits[k][0],"spin",limits[k][1:]) for k in names]
        result=self.modal(lambda:fields(self.root,mode,specs,self.prefs))
        if result:
            self.freeze_clock();self.stop_work();self.prefs.update(result);self.prefs["level"]=mode
            if self.clock_visible():
                self.clocks=[60.*self.prefs["minutes"]]*2
                self.clock_history[self.cursor]=self.clocks.copy()
            self.save_settings();self.schedule();self.dirty()

    def toggle(self,key):
        self.prefs[key]=not self.prefs[key]
        if key=="san":self.refresh_labels()
        if key=="sound" and self.prefs["sound"]:self.beep("human" if self.prefs["classic_tones"] else "move")
        self.save_settings();self.dirty()

    def pick_color(self,idx):
        color=self.modal(lambda:colorchooser.askcolor(self.colors[idx],parent=self.root,title="Board square color")[1])
        if color:self.prefs["colors"][idx]=color;self.save_settings();self.dirty()

    def reset_colors(self):
        self.prefs["colors"]=list(DEFAULT_COLORS);self.save_settings();self.dirty()

    def fullscreen(self):self.root.attributes("-fullscreen",not self.root.attributes("-fullscreen"))
    def save_settings(self):
        if self.protect_settings:return
        try:write_file(self.folder/"settings.json",json.dumps(self.prefs,indent=2))
        except OSError as exc:self.flash("Settings: "+str(exc))

    def help(self):
        self.modal(lambda:messagebox.showinfo("MChess keyboard",
            "Click or drag a piece, or type e4, Nf3 or e2e4 and press Enter.\n\n"
            "F10 opens the menus. Use arrows, Enter and Escape.\n"
            "F2 trade sides     F3 move now     F4 hint     F5 reverse\n"
            "F6 analyze     F11 full screen     Space pause/resume\n"
            "Left / Right replay moves     Home / End jump\n"
            "Ctrl+A self play     Ctrl+N / O / S new / open / save\n"
            "Actions > Continuous self play saves each game and starts another.\n"
            "Scroll over the score to read earlier moves.\n\n"
            "Play uses your local Super engine. Monitor lets you enter both sides.\n"
            "To continue from a reviewed position, select Play White or Black.",parent=self.root))

    def about(self):
        self.modal(lambda:messagebox.showinfo(TITLE,
            "Classic Windows interface 1.0.2\n\nMChess Professional 8 by Marty Hirsch\nOpening book by Sandro Necchi\n"
            "Native UCI restoration by Steve Maughan\nMulticore Super by the Engine Arena project\n\n"
            "Original DOS piece artwork from the restoration’s reference screen.\nOpening names from Lichess (CC0).\n"
            "The 66 embedded table files cover original three and four piece endings. KPPK and KPKP are excluded.\n\n"
            +(self.failure or "Engine: MChess Pro 8 Super • generic Win64")
            +("\n\n"+self.book_warning() if self.library.unavailable else "")
            +("\n\n"+self.recovery_note if self.recovery_note else ""),parent=self.root))

    def pgn(self):
        # Retain the imported game's side lines and annotations; promote the played line.
        doc=self.doc
        doc.headers.update(self.headers)
        if self.player_roles is not None and doc.headers.get("Event","?")=="?":doc.headers["Event"]=TITLE
        node=doc
        for index,move in enumerate(self.moves):
            child=next((n for n in node.variations if n.move==move),None)
            if child is None:child=node.add_variation(move)
            node.promote_to_main(child);node=child
            if self.comments[index]:node.comment=self.comments[index]
        # An existing variation can be chosen again after taking back moves.
        # Its old continuation lies beyond the endpoint of the newly played line.
        node.variations.clear()
        doc.headers["Result"]=self.recorded_result[0] if self.recorded_result else "*"
        if "PlyCount" in doc.headers:doc.headers["PlyCount"]=str(len(self.moves))
        return doc.accept(chess.pgn.StringExporter(headers=True,variations=True,comments=True))+"\n"

    def save_pgn(self):
        def save():
            while True:
                name=filedialog.asksaveasfilename(parent=self.root,defaultextension=".pgn",
                    title="Save chess game",filetypes=[("Portable game notation","*.pgn")])
                if not name:return False
                path=Path(name)
                try:
                    if path.exists():
                        with path.open(encoding="utf-8-sig",errors="replace") as stream:
                            chess.pgn.read_headers(stream)
                            collection=chess.pgn.read_headers(stream) is not None
                        if collection:
                            messagebox.showwarning(TITLE,"This file contains multiple games. Choose a different filename to save this game.",parent=self.root)
                            continue
                    write_file(path,self.pgn())
                except OSError as exc:messagebox.showerror(TITLE,str(exc),parent=self.root);return False
                self.unsaved=False;self.flash("Game saved");return True
        return self.modal(save)

    def select_line(self,items,title,formatter,parent=None,*,auto_select_single=True,action="Open"):
        from tkinter import ttk
        from dialogs import modal,show
        if auto_select_single and len(items)==1:return items[0]
        parent=parent or self.root
        dlg=modal(parent,title);frame=ttk.Frame(dlg,padding=12);frame.pack()
        query=tk.StringVar();search=ttk.Entry(frame,textvariable=query,width=70);search.pack(fill="x")
        listbox=tk.Listbox(frame,width=76,height=min(17,len(items)),exportselection=False);listbox.pack(fill="both",pady=6)
        labels=[formatter(x) for x in items];visible=[];chosen=[]
        def populate(*_):
            listbox.delete(0,"end");visible.clear()
            for i,label in enumerate(labels):
                if query.get().casefold() in label.casefold():
                    visible.append(i);listbox.insert("end",label)
            if visible:listbox.selection_set(0)
        def accept(*_):
            sel=listbox.curselection()
            if sel:chosen.append(items[visible[sel[0]]]);dlg.destroy()
        populate();query.trace_add("write",populate)
        if action:
            ttk.Button(frame,text=action,command=accept).pack(side="right")
            def double_click(event):
                row=listbox.nearest(event.y)
                bounds=listbox.bbox(row) if visible else None
                if bounds and bounds[1]<=event.y<bounds[1]+bounds[3]:accept()
                return "break"
            listbox.bind("<Double-Button-1>",double_click)
        ttk.Button(frame,text="Cancel" if action else "Close",command=dlg.destroy).pack(side="right")
        def press_enter(event):
            if isinstance(event.widget,ttk.Button):event.widget.invoke()
            elif action:accept()
            return "break"
        dlg.bind("<Return>",press_enter)
        show(parent,dlg,search);return chosen[0] if chosen else None

    def load_doc(self,doc):
        board=doc.board()
        if not board.is_valid() or board.chess960 or board.uci_variant!="chess":
            raise ValueError("MChess plays standard chess. Check the starting position.")
        if doc.errors:raise ValueError(str(doc.errors[0]))
        replay=board.copy()
        for move in doc.mainline_moves():
            if move not in replay.legal_moves:raise ValueError(f"Illegal move in PGN main line: {move.uci()}")
            replay.push(move)
        result=doc.headers.get("Result","*")
        forced=replay.outcome()
        if forced and result in ("1-0","0-1","1/2-1/2") and forced.result()!=result:
            raise ValueError("The declared result conflicts with the final position.")
        self.suite=None;self.reset_board(board);self.doc=doc;self.headers=dict(doc.headers);self.player_roles=None
        for node in doc.mainline():
            m=node.move
            mover=self.board.turn
            self.labels.append((self.board.fullmove_number,self.board.turn,move_label(self.board,m,self.prefs["san"])))
            self.moves.append(m);self.comments.append(node.comment);self.book_trace.append(None);self.position_trace.append(None);self.board.push(m);self.cursor+=1
            self.openings.append(self.eco.get(self.board.epd(),self.openings[-1]))
            clock=node.clock()
            if clock is not None:self.clocks[mover]=clock
            elapsed=node.emt()
            if elapsed is not None:self.elapsed[mover]+=elapsed
            self.clock_history.append(self.clocks.copy())
            self.elapsed_history.append(self.elapsed.copy())
        self.mode="Monitor";self.paused=True;self.unsaved=False
        self.recorded_result=board_result(self.board,auto_claim=False)
        if result in ("1-0","0-1","1/2-1/2"):
            reason=doc.headers.get("TerminationDetails")
            if reason:self.recorded_result=(result,reason+" "+result)
            elif not self.recorded_result or self.recorded_result[0]!=result:
                self.recorded_result=(result,(doc.headers.get("Termination","")+" "+result).strip())
        self.dirty()

    def open_pgn(self):
        def pick():
            path=filedialog.askopenfilename(parent=self.root,title="Open game",filetypes=[("Chess games","*.pgn"),("All files","*.*")])
            if not path:return
            try:
                raw=Path(path).read_bytes()
                try:content=raw.decode("utf-8-sig")
                except UnicodeDecodeError:content=raw.decode("cp1252")
                stream=io.StringIO(content);games=[]
                while (game:=chess.pgn.read_game(stream)) is not None:games.append(game)
                if not games:raise ValueError("No PGN games found.")
                game=self.select_line(games,"Select game",lambda g:f"{g.headers.get('White','?')} vs {g.headers.get('Black','?')}   {g.headers.get('Event','')}   {g.headers.get('Result','*')}")
                if game and self.confirm_replace():self.load_doc(game);self.autosave()
            except (OSError,ValueError) as exc:messagebox.showerror("Open PGN",str(exc),parent=self.root)
        self.modal(pick)

    def load_position(self,b):
        if not b.is_valid():raise ValueError("Invalid chess position.")
        if not self.confirm_replace():return
        self.suite=None;self.mode="Monitor";self.reset_board(b);self.paused=False;self.unsaved=True
        self.detect_end();self.autosave()

    def setup(self):
        def work():
            b=setup_position(self.root,self.display_board(),self.screen,self.colors)
            if b is not None:self.load_position(b)
        self.modal(work)

    def copy_fen(self):
        self.root.clipboard_clear();self.root.clipboard_append(self.display_board().fen());self.flash("FEN copied")

    def paste_fen(self):
        def work():
            try:initial=self.root.clipboard_get().strip()
            except tk.TclError:initial=""
            value=simpledialog.askstring("Set position","FEN",initialvalue=initial if "/" in initial and len(initial)<200 else self.display_board().fen(),parent=self.root)
            if value:
                try:self.load_position(chess.Board(value.strip()))
                except ValueError as exc:messagebox.showerror("FEN",str(exc),parent=self.root)
        self.modal(work)

    def save_fen(self):
        fen=self.display_board().fen()
        path=self.modal(lambda:filedialog.asksaveasfilename(parent=self.root,defaultextension=".fen",filetypes=[("FEN position","*.fen")]))
        if path:
            try:write_file(Path(path),fen+"\n");self.flash("Position saved")
            except OSError as exc:messagebox.showerror("Save position",str(exc),parent=self.root)

    @staticmethod
    def read_positions(path):
        out=[]
        for index,s in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(),1):
            if not s.strip() or s.lstrip().startswith("#"):continue
            try:
                b=chess.Board();ops={}
                if len(s.split())==6 and s.split()[-1].isdigit():b.set_fen(s)
                else:ops=b.set_epd(s)
                if not b.is_valid():raise ValueError("Invalid position")
                for tag in ("bm","am"):
                    if tag in ops and not (isinstance(ops[tag],list) and ops[tag]
                            and all(isinstance(move,chess.Move) and move in b.legal_moves for move in ops[tag])):
                        raise ValueError(f"{tag} needs legal moves in algebraic notation, such as {tag} e4;")
            except ValueError as exc:raise ValueError(f"Line {index}: {exc}") from exc
            out.append((b,ops,str(ops.get("id",f"Position {index}"))))
        if not out:raise ValueError("No FEN or EPD positions found.")
        return out

    def open_position(self):
        def work():
            path=filedialog.askopenfilename(parent=self.root,filetypes=[("Positions","*.fen *.epd"),("All files","*.*")])
            if not path:return
            try:
                selected=self.select_line(self.read_positions(path),"Select position",lambda t:t[2]+"   "+t[0].board_fen())
                if selected:self.load_position(selected[0])
            except (ValueError,OSError) as exc:messagebox.showerror("Open position",str(exc),parent=self.root)
        self.modal(work)

    def opening_info(self):
        entry=self.eco.get(self.display_board().epd()) if self.suite else self.openings[self.cursor]
        text=f"{entry[0]}   {entry[1]}" if entry else "No classified opening yet."
        self.modal(lambda:messagebox.showinfo("Opening information",text,parent=self.root))

    def choose_opening(self):
        def work():
            choice=self.select_line(sorted(self.eco.values()),"Find an opening",lambda x:"   ".join(x[:2]))
            if choice and self.confirm_replace():
                doc=chess.pgn.Game()
                doc.headers.update({"ECO":choice[0],"Opening":choice[1]})
                node=doc
                for uci in choice[2].split():node=node.add_main_variation(chess.Move.from_uci(uci))
                self.load_doc(doc);self.unsaved=True;self.autosave()
        self.modal(work)

    def show_pv(self):
        line=self.info.get("pv",[])
        try:text=self.pv_board.variation_san(line) if self.pv_board and line else "No search line available yet."
        except ValueError:text="No legal continuation available."
        self.modal(lambda:messagebox.showinfo("Principal variation",text,parent=self.root))

    def analyze_epd(self):
        if not self.ready:return
        def pick():
            path=filedialog.askopenfilename(parent=self.root,title="Analyze all EPD positions",filetypes=[("EPD test suite","*.epd")])
            if not path:return
            try:positions=self.read_positions(path)
            except (OSError,ValueError) as exc:messagebox.showerror("EPD suite",str(exc),parent=self.root);return
            settings=fields(self.root,"EPD analysis",[("sec","Seconds per position","spin",(1,3600))],{"sec":5})
            if not settings:return
            dest=filedialog.asksaveasfilename(parent=self.root,title="Save EPD results",defaultextension=".tsv",
                                             filetypes=[("Tab separated results","*.tsv")])
            if not dest:return
            if Path(path).resolve()==Path(dest).resolve() or (Path(dest).exists() and os.path.samefile(path,dest)):
                messagebox.showerror("EPD results","Choose a results file different from the input file.",parent=self.root);return
            try:write_file(Path(dest),"Position\tBest move\tExpected\tVerdict\n")
            except OSError as exc:messagebox.showerror("EPD suite",str(exc),parent=self.root);return
            self.begin_epd(positions,settings["sec"],Path(dest))
        self.modal(pick)

    def begin_epd(self,positions,seconds,dest):
        previous=self.suite["previous"] if self.suite else self.mode
        self.freeze_clock();self.stop_work();self.clear_input();self.clear_info()
        self.continuous_selfplay=False;self.next_selfplay_at=None
        self.suite={"positions":positions,"index":0,"sec":seconds,"dest":dest,"previous":previous}
        self.mode="EPD";self.paused=False;self.root.after_idle(self.schedule);self.dirty()

    def end_epd(self,notice):
        if not self.suite:return
        self.stop_work();self.mode=self.suite["previous"];self.suite=None;self.paused=True
        self.clear_input();self.clear_info();self.flash(notice);self.dirty()

    def next_epd(self):
        suite=self.suite
        if not suite or self.paused or self.suspended or self.job:return
        if suite["index"]>=len(suite["positions"]):
            self.end_epd("EPD results saved. Game restored.");return
        self.start_epd_search()

    def start_epd_search(self):
        suite=self.suite
        if not suite or self.job=="epd":return
        self.clear_info()
        opts,_=self.settings();opts["OwnBook"]=False;self.token+=1;self.job="epd"
        self.flash(f"EPD {suite['index']+1} of {len(suite['positions'])}")
        board=self.display_board()
        if board.is_game_over(claim_draw=False):
            self.job=None;self.epd_result(None);return
        self.bridge.send("epd",self.token,board.copy(),chess.engine.Limit(time=suite["sec"]),opts,("epd",self.token),False)

    def epd_result(self,move):
        suite=self.suite
        if not suite:return
        b,ops,name=suite["positions"][suite["index"]]
        bm,am=ops.get("bm",[]),ops.get("am",[])
        verdict=("pass" if move and (not bm or move in bm) and move not in am else "miss") if bm or am else ""
        line=b.san(move) if move in b.legal_moves else "-"
        target="; ".join(label+" "+" ".join(b.san(m) for m in items)
                         for label,items in (("bm",bm),("am",am)) if items)
        try:
            with suite["dest"].open("a",encoding="utf-8",newline="") as out:
                csv.writer(out,delimiter="\t",lineterminator="\n").writerow((name,line,target,verdict))
        except OSError as exc:
            self.end_epd("EPD stopped");messagebox.showerror("EPD results",str(exc),parent=self.root);return
        suite["index"]+=1;self.root.after_idle(self.schedule)

    def autosave(self):
        if self.mode=="EPD" or self.protect_recovery:return
        try:
            data={"pgn":self.pgn(),"cursor":self.cursor,"human":self.human,"mode":self.mode,
                  "continuous_selfplay":self.continuous_selfplay,
                  "clocks":self.time_left(),"history":self.clock_history,"end":self.recorded_result,
                  "player_roles":self.player_roles,
                  "elapsed":self.elapsed_now(),"elapsed_history":self.elapsed_history,"dirty":self.unsaved,
                  "book_game":self.game_key,"book_trace":self.book_trace,"book_rng":self.book_rng,
                  "learning_due":self.learning_due,"selfplay_openings":self.recent_openings.dump(),
                  "position_trace":self.position_trace}
            write_file(self.folder/"session.json",json.dumps(data))
        except OSError as exc:self.flash("Could not save session: "+str(exc))

    def restore_session(self):
        path=self.folder/"session.json"
        try:
            data=json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data,dict) or not isinstance(data.get("pgn"),str):raise ValueError("Invalid recovery file")
            game=chess.pgn.read_game(io.StringIO(data["pgn"]))
            if game is None:raise ValueError("Missing game")
            if not valid_session(data,game):
                self.load_doc(game)
                raise ValueError("Invalid recovery metadata")
            self.load_doc(game);history=data["history"]
            if len(data.get("book_trace",[]))==len(self.moves) and isinstance(data.get("book_game"),str):
                self.game_key=data["book_game"];self.book_trace=data["book_trace"];self.book_rng=data.get("book_rng")
            scores=data.get("position_trace")
            if isinstance(scores,list) and len(scores)==len(self.moves):
                self.position_trace=[s if (isinstance(s,list) and len(s)==2 and type(s[0]) is int and abs(s[0])<=9850
                                     and (s[1] is None or type(s[1]) is int and abs(s[1])<=19700)) else None for s in scores]
            self.recent_openings.load(data.get("selfplay_openings",[]))
            if ("selfplay_openings" not in data and data.get("mode")=="Self play"
                    and self.start.fen()==chess.STARTING_FEN):
                old_line=[]
                for event in self.book_trace[:self.recent_openings.max_plies]:
                    if not event or event.get("kind")!="book":break
                    old_line.append(event["move"])
                if old_line:self.recent_openings.remember(self.game_key,old_line)
            if len(history)==len(self.moves)+1 and all(len(x)==2 for x in history):self.clock_history=history
            elapsed_hist=data.get("elapsed_history",[])
            if len(elapsed_hist)==len(self.moves)+1 and all(len(x)==2 for x in elapsed_hist):self.elapsed_history=elapsed_hist
            self.clocks=self.clock_history[-1].copy();self.elapsed=self.elapsed_history[-1].copy()
            self.navigate(int(data["cursor"])-self.cursor)
            self.clocks=data["clocks"];self.elapsed=data.get("elapsed",[0.,0.]);self.human=data["human"]
            if data.get("end"):self.recorded_result=tuple(data["end"])
            if not self.moves and not self.recorded_result:
                # Older versions could save pre-move waiting time. The initial
                # history entry retains the actual starting clock allocation.
                self.clocks=self.clock_history[0].copy()
                self.elapsed=self.elapsed_history[0].copy()
            self.mode=data["mode"] if data["mode"] in ("Play","Self play","Analysis","Monitor") else "Monitor"
            self.continuous_selfplay=self.mode=="Self play" and data.get("continuous_selfplay") is True
            if "player_roles" in data:self.player_roles=data["player_roles"]
            elif self.mode in ("Play","Self play") and all(self.headers.get(tag) in (self.prefs["player"],TITLE)
                                                           for tag in ("White","Black")):
                self.player_roles=["unknown","unknown"];self.update_players()
            self.paused=bool(self.moves or self.mode!="Play" or self.human!=chess.WHITE or self.start.fen()!=chess.STARTING_FEN)
            self.unsaved=data["dirty"]
            if data.get("learning_due") and self.recorded_result:
                self.learning_due=data["learning_due"];self.finish_learning()
        except FileNotFoundError:pass
        except (OSError,ValueError,KeyError,TypeError,IndexError,OverflowError):
            try:self.recovery_note="Original recovery file preserved at "+str(keep_unreadable(path))
            except OSError:
                self.protect_recovery=True
                self.recovery_note="Recovery data could not be backed up. Save the game as PGN before closing."
            self.paused=True;self.flash("Recovery file damaged. See Settings / About.")

    def close(self):
        if self.closed:return
        if self.suite:self.end_epd("")
        self.closed=True;self.freeze_clock();self.save_settings();self.autosave()
        self.root.after_cancel(self._timer)
        try:
            self.bridge.close();self.book_panel.close();self.library.close();self.experience.close();self.root.destroy()
        finally:self.slot.close()


def main():
    import ctypes
    import sys
    try:ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError,OSError):pass
    if sys.argv[1:2] == ["--setup-components"]:
        from component_setup import main as setup_main
        raise SystemExit(setup_main(sys.argv[2:]))
    if len(sys.argv)>1 and sys.argv[1]=="--position-learning-rehearsal":
        from rehearse_position_learning import main as rehearsal
        rehearsal(sys.argv[2:]);return
    if len(sys.argv)==3 and sys.argv[1]=="--position-capacity-rehearsal":
        from rehearse_position_capacity import run as capacity_rehearsal
        capacity_rehearsal(Path(sys.argv[2]));return
    if len(sys.argv)==3 and sys.argv[1]=="--self-test":
        from verify import run
        raise SystemExit(run(sys.argv[2]))
    root=tk.Tk()
    root.withdraw()
    try:
        bundle = bundled_component_dir()
        if bundle is None:
            from component_setup import ensure_components
            if not ensure_components(root):
                root.destroy()
                return
        elif not components_ready(bundle):
            raise ValueError("The files bundled in this application failed verification. Download a fresh copy of MChess Pro 8 Super Classic.")
        app=Classic(root)
    except (OSError, ValueError, RuntimeError) as exc:
        messagebox.showerror("MChess Pro 8 Super Classic", str(exc), parent=root)
        root.destroy()
        return
    root.deiconify()
    root.mainloop()


if __name__=="__main__":main()
