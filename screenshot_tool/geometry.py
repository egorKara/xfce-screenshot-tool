from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def is_empty(self) -> bool:
        return self.width <= 0 or self.height <= 0

    def intersect(self, other: "Rect") -> "Rect | None":
        x1 = max(self.x, other.x)
        y1 = max(self.y, other.y)
        x2 = min(self.right, other.right)
        y2 = min(self.bottom, other.bottom)
        if x2 <= x1 or y2 <= y1:
            return None
        return Rect(x1, y1, x2 - x1, y2 - y1)

    def relative_to(self, parent: "Rect") -> "Rect":
        return Rect(self.x - parent.x, self.y - parent.y, self.width, self.height)


def rect_from_points(x1: int, y1: int, x2: int, y2: int) -> Rect:
    left = min(x1, x2)
    top = min(y1, y2)
    return Rect(left, top, abs(x2 - x1), abs(y2 - y1))
