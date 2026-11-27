"""Edit variations on a separate VGA board while the playing board is paused."""
import json
import sqlite3
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import chess
from PIL import ImageTk

from dialogs import fields, modal, show
from user_book import GRADES, parse_line


class BookEditor:
    def __init__(self, app):
        self.app=app
        self.board=app.display_board().copy()
        self.dlg=modal(app.root,"MChess • Opening book editor")
        self.dlg.resizable(True,True)
        self.body=ttk.Frame(self.dlg,padding=10)
        self.body.pack(fill="both",expand=True)
        self.body.columnconfigure(1,weight=1);self.body.rowconfigure(1,weight=1)
        head=ttk.Frame(self.body);head.grid(row=0,columnspan=2,sticky="ew",pady=(0,8))
        ttk.Label(head,text="User book").pack(side="left")
        self.name=tk.StringVar()
        self.books=ttk.Combobox(head,state="readonly",width=22,textvariable=self.name)
        self.books.pack(side="left",padx=6)
        self.books.bind("<<ComboboxSelected>>",self.switch)
        ttk.Button(head,text="New book...",command=self.new_book).pack(side="left")
        ttk.Button(head,text="Game position",command=self.game_position).pack(side="right")
        ttk.Button(head,text="From start",command=self.home).pack(side="right",padx=3)
        ttk.Button(head,text="Take back",command=self.back).pack(side="right")
        self.canvas=tk.Canvas(self.body,width=282,height=282,highlightthickness=0)
        self.canvas.grid(row=1,column=0,sticky="n");self.canvas.bind("<Button-1>",self.board_click)
        listing=ttk.Frame(self.body);listing.grid(row=1,column=1,sticky="nsew",padx=(9,0))
        self.tree=ttk.Treeview(listing,columns=("move","base","learn","user","plays"),show="headings",
                               selectmode="browse",height=12)
        for key,label,width in zip(self.tree["columns"],("Move","Original","Learned","Your grade","Effective"),(68,60,60,75,65)):
            self.tree.heading(key,text=label);self.tree.column(key,width=width,minwidth=45,anchor="center")
        scroll=ttk.Scrollbar(listing,orient="vertical",command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y");self.tree.pack(fill="both",expand=True)
        self.tree.bind("<<TreeviewSelect>>",self.select)
        self.tree.bind("<Double-Button-1>",self.follow_row)
        self.tree.bind("<Return>",lambda _:self.follow())
        self.line=tk.StringVar();ttk.Label(self.body,textvariable=self.line,wraplength=620).grid(row=2,columnspan=2,sticky="w",pady=(8,2))
        bar=ttk.Frame(self.body);bar.grid(row=3,columnspan=2,sticky="w",pady=4)
        self.grade=tk.StringVar(value=GRADES[4])
        ttk.Combobox(bar,state="readonly",textvariable=self.grade,values=GRADES,width=20).pack(side="left")
        for text,cmd in (("Save grade",self.save),("Remove my edit",self.revert),("Follow move",self.follow)):
            ttk.Button(bar,text=text,command=cmd).pack(side="left",padx=(4,0))
        foot=ttk.Frame(self.body);foot.grid(row=4,columnspan=2,sticky="ew",pady=4)
        ttk.Button(foot,text="Enter variation...",command=lambda:self.teach(False)).pack(side="left")
        ttk.Button(foot,text="Add played line...",command=lambda:self.teach(True)).pack(side="left",padx=4)
        ttk.Button(foot,text="Find saved move...",command=self.find_edit).pack(side="left")
        ttk.Button(foot,text="Done",command=self.dlg.destroy).pack(side="right")
        self.note=tk.StringVar(value="Choose a legal move and give it a grade. Double click a move to explore its replies.")
        ttk.Label(self.body,textvariable=self.note,wraplength=620).grid(row=5,columnspan=2,sticky="w")
        self.selected_square=None;self.photo=None
        self.refresh_books();self.refresh()

    def run(self):
        show(self.app.root,self.dlg,self.tree)

    def refresh_books(self):
        self.names=self.app.library.books()
        self.books.configure(values=list(self.names.values()))
        self.name.set(self.names[self.app.active_book])

    def switch(self,*_):
        self.app.set_active_book(next(i for i,n in self.names.items() if n==self.name.get()))
        self.refresh()

    def new_book(self):
        name=simpledialog.askstring("New user book","Book name",parent=self.dlg)
        if not name:return
        try:
            book=self.app.library.create(name)
            self.app.set_active_book(book);self.refresh_books();self.refresh()
        except (ValueError,sqlite3.Error) as exc:
            messagebox.showerror("User book",str(exc),parent=self.dlg)

    def refresh(self,selected=None):
        self.selected_square=None
        self.paint_board()
        b=self.board
        rows=self.app.entries(b)
        known={r.move:r for r in rows}
        self.tree.delete(*self.tree.get_children())
        for move in [r.move for r in rows]+sorted((m for m in b.legal_moves if m not in known),key=b.san):
            row=known.get(move)
            values=[b.san(move)]
            values.extend("—" if v is None else v for v in
                          ((row.factory,row.learned,row.manual,row.grade) if row else (None,)*4))
            self.tree.insert("","end",iid=move.uci(),values=values)
        moves=self.tree.get_children()
        if moves:
            item=selected if selected in moves else moves[0]
            self.tree.selection_set(item);self.tree.focus(item);self.tree.see(item)
            self.select()
        self.line.set(("White" if b.turn else "Black")+" to move   "+
                      (b.root().variation_san(b.move_stack)[-88:] if b.move_stack else b.board_fen()))

    def paint_board(self):
        img=self.app.screen.diagram(self.board,self.app.colors,self.app.flipped,282,(self.selected_square,))
        self.photo=ImageTk.PhotoImage(img)
        self.canvas.delete("all");self.canvas.create_image(0,0,anchor="nw",image=self.photo)

    def board_click(self,event):
        if not (0<=event.x<282 and 0<=event.y<282):return
        f,r=(2*event.x+1)*8//564,(2*event.y+1)*8//564
        dst=chess.square(7-f if self.app.flipped else f,r if self.app.flipped else 7-r)
        candidates=[m for m in self.board.legal_moves if m.from_square==self.selected_square and m.to_square==dst]
        if candidates:
            move=candidates[0]
            if len(candidates)>1:
                variants=[self.board.san(m) for m in candidates]
                response=fields(self.dlg,"Promotion",[("m","Move","combo",variants)],{"m":variants[0]})
                if not response:return
                move=self.board.parse_san(response["m"])
            self.tree.selection_set(move.uci());self.tree.see(move.uci());self.tree.focus(move.uci())
            self.selected_square=None;self.note.set("Move selected. Save a grade or follow the move.")
        else:self.selected_square=dst if self.board.color_at(dst)==self.board.turn else None
        self.paint_board()

    def selected(self):
        values=self.tree.selection()
        return chess.Move.from_uci(values[0]) if values else None

    def select(self,*_):
        move=self.selected()
        if move:
            value=self.tree.set(move.uci(),"plays")
            self.grade.set(GRADES[int(value)] if value.isdigit() else GRADES[4])

    def save(self):
        move=self.selected()
        if move:self.commit([(self.board,move)],GRADES.index(self.grade.get()))

    def revert(self):
        move=self.selected()
        if move:self.commit([(self.board,move)],None)

    def commit(self,records,grade):
        try:self.app.library.grade_moves(self.app.active_book,records,grade)
        except (sqlite3.Error,ValueError) as exc:
            messagebox.showerror("Book edit",str(exc),parent=self.dlg);return
        self.refresh(records[0][1].uci())
        self.note.set(f"Saved in {self.name.get()}. Positions updated: {len(records)}.")
        self.app.dirty()

    def follow(self):
        move=self.selected()
        if move:self.board.push(move);self.refresh()

    def follow_row(self,event):
        item=self.tree.identify_row(event.y)
        if item and self.tree.identify_region(event.x,event.y)=="cell":
            self.tree.selection_set(item);self.follow()
        return "break"
    def back(self):
        if self.board.move_stack:self.board.pop();self.refresh()
    def home(self):
        self.board=self.board.root();self.refresh()
    def game_position(self):
        self.board=self.app.board.copy();self.refresh()

    def find_edit(self):
        edits=self.app.library.edits(self.app.active_book)
        if not edits:
            self.note.set("This book has no manually saved moves.");return
        def label(e):
            b=chess.Board(e["pos"]+" 0 1")
            return f"{'White' if b.turn else 'Black'}   {b.san(chess.Move.from_uci(e['move']))}   grade {e['grade']}   {e['pos']}"
        picked=self.app.select_line(edits,"Find saved book move",label,parent=self.dlg)
        if picked:
            self.board=chess.Board(picked["pos"]+" 0 1");self.refresh(picked["move"])

    def teach(self,played):
        team=("Both","White","Black")
        b=self.app.start if played else self.board
        initial=b.variation_san(self.app.moves[:self.app.cursor]) if played else ""
        specs=[("line","Moves","text",None),("side","Store moves for","combo",team),("grade","Grade","combo",GRADES)]
        values=fields(self.dlg,"Add played line" if played else "Enter variation",specs,
                      {"line":initial,"side":"Both","grade":self.grade.get()})
        if not values:return
        try:
            records=[(pos,m) for pos,m in parse_line(b,values["line"]) if
                     values["side"]=="Both" or pos.turn==(values["side"]=="White")]
            if not records:raise ValueError("No moves for the selected side.")
        except ValueError as exc:
            messagebox.showerror("Book variation",str(exc),parent=self.dlg);return
        self.commit(records,GRADES.index(values["grade"]))


def learning_history(app):
    dlg=modal(app.root,"Book learning • "+app.library.books()[app.active_book])
    body=ttk.Frame(dlg,padding=12);body.pack(fill="both",expand=True)
    cols=("side","move","action","scores","result","status")
    listing=ttk.Frame(body);listing.pack(fill="both",expand=True)
    tree=ttk.Treeview(listing,columns=cols,show="headings",selectmode="browse",height=12)
    for col,label,w in zip(cols,("Side","Move","Decision","Search scores (cp)","Result","Status"),(55,65,96,175,55,90)):
        tree.heading(col,text=label);tree.column(col,width=w)
    scroll=ttk.Scrollbar(listing,orient="vertical",command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right",fill="y");tree.pack(side="left",fill="both",expand=True)
    ttk.Label(body,text="Scores are measured from Super's side on its first four searched turns after leaving book.",
              wraplength=550).pack(anchor="w",pady=(7,0))
    detail=tk.StringVar()
    ttk.Label(body,textvariable=detail,wraplength=550).pack(anchor="w",pady=8)
    def refresh(select=None):
        tree.delete(*tree.get_children())
        for h in app.library.history(app.active_book):
            b=chess.Board(h["pos"]+" 0 1");san=b.san(chess.Move.from_uci(h["move"]))
            tree.insert("","end",iid=str(h["id"]),values=("White" if h["side"] else "Black",san,
                "Add to book" if h["grade"] else "Avoid in book",", ".join(f"{v:+}" for v in json.loads(h["scores"])),
                h["result"],"Enabled" if h["active"] else "Undone"),text=h["pos"])
        ids=tree.get_children()
        if ids:tree.selection_set(select if select in ids else ids[0])
        else:detail.set("Future qualifying games will appear here with the four search scores that triggered each decision.")
    def selected(*_):
        ids=tree.selection()
        if ids:detail.set("Position: "+tree.item(ids[0],"text"))
    def activate(enabled):
        ids=tree.selection()
        if ids:
            app.library.activate_lesson(app.active_book,int(ids[0]),enabled)
            refresh(ids[0]);app.dirty()
    tree.bind("<<TreeviewSelect>>",selected)
    bar=ttk.Frame(body);bar.pack(fill="x")
    ttk.Button(bar,text="Undo lesson",command=lambda:activate(False)).pack(side="left")
    ttk.Button(bar,text="Restore lesson",command=lambda:activate(True)).pack(side="left",padx=4)
    ttk.Button(bar,text="Done",command=dlg.destroy).pack(side="right")
    refresh();show(app.root,dlg,tree)
