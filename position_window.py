"""Inspect persistent learning evidence without changing the playing position."""
import re
import tkinter as tk
from tkinter import messagebox, ttk

import chess
from PIL import ImageTk

from dialogs import modal, show


def position_limits(app,parent):
    from position_learning import DEFAULT_CAPACITY_PER_COLOR, MAX_CAPACITY_PER_COLOR
    store=app.experience
    store.retry(force=True)
    stats=store.stats()
    if not stats:
        messagebox.showerror("Position memory limits",store.unavailable or "The position database is unavailable.",parent=parent)
        return False
    dlg=modal(parent,"Position memory limits")
    body=ttk.Frame(dlg,padding=(16,12));body.pack(fill="both",expand=True)
    active=tk.StringVar(value=str(stats["capacity"]))
    saved=tk.StringVar(value=str(stats["saved_capacity"]))
    initial_limits=(stats["capacity"],stats["saved_capacity"])
    error=tk.StringVar()
    ttk.Label(body,text="Active positions per side").grid(row=0,column=0,sticky="w",padx=(0,12))
    active_input=ttk.Spinbox(body,from_=1,to=MAX_CAPACITY_PER_COLOR,textvariable=active,width=14)
    active_input.grid(row=0,column=1,sticky="w")
    presets=ttk.Frame(body);presets.grid(row=1,column=1,sticky="w",pady=4)
    ttk.Button(presets,text="DOS 256",command=lambda:active.set("256")).pack(side="left")
    ttk.Button(presets,text="Default 4,096",command=lambda:active.set(str(DEFAULT_CAPACITY_PER_COLOR))).pack(side="left",padx=4)
    ttk.Label(body,text="Saved positions per side").grid(row=2,column=0,sticky="w")
    ttk.Entry(body,textvariable=saved,width=16).grid(row=2,column=1,sticky="w")
    def note(row,text):
        ttk.Label(body,text=text,wraplength=470,justify="left").grid(row=row,columnspan=2,sticky="w",pady=(6,0))
    note(3,"0 keeps all saved positions. A finite saved limit must be at least the active limit.")
    note(4,"When active memory fills, a new lesson retires the least recently learned position for that color. "
           "When saved storage fills, Classic deletes the oldest unprotected entries and their search histories. Manually disabled entries are protected.")
    note(5,f"White: {stats['white_active']:,} active of {stats['white_saved']:,} saved.   "
           f"Black: {stats['black_active']:,} active of {stats['black_saved']:,} saved.")
    note(6,f"Main database file: {stats['file_bytes']/1048576:,.2f} MiB   •   "
           f"{stats['reusable_bytes']/1048576:,.2f} MiB reusable inside the file.")
    ttk.Label(body,textvariable=error,foreground="#a12a20",wraplength=470).grid(row=7,columnspan=2,sticky="w",pady=(4,0))
    changed=False
    def save(*_):
        nonlocal changed,initial_limits
        try:
            fields=(active.get().strip(),saved.get().strip())
            if not all(re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)",v) for v in fields):raise ValueError
            a,s=(int(v.replace(",","")) for v in fields)
        except ValueError:
            error.set("Enter whole numbers for both limits.");return
        preview=store.preview_limits(a,s)
        current=preview.get("current_limits")
        if current and current!=initial_limits:
            if a==initial_limits[0]:active.set(str(current[0]))
            if s==initial_limits[1]:saved.set(str(current[1]))
            initial_limits=current
            error.set("Another window changed these limits. Review the values and choose Save again.")
            return
        if not preview["valid"]:
            error.set(preview["error"]);return
        removals=preview["prune"]
        if removals:
            text=(f"This saved limit permanently deletes {preview['prune_white']:,} White and "
                  f"{preview['prune_black']:,} Black positions and their search histories. Apply it?")
            if not messagebox.askyesno("Reduce saved positions",text,parent=dlg,default="no"):return
        if not store.set_limits(a,s,max_prune=removals,guard=preview["guard"]):
            error.set(store.limits_error or store.unavailable or "The settings changed in another window. Try Save again.")
            return
        changed=True
        if app.ready:app.request_configuration()
        dlg.destroy()
    footer=ttk.Frame(body);footer.grid(row=8,columnspan=2,sticky="e",pady=(8,0))
    ttk.Button(footer,text="Save",command=save).pack(side="left",padx=4)
    ttk.Button(footer,text="Cancel",command=dlg.destroy).pack(side="left")
    dlg.bind("<Return>",save)
    show(parent,dlg,active_input)
    return changed


