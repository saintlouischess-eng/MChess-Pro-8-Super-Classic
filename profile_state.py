"""Validate saved Windows preferences and recovery metadata before applying them."""
import copy
import math
import errno
import msvcrt
from pathlib import Path
import re
import shutil
import uuid


class SessionSlot:
    """Give each concurrently open playing window an exclusive, recoverable game slot."""
    def __init__(self,profile):
        profile=Path(profile)
        number=1
        while True:
            folder=profile if number==1 else profile/"windows"/str(number)
            folder.mkdir(parents=True,exist_ok=True)
            lock=(folder/"window.lock").open("a+b")
            try:
                lock.seek(0)
                # Byte-range locks can extend beyond the end of an empty file.
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as exc:
                lock.close()
                if exc.errno not in (errno.EACCES,errno.EAGAIN,errno.EDEADLK):raise
                number+=1
                continue
            self.lock=lock;self.folder=folder;self.number=number
            break

    def close(self):
        if not self.lock.closed:self.lock.close()



def preferences(defaults, saved, levels):
    out=copy.deepcopy(defaults)
    if not isinstance(saved,dict):return out
    limits={"seconds":(1,86400),"depth":(1,30),"minutes":(1,1440),"increment":(0,3600),
            "period":(1,200),"nodes":(1,2000000000),"active_book":(1,2**63-1)}
    for k,v in saved.items():
        if k not in defaults:continue
        if type(defaults[k]) is bool and type(v) is bool:out[k]=v
        elif k in limits and type(v) is int and limits[k][0]<=v<=limits[k][1]:out[k]=v
        elif k=="level" and v in levels:out[k]=v
        elif k=="player" and isinstance(v,str) and v.strip():out[k]=v.strip()[:48]
        elif k=="colors" and isinstance(v,list) and len(v)==2 and all(isinstance(c,str) and re.fullmatch(r"#[0-9a-fA-F]{6}",c) for c in v):out[k]=v
        elif k=="engine" and isinstance(v,dict):
            for name,default in defaults[k].items():
                val=v.get(name,default)
                if type(val) is type(default):out[k][name]=val
    return out


def valid_session(data, game):
    size=sum(1 for _ in game.mainline())
    def pair(v):
        return isinstance(v,list) and len(v)==2 and all(type(x) in (float,int) and math.isfinite(x) and x>=0 for x in v)
    def history(k,optional=False):
        if optional and k not in data:return True
        h=data.get(k)
        return isinstance(h,list) and len(h)==size+1 and all(pair(p) for p in h)
    end=data.get("end")
    roles=data.get("player_roles")
    if roles is not None and not (isinstance(roles,list) and len(roles)==2 and all(r in ("engine","human","unknown") for r in roles)):return False
    if end is not None and not (isinstance(end,list) and len(end)==2 and end[0] in ("1-0","0-1","1/2-1/2") and isinstance(end[1],str)):return False
    due=data.get("learning_due")
    if due is not None and not (isinstance(due,list) and len(due)==2 and type(due[0]) is int and end and due[1]==end[0]):return False
    if not (type(data.get("cursor")) is int and 0<=data["cursor"]<=size and
            type(data.get("human")) is bool and type(data.get("dirty")) is bool and
            data.get("mode") in ("Play","Monitor","Analysis","Self play") and pair(data.get("clocks")) and
            pair(data.get("elapsed",[0,0])) and history("history") and history("elapsed_history",True)):return False
    rng=data.get("book_rng")
    if rng is not None and not (type(rng) is int and 0<=rng<2**32):return False
    if "book_trace" in data:
        trace=data["book_trace"]
        if not isinstance(trace,list) or len(trace)!=size:return False
        if not isinstance(data.get("book_game"),str):return False
        board=game.board()
        for move,event in zip(game.mainline_moves(),trace):
            if event is not None:
                if not (isinstance(event,dict) and event.get("move")==move.uci() and event.get("pos")==board.epd()
                        and type(event.get("book")) is int and event.get("kind") in ("book","search")):return False
                if event["kind"]=="search" and type(event.get("score")) is not int:return False
            board.push(move)
    return True


def keep_unreadable(path):
    """Preserve the exact bytes before a recovered game or a new session replaces them."""
    target=Path(path).with_name(f"{Path(path).stem}-recovery-{uuid.uuid4().hex[:12]}.json")
    shutil.copyfile(path,target)
    return target
