"""Sokoban game state machine.

Pure game logic: no LLM calls, no I/O. Used by the test runner (Task 4)
to execute LLM tool calls against a Sokoban board.

Symbol mapping:
    # = wall
    _ = empty floor (underscore, not space)
    . = goal
    $ = box (not on goal)
    @ = player (not on goal)
    * = box on goal
    + = player on goal
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Iterable

# Direction vectors: U=up(-row), D=down(+row), L=left(-col), R=right(+col)
DIRECTIONS: dict[str, tuple[int, int]] = {
    "U": (-1, 0),
    "D": (1, 0),
    "L": (0, -1),
    "R": (0, 1),
}

# Symbols
WALL = "#"
FLOOR = "_"
GOAL = "."
BOX = "$"
PLAYER = "@"
BOX_ON_GOAL = "*"
PLAYER_ON_GOAL = "+"


@dataclass
class MoveResult:
    steps_executed: int
    boxes_pushed: int
    blocked_at: int | None  # 1-indexed step number where blocked, or None
    deadlock: bool = False  # True if a deadlock was detected during this move


class SokobanGame:
    """Sokoban state machine over a rectangular grid of symbols."""

    def __init__(self, grid: list[str]):
        if not grid:
            raise ValueError("grid must be non-empty")
        self._initial_grid: list[str] = list(grid)
        self._walls: set[tuple[int, int]] = set()
        self._goals: set[tuple[int, int]] = set()
        self._boxes: set[tuple[int, int]] = set()
        self._player: tuple[int, int] = (0, 0)
        self._rows: int = len(grid)
        self._cols: int = max(len(row) for row in grid) if grid else 0
        self._parse_initial()

    def _parse_initial(self) -> None:
        """Parse self._initial_grid into walls/goals/boxes/player."""
        for r, row in enumerate(self._initial_grid):
            for c, ch in enumerate(row):
                pos = (r, c)
                if ch == WALL:
                    self._walls.add(pos)
                elif ch == GOAL:
                    self._goals.add(pos)
                elif ch == BOX:
                    self._boxes.add(pos)
                elif ch == PLAYER:
                    self._player = pos
                elif ch == BOX_ON_GOAL:
                    self._boxes.add(pos)
                    self._goals.add(pos)
                elif ch == PLAYER_ON_GOAL:
                    self._player = pos
                    self._goals.add(pos)
                # FLOOR and any padding stay empty (not a wall, not a goal)

    # ------------------------------------------------------------------ render
    def render(self) -> str:
        """Board as string with \\n between rows, using #_@.$+* symbols."""
        rows: list[str] = []
        for r in range(self._rows):
            row_chars: list[str] = []
            for c in range(self._cols):
                pos = (r, c)
                if pos in self._walls:
                    row_chars.append(WALL)
                elif pos in self._boxes and pos in self._goals:
                    row_chars.append(BOX_ON_GOAL)
                elif pos in self._boxes:
                    row_chars.append(BOX)
                elif pos == self._player and pos in self._goals:
                    row_chars.append(PLAYER_ON_GOAL)
                elif pos == self._player:
                    row_chars.append(PLAYER)
                elif pos in self._goals:
                    row_chars.append(GOAL)
                else:
                    row_chars.append(FLOOR)
            rows.append("".join(row_chars))
        return "\n".join(rows)

    # ------------------------------------------------------------------ move
    def move(self, directions: str) -> MoveResult:
        """Execute a batch of moves.

        directions: UDLR string, 1-20 steps. If the whole string matches
        [UDLR]+ it is parsed char by char; otherwise it is split on
        whitespace/commas (each token must be a single UDLR char).
        """
        steps = self._parse_directions(directions)
        steps_executed = 0
        boxes_pushed = 0
        blocked_at: int | None = None
        deadlock = False

        for idx, d in enumerate(steps, start=1):
            pushed = self._step(d)
            if pushed is None:
                # blocked
                blocked_at = idx
                break
            steps_executed += 1
            if pushed:
                boxes_pushed += 1
            # Check deadlock after every step (only matters if a box moved)
            if pushed and self.is_deadlock():
                deadlock = True
                break

        return MoveResult(
            steps_executed=steps_executed,
            boxes_pushed=boxes_pushed,
            blocked_at=blocked_at,
            deadlock=deadlock,
        )

    @staticmethod
    def _parse_directions(directions: str) -> list[str]:
        """Parse a directions string into a list of single UDLR chars.

        - Empty string -> []
        - If every char is in UDLR (no separators), split char by char.
        - Otherwise split on whitespace and commas; each token must be
          a single UDLR char.
        """
        s = directions.strip()
        if not s:
            return []
        # Char-by-char when the whole string is pure UDLR
        if all(ch in DIRECTIONS for ch in s):
            return list(s)
        # Otherwise split on whitespace/commas
        tokens: list[str] = []
        for chunk in s.replace(",", " ").split():
            if chunk:
                if len(chunk) == 1 and chunk in DIRECTIONS:
                    tokens.append(chunk)
                else:
                    raise ValueError(f"invalid direction token: {chunk!r}")
        return tokens

    def _step(self, direction: str) -> bool | None:
        """Execute one step.

        Returns True if a box was pushed, False if the player moved without
        pushing a box, or None if the move was blocked.
        """
        dr, dc = DIRECTIONS[direction]
        pr, pc = self._player
        nr, nc = pr + dr, pc + dc
        target = (nr, nc)
        if target in self._walls:
            return None
        if target in self._boxes:
            # try to push the box
            br, bc = nr + dr, nc + dc
            box_dest = (br, bc)
            if box_dest in self._walls or box_dest in self._boxes:
                return None
            self._boxes.discard(target)
            self._boxes.add(box_dest)
            self._player = target
            return True
        # plain move
        self._player = target
        return False

    # ------------------------------------------------------------------ status
    def is_solved(self) -> bool:
        """All boxes on goals."""
        return self._boxes == self._goals and len(self._boxes) >= 0

    def is_deadlock(self) -> bool:
        """Simplified push-only BFS deadlock detection.

        For each box NOT on a goal, check whether it can be pushed to any
        goal, treating other boxes as fixed obstacles and assuming the
        player can always reach the required push position. If any
        non-goal box cannot reach any goal, the position is a deadlock.
        """
        if not self._boxes:
            return False
        for box in self._boxes:
            if box in self._goals:
                continue
            if not self._box_can_reach_goal(box):
                return True
        return False

    def _box_can_reach_goal(self, box: tuple[int, int]) -> bool:
        """BFS over (box_r, box_c, push_dir) states for a single box.

        Other boxes are fixed obstacles. Player reachability is assumed
        free (the player can always get to the cell it needs to push from).
        """
        other_boxes = self._boxes - {box}
        # If the box is already on a goal it's fine.
        if box in self._goals:
            return True
        start = box
        # State: (box_r, box_c). We don't actually need push_dir for the
        # reachability check because, under the free-player assumption,
        # from any box position we can attempt a push in any of the 4
        # directions; the push direction only constrains where the player
        # must stand, which we assume is always reachable. So the BFS is
        # simply over box positions.
        visited: set[tuple[int, int]] = {start}
        queue: deque[tuple[int, int]] = deque([start])
        while queue:
            br, bc = queue.popleft()
            if (br, bc) in self._goals:
                return True
            for d, (dr, dc) in DIRECTIONS.items():
                player_cell = (br - dr, bc - dc)
                dest_cell = (br + dr, bc + dc)
                if dest_cell in self._walls:
                    continue
                if dest_cell in other_boxes:
                    continue
                # dest must be in-bounds and not a wall (already checked).
                # player_cell must be walkable (not a wall, not a box).
                if player_cell in self._walls:
                    continue
                if player_cell in other_boxes:
                    continue
                if dest_cell in visited:
                    continue
                visited.add(dest_cell)
                queue.append(dest_cell)
        return False

    # ------------------------------------------------------------------ restart
    def restart(self) -> None:
        """Reset to the initial parsed state."""
        self._walls = set()
        self._goals = set()
        self._boxes = set()
        self._player = (0, 0)
        self._parse_initial()
