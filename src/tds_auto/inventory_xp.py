"""Named inventory XP progress, independent of portrait-only result tiles."""
from PIL import ImageOps
from dataclasses import dataclass
import re
from .loadout import read_selected_tower
from .observer import ink
from .resources import LocalOCR

@dataclass(frozen=True)
class TowerExperience:
    tower_name: str
    level: int
    current: int
    threshold: int


def read_inventory_experience(frame,expected_tower,ocr=None):
    reader=ocr or LocalOCR()
    if read_selected_tower(frame,reader)!=(expected_tower,'unequip'):
        return None
    # Current native inventory bar: blue level, white Exp and next threshold.
    # No OCR word repair, inferred cap/curve or portrait attribution.
    level_text=reader.read(frame.crop((1075,548,1109,589)))
    current_view=ink(frame.crop((1118,561,1185,590)))
    lines=reader.read_lines(current_view)
    current_text=lines[0][0] if len(lines)==1 else ''
    if current_text=='Exp':
        # Reuse that recognition's exact unit bounds when OCR omits the numeric
        # prefix. Read only the observed prefix; never repair or infer digits.
        x0,y0,x1,y1=lines[0][1]
        if (any(type(n) is not int for n in (x0,y0,x1,y1))
                or not 0<x0<x1<=current_view.width or not 0<=y0<y1<=current_view.height):
            return None
        current_text=reader.read(current_view.crop((0,0,x0,current_view.height)))+' Exp'
    if re.fullmatch(r'([0-9]{1,7}) Exp',current_text.strip(),flags=re.ASCII) is None:
        # After a level rollover, the shorter label meets the bar's pip edge.
        # One observed bounded view restores the exact unit, without word repair.
        current_text=reader.read(ink(frame.crop((1118,565,1195,586))))
        if re.fullmatch(r'([0-9]{1,7}) Exp',current_text.strip(),flags=re.ASCII) is None:
            return None
    texts=(level_text,current_text,reader.read(ImageOps.invert(ink(frame.crop((1480,560,1540,594))))))
    values=[]
    for text,pattern in zip(texts,(r'(?:Lv\.\s*)?([0-9]{1,2})',r'([0-9]{1,7}) Exp',r'([0-9]{1,7})')):
        match=re.fullmatch(pattern,text.strip(),flags=re.ASCII)
        if match is None:return None
        values.append(int(match.group(1)))
    level,current,threshold=values
    if level<1 or threshold<1 or current>threshold:
        return None
    return TowerExperience(expected_tower,level,current,threshold)


def experience_gain(before,after):
    """Only a same-level increase or one fully observed level rollover."""
    if (not isinstance(before,TowerExperience) or not isinstance(after,TowerExperience)
            or before.tower_name!=after.tower_name):
        return None
    for value in (before,after):
        if (not value.tower_name or any(type(n) is not int for n in (value.level,value.current,value.threshold))
                or value.level<1 or value.threshold<1 or not 0<=value.current<=value.threshold):
            return None
    if after.level==before.level and after.threshold==before.threshold:
        delta=after.current-before.current
    elif after.level==before.level+1 and before.current<before.threshold:
        delta=before.threshold-before.current+after.current
    else:
        return None
    return delta if delta>0 else None
