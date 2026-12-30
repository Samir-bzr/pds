from dataclasses import dataclass
from typing import Literal, Iterable
Orientation = Literal["portrait", "landscape"]
Direction = Literal["cw", "ccw"]
def normalize_rotate(deg: int) -> int: return deg % 360
def effective_size(width: float, height: float, rotate: int):
    r = normalize_rotate(rotate)
    return (height, width) if r in (90, 270) else (width, height)
def orientation_of(width: float, height: float, rotate: int) -> Orientation:
    w, h = effective_size(width, height, rotate)
    return "portrait" if h >= w else "landscape"
def delta_for_target(current: Orientation, target: Orientation, direction: Direction) -> int:
    if current == target: return 0
    if current == "portrait" and target == "landscape": return 90 if direction == "cw" else 270
    if current == "landscape" and target == "portrait": return 270 if direction == "cw" else 90
    return 0
@dataclass
class PagePlan:
    index: int; old_rotate: int; delta: int; new_rotate: int
def plan_fix_all(pages: Iterable, target: Orientation, direction: Direction):
    plan = []
    for p in pages:
        cur = orientation_of(p.width, p.height, p.rotate)
        d = delta_for_target(cur, target, direction)
        plan.append(PagePlan(p.index, normalize_rotate(p.rotate), d, normalize_rotate(p.rotate + d)))
    return plan
def plan_manual_rotate(pages: Iterable, degrees: int):
    d = normalize_rotate(degrees)
    return [PagePlan(p.index, normalize_rotate(p.rotate), d, normalize_rotate(p.rotate + d)) for p in pages]
