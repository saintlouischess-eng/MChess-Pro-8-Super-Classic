"""Balance only native-eligible book moves in automatic games that Super plays against itself."""
from collections import Counter

import chess


class RecentOpenings:
    max_games=24
    max_plies=200  # Original MChess book probe limit.

    def __init__(self):
        self.lines={}

    def remember(self,game,moves):
        self.lines.pop(game,None)
        self.lines[game]=tuple(moves[:self.max_plies])
        if len(self.lines)>self.max_games:
            del self.lines[next(iter(self.lines))]

    def follows(self,game,prefix):
        return len(prefix)<self.max_plies and self.lines.get(game,())[:len(prefix)]==prefix

    def candidates(self,game,prefix,moves,mode):
        """Preserve forced moves and the original mode's eligibility before applying history."""
        if any(grade==7 for _,grade in moves):return moves
        minimum=1 if mode=="Variety" else 2
        if mode=="Tournament" and any(grade>=4 for _,grade in moves):minimum=4
        eligible=[(m,g) for m,g in moves if g>=minimum]
        if len(eligible)<2:return eligible
        ply=len(prefix)
        replies=[line[ply] for other,line in self.lines.items()
                 if other!=game and len(line)>ply and line[:ply]==prefix]
        if not replies:return eligible
        counts=Counter(replies)
        # Give the previous visit a different continuation. Among the remaining
        # moves prefer the least played, leaving tied choices to MChess's weights.
        fresh=[(m,g) for m,g in eligible if m.uci()!=replies[-1]]
        least=min(counts[m.uci()] for m,_ in fresh)
        return [(m,g) for m,g in fresh if counts[m.uci()]==least]

    def dump(self):
        return [[game,list(moves)] for game,moves in self.lines.items()]

    def load(self,saved):
        if not isinstance(saved,list):return
        self.lines.clear()
        for item in saved[-self.max_games:]:
            if not isinstance(item,list) or len(item)!=2:continue
            game,moves=item
            if not isinstance(game,str) or not isinstance(moves,list) or not 0<len(moves)<=self.max_plies:continue
            b=chess.Board()
            try:
                for uci in moves:
                    if not isinstance(uci,str):raise ValueError
                    move=b.parse_uci(uci)
                    if not move:raise ValueError
                    b.push(move)
            except ValueError:continue
            self.remember(game,moves)
