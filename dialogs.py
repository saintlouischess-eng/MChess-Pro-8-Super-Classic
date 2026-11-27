"""Keyboard-accessible Windows dialogs for the VGA board."""
import tkinter as tk
from tkinter import ttk, messagebox

import chess
from PIL import ImageTk


def modal(parent, title):
    dlg = tk.Toplevel(parent)
    dlg.withdraw()
    dlg.title(title)
    dlg.transient(parent)
    dlg.resizable(False, False)
    return dlg


def work_area(parent):
    """Use the work area of the parent's monitor, including its signed origin."""
    if parent.tk.call("tk","windowingsystem")=="win32":
        import ctypes
        from ctypes import wintypes
        class MonitorInfo(ctypes.Structure):
            _fields_=[("size",wintypes.DWORD),("monitor",wintypes.RECT),("work",wintypes.RECT),("flags",wintypes.DWORD)]
        user32=ctypes.windll.user32
        monitor_from=user32.MonitorFromWindow
        monitor_from.argtypes=(wintypes.HWND,wintypes.DWORD)
        monitor_from.restype=wintypes.HANDLE
        info=MonitorInfo()
        info.size=ctypes.sizeof(info)
        handle=monitor_from(parent.winfo_id(),2)
        if handle and user32.GetMonitorInfoW(wintypes.HANDLE(handle),ctypes.byref(info)):
            rect=info.work
            return rect.left,rect.top,rect.right,rect.bottom
    return 0,0,parent.winfo_screenwidth(),parent.winfo_screenheight()