def position_history(app):
    dlg=modal(app.root,"MChess • Learned positions")
    dlg.resizable(True,True)
    body=ttk.Frame(dlg,padding=10);body.pack(fill="both",expand=True)
    body.rowconfigure(1,weight=1);body.columnconfigure(1,weight=1)
    summary=tk.StringVar();details=tk.StringVar();status=tk.StringVar()
    ttk.Label(body,textvariable=summary).grid(row=0,columnspan=2,sticky="w",pady=(0,8))
    canvas=tk.Canvas(body,width=248,height=248,highlightthickness=0)
    canvas.grid(row=1,column=0,sticky="n")
    box=ttk.Frame(body);box.grid(row=1,column=1,sticky="nsew",padx=(8,0))
    columns=("side","move","depth","before","after","state")
    tree=ttk.Treeview(box,columns=columns,show="headings",height=10,selectmode="browse")
    for key,label,width in zip(columns,("Side","Move","Depth","Prior","Score","State"),(53,70,45,60,60,72)):
        tree.heading(key,text=label);tree.column(key,width=width,minwidth=40,anchor="center")
    scroll=ttk.Scrollbar(box,orient="vertical",command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right",fill="y");tree.pack(fill="both",expand=True)
    ttk.Label(body,textvariable=details,wraplength=620).grid(row=2,columnspan=2,sticky="w",pady=(8,4))
    ttk.Label(body,textvariable=status,wraplength=620).grid(row=3,columnspan=2,sticky="w")
    bar=ttk.Frame(body);bar.grid(row=4,columnspan=2,sticky="ew",pady=(8,0))
    rows={}
    page_size=128
    offset=0

    def selected():
        sel=tree.selection()
        return rows.get(sel[0]) if sel else None

    def score(cp):
        return "—" if cp is None else f"{cp/100:+.2f}"

    def paint(board,move):
        squares=(move.from_square,move.to_square) if move else ()
        canvas.photo=ImageTk.PhotoImage(app.screen.diagram(board,app.colors,app.flipped,248,squares,"#e29100"))
        canvas.delete("all");canvas.create_image(0,0,anchor="nw",image=canvas.photo)

    def update_detail(*_):
        row=selected()
        for button in (copy_button,toggle_button,evidence_button):button.configure(state="normal" if row else "disabled")
        if not row:
            paint(app.display_board(),None)
            details.set("Qualifying moves from games against Super and from self-play appear here.")
            return
        board=chess.Board(row["fen"]);move=chess.Move.from_uci(row["move"])
        paint(board,move)
        toggle_button.configure(text="Disable entry" if row["active"] else "Enable entry")
        details.set(f"{row['reason']} • {row['nodes']:,} nodes • {row['created']} UTC\n{row['fen']}")

    def refresh(keep=None):
        app.experience.retry(force=True)
        tree.delete(*tree.get_children());rows.clear()
        nonlocal offset
        stats=app.experience.stats()
        if stats:offset=min(offset, max(0,(stats["total"]-1)//page_size)*page_size)
        history=app.experience.history(limit=page_size+1,offset=offset)
        for row in history[:page_size]:
            ident=str(row["id"]);rows[ident]=row
            board=chess.Board(row["fen"]);move=chess.Move.from_uci(row["move"])
            tree.insert("","end",iid=ident,values=("White" if row["side"] else "Black",board.san(move),
                row["depth"],score(row["previous_cp"]),score(row["score"]),
                "Active" if row["active"] else (row["inactive_reason"] or "Disabled")))
        flag="on" if app.prefs["position_learning"] else "off"
        if stats:
            summary.set(f"Position learning {flag}   •   White {stats['white_active']:,} / {stats['capacity']:,} active"
                        f"   •   Black {stats['black_active']:,} / {stats['capacity']:,} active\n"
                        f"{stats['total']:,} saved positions   •   Main file {stats['file_bytes']/1048576:,.2f} MiB"
                        "   •   Scores in pawns for the side to move")
        else:summary.set("Position memory unavailable")
        prev_button.configure(state="normal" if offset else "disabled")
        next_button.configure(state="normal" if len(history)>page_size else "disabled")
        usage=app.position_usage
        if app.experience.unavailable:status.set(str(app.experience.unavailable))
        elif usage:
            saved=f" Last learned move: {app.last_position_learned}." if app.last_position_learned else ""
            status.set(f"Last search: {usage.get('root_hits',0)} root hits, {usage.get('interior_hits',0)} "
                       f"interior hits, {usage.get('verifications',0)} deeper checks.{saved}")
        else:status.set("")
        if rows:
            choice=keep if keep in rows else next(iter(rows))
            tree.selection_set(choice);tree.see(choice)
        update_detail()

    def copy():
        row=selected()
        if row:dlg.clipboard_clear();dlg.clipboard_append(row["fen"])

    def toggle():
        row=selected()
        if row:
            app.experience.set_active(row["id"],not row["active"])
            refresh(str(row["id"]))

    def page(direction):
        nonlocal offset
        offset=max(0,offset+direction*page_size);refresh()

    def limits():
        if position_limits(app,dlg):refresh()

    def evidence():
        row=selected()
        if not row:return
        sample_window=modal(dlg,"Position search history")
        frame=ttk.Frame(sample_window,padding=10);frame.pack(fill="both",expand=True)
        cols=("date","move","depth","before","score","nodes")
        ledger=ttk.Treeview(frame,columns=cols,show="headings",height=8)
        for col,label,width in zip(cols,("UTC","Move","Depth","Prior","Score","Nodes"),(135,66,45,60,60,88)):
            ledger.heading(col,text=label);ledger.column(col,width=width,anchor="center")
        pane=ttk.Scrollbar(frame,orient="vertical",command=ledger.yview)
        ledger.configure(yscrollcommand=pane.set)
        ledger.grid(row=0,column=0,sticky="nsew");pane.grid(row=0,column=1,sticky="ns")
        for entry in app.experience.evidence(row["id"]):
            b=chess.Board(entry["fen"]);m=chess.Move.from_uci(entry["move"])
            ledger.insert("","end",values=(entry["created"],b.san(m),entry["depth"],
                score(entry["previous_cp"]),score(entry["score"]),f"{entry['nodes']:,}"))
        ttk.Button(frame,text="Done",command=sample_window.destroy).grid(row=1,column=0,sticky="e",pady=(6,0))
        show(dlg,sample_window,ledger)

    copy_button=ttk.Button(bar,text="Copy FEN",command=copy);copy_button.pack(side="left")
    toggle_button=ttk.Button(bar,text="Disable entry",command=toggle);toggle_button.pack(side="left",padx=5)
    evidence_button=ttk.Button(bar,text="Search history...",command=evidence);evidence_button.pack(side="left")
    ttk.Button(bar,text="Refresh",command=refresh).pack(side="left")
    ttk.Button(bar,text="Limits...",command=limits).pack(side="left",padx=3)
    prev_button=ttk.Button(bar,text="Newer",width=6,command=lambda:page(-1));prev_button.pack(side="left")
    next_button=ttk.Button(bar,text="Older",width=6,command=lambda:page(1));next_button.pack(side="left",padx=3)
    ttk.Button(bar,text="Done",command=dlg.destroy).pack(side="right")
    tree.bind("<<TreeviewSelect>>",update_detail)
    refresh();show(app.root,dlg,tree)