def fit_dialog(parent,dlg):
    dlg.update_idletasks()
    w, h = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
    left,top,right,bottom=work_area(parent)
    dpi=parent.winfo_fpixels("1i")/96
    avail_w=max(1,right-left-round(20*dpi));avail_h=max(1,bottom-top-round(52*dpi))
    geometry=""
    if w>avail_w or h>avail_h:
        # Keep the original layout accessible on small monitors and at high DPI.
        body,=dlg.winfo_children()
        if body.winfo_manager()=="grid":body.grid_forget()
        else:body.pack_forget()
        frame=ttk.Frame(dlg)
        frame.pack(fill="both",expand=True)
        frame.rowconfigure(0,weight=1);frame.columnconfigure(0,weight=1)
        viewport=tk.Canvas(frame,highlightthickness=0,borderwidth=0,takefocus=False)
        viewport.grid(row=0,column=0,sticky="nsew")
        vertical=ttk.Scrollbar(frame,orient="vertical",command=viewport.yview)
        horizontal=ttk.Scrollbar(frame,orient="horizontal",command=viewport.xview)
        want_v=h>avail_h or (w>avail_w and h+horizontal.winfo_reqheight()>avail_h)
        want_h=w+(vertical.winfo_reqwidth() if want_v else 0)>avail_w
        if want_v:vertical.grid(row=0,column=1,sticky="ns")
        if want_h:horizontal.grid(row=1,column=0,sticky="ew")
        viewport.configure(xscrollcommand=horizontal.set,yscrollcommand=vertical.set)
        content=viewport.create_window(0,0,anchor="nw",window=body)
        def resize(event):
            vw=max(event.width,body.winfo_reqwidth());vh=max(event.height,body.winfo_reqheight())
            viewport.itemconfigure(content,width=vw,height=vh)
            viewport.configure(scrollregion=(0,0,vw,vh))
        viewport.bind("<Configure>",resize)
        def reveal(event):
            widget=event.widget
            if widget==dlg or not str(widget).startswith(str(body)+"."):return
            for axis in ("x","y"):
                horizontal_axis=axis=="x"
                first=(widget.winfo_rootx()-body.winfo_rootx() if horizontal_axis else widget.winfo_rooty()-body.winfo_rooty())
                size=widget.winfo_width() if horizontal_axis else widget.winfo_height()
                total=body.winfo_width() if horizontal_axis else body.winfo_height()
                span=viewport.winfo_width() if horizontal_axis else viewport.winfo_height()
                origin=viewport.canvasx(0) if horizontal_axis else viewport.canvasy(0)
                pos=max(0,first+size-span) if first+size>origin+span else first if first<origin else None
                if pos is not None and total>0:
                    (viewport.xview_moveto if horizontal_axis else viewport.yview_moveto)(pos/total)
        dlg.bind("<FocusIn>",reveal,add="+")
        w=min(avail_w,w+(vertical.winfo_reqwidth() if want_v else 0))
        h=min(avail_h,h+(horizontal.winfo_reqheight() if want_h else 0))
        geometry=f"{w}x{h}"
    x=max(left,min(left+avail_w-w,parent.winfo_rootx()+(parent.winfo_width()-w)//2))
    y=max(top,min(top+avail_h-h,parent.winfo_rooty()+(parent.winfo_height()-h)//2))
    dlg.geometry(f"{geometry}+{x}+{y}")


def show(parent, dlg, focus):
    fit_dialog(parent,dlg)
    dlg.deiconify()
    previous=parent.grab_current()
    dlg.grab_set()
    focus.focus_set()
    dlg.bind("<Escape>", lambda _:dlg.destroy())
    parent.wait_window(dlg)
    if previous and previous.winfo_exists():
        previous.grab_set()


def fields(parent, title, specs, values, reset=None):
    """spec = (key, label, type, choices or numeric bounds); preserve until OK."""
    dlg = modal(parent,title)
    frame = ttk.Frame(dlg,padding=(18,14))
    frame.grid()
    vars_, widgets = {}, []
    result = None
    for row,(key,label,kind,choices) in enumerate(specs):
        ttk.Label(frame,text=label).grid(row=row,column=0,sticky="w",padx=(0,20),pady=5)
        var = tk.BooleanVar(value=values[key]) if kind=="check" else tk.StringVar(value=values[key])
        if kind=="check":
            widget=ttk.Checkbutton(frame,variable=var)
        elif kind=="combo":
            widget=ttk.Combobox(frame,textvariable=var,values=choices,state="readonly",width=24)
        elif kind=="spin":
            widget=ttk.Spinbox(frame,textvariable=var,from_=choices[0],to=choices[1],width=25)
        else:
            widget=ttk.Entry(frame,textvariable=var,width=45)
        widget.grid(row=row,column=1,sticky="w",pady=3)
        vars_[key]=var
        widgets.append(widget)

    def accept(*_):
        nonlocal result
        out={}
        for key,label,kind,choices in specs:
            value=vars_[key].get()
            if kind=="spin":
                try:
                    value=int(value)
                    if not choices[0]<=value<=choices[1]:
                        raise ValueError
                except ValueError:
                    messagebox.showerror(title,f"{label} must be a whole number from {choices[0]} to {choices[1]}.",parent=dlg)
                    return
            out[key]=value
        result=out
        dlg.destroy()
    footer=ttk.Frame(frame)
    footer.grid(row=len(specs),columnspan=2,sticky="ew",pady=(15,0))
    if reset:
        def restore():
            for key,var in vars_.items():
                var.set(reset[key])
        ttk.Button(footer,text="Engine defaults",command=restore).pack(side="left",padx=3)
    ttk.Button(footer,text="Cancel",command=dlg.destroy).pack(side="right",padx=3)
    ttk.Button(footer,text="OK",command=accept).pack(side="right",padx=3)
    dlg.bind("<Return>",accept)
    show(parent,dlg,widgets[0])
    return result


def setup_position(parent, board, screen, colors):
    dlg=modal(parent,"Set up position")
    result=None
    work=board.copy(stack=False)
    frame=ttk.Frame(dlg,padding=12)
    frame.grid()
    canvas=tk.Canvas(frame,width=376,height=376,highlightthickness=0)
    canvas.grid(row=0,column=0,rowspan=9,padx=(0,14))
    piece=tk.StringVar(value="P")
    side=tk.StringVar(value="White" if work.turn else "Black")
    rights=tk.StringVar(value=work.castling_xfen())
    ep=tk.StringVar(value=chess.square_name(work.ep_square) if work.ep_square is not None else "-")
    ttk.Label(frame,text="Place a piece").grid(row=0,column=1,sticky="sw")
    picker=ttk.Frame(frame); picker.grid(row=1,column=1)
    keep=[]
    for c in (True,False):
        for i in range(1,7):
            tile=screen.atlas.crop(((i-1)*47,(0 if c else 2)*47,i*47,(1 if c else 3)*47))
            icon=ImageTk.PhotoImage(tile.resize((30,30)))
            keep.append(icon)
            ttk.Radiobutton(picker,image=icon,variable=piece,value=chess.Piece(i,c).symbol()).grid(row=int(not c),column=i-1)
    ttk.Radiobutton(frame,text="Empty square",value="-",variable=piece).grid(row=2,column=1,sticky="w")
    details=ttk.Frame(frame);details.grid(row=3,column=1,sticky="w")
    for row,(label,var) in enumerate((("Side to move",side),("Castling rights",rights),("En passant square",ep))):
        ttk.Label(details,text=label).grid(row=row,column=0,sticky="w",pady=3)
        widget=(ttk.Combobox(details,textvariable=var,values=("White","Black"),state="readonly",width=9)
                if var is side else ttk.Entry(details,textvariable=var,width=12))
        widget.grid(row=row,column=1,sticky="w")
    squares=[]
    def paint():
        canvas.delete("all");squares.clear()
        for sq in chess.SQUARES:
            f,r=chess.square_file(sq),chess.square_rank(sq)
            x,y=47*f,47*(7-r)
            dark=int((f+r)%2==0)
            canvas.create_rectangle(x,y,x+47,y+47,fill=colors[dark],outline="")
            p=work.piece_at(sq)
            if p:
                col=47*(p.piece_type-1);row=47*((0 if p.color else 2)+dark)
                photo=ImageTk.PhotoImage(screen.atlas.crop((col,row,col+47,row+47)))
                squares.append(photo);canvas.create_image(x,y,anchor="nw",image=photo)
    def place(event,empty=False):
        if not (0<=event.x<376 and 0<=event.y<376):return
        sq=chess.square(event.x//47,7-event.y//47)
        sym=piece.get()
        work.set_piece_at(sq,None if empty or sym=="-" else chess.Piece.from_symbol(sym))
        paint()
    canvas.bind("<Button-1>",place);canvas.bind("<Button-3>",lambda e:place(e,True))
    def reset(empty):
        work.clear() if empty else work.reset()
        side.set("White");rights.set("-" if empty else "KQkq");ep.set("-");paint()
    ttk.Button(frame,text="Clear board",command=lambda:reset(True)).grid(row=4,column=1,sticky="w")
    ttk.Button(frame,text="Starting position",command=lambda:reset(False)).grid(row=5,column=1,sticky="w")
    def accept():
        nonlocal result
        try:
            b=chess.Board(f"{work.board_fen()} {'w' if side.get()=='White' else 'b'} {rights.get().strip() or '-'} {ep.get().strip() or '-'} {work.halfmove_clock} {work.fullmove_number}")
            if not b.is_valid():raise ValueError("Check the kings, pawns, castling rights and side to move.")
        except ValueError as exc:
            messagebox.showerror("Set up position",str(exc),parent=dlg);return
        result=b;dlg.destroy()
    ttk.Button(frame,text="Use position",command=accept).grid(row=6,column=1,sticky="w")
    ttk.Button(frame,text="Cancel",command=dlg.destroy).grid(row=7,column=1,sticky="w")
    paint();show(parent,dlg,canvas)
    return result
