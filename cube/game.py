"""Cube (Rubik's Cube) game state machine.

Pure logic: no LLM calls, no I/O. Used by the test runner (Task 6)
to execute LLM tool calls against a cube state.

Ported from the JS reference engine in cube/assets/index-Gzsxayph.js,
which models the cube as a list of stickers, each with a 3D position,
a 3D face normal, and a color. A face turn rotates every sticker in
the turned layer by 90° around the face's axis. This geometric model
works identically for 2×2 and 3×3 and matches the JS behavior exactly.

State representation exposed to callers matches the brief:
    dict[str, list[str]] mapping face name (U/R/F/D/L/B) to a flat list
    of color characters, N×N per face (4 for 2×2, 9 for 3×3), ordered
    row-major per the JS projection in hl().
"""

from __future__ import annotations

from dataclasses import dataclass

# Face order used for render() and project(), matching JS `tl`.
FACES: tuple[str, ...] = ("U", "R", "F", "D", "L", "B")

# Outward normal vector per face, matching JS `rl`.
NORMALS: dict[str, tuple[int, int, int]] = {
    "U": (0, 1, 0),
    "R": (1, 0, 0),
    "F": (0, 0, 1),
    "D": (0, -1, 0),
    "L": (-1, 0, 0),
    "B": (0, 0, -1),
}

# Row direction per face (JS `ml`): primary sort, descending = top row first.
ROW_DIR: dict[str, tuple[int, int, int]] = {
    "U": (0, 0, -1),
    "R": (0, 1, 0),
    "F": (0, 1, 0),
    "D": (0, 0, 1),
    "L": (0, 1, 0),
    "B": (0, 1, 0),
}

# Column direction per face (JS `pl`): secondary sort, ascending = left col first.
COL_DIR: dict[str, tuple[int, int, int]] = {
    "U": (1, 0, 0),
    "R": (0, 0, -1),
    "F": (1, 0, 0),
    "D": (1, 0, 0),
    "L": (0, 0, 1),
    "B": (-1, 0, 0),
}

# Epsilon for matching sticker layer membership under float positions.
_EPS = 1e-9

# Extended 3×3-only moves: letter -> (axis, normal_sign, layer_type)
# normal_sign matches the face whose direction is used (+1 R/U/F, -1 L/D).
# layer_type: "middle" = stickers at position[axis]≈0; "all" = all stickers.
_EXTENDED_MOVES: dict[str, tuple[int, int, str]] = {
    "M": (0, -1, "middle"),  # same direction as L (axis 0, normal_sign -1)
    "E": (1, -1, "middle"),  # same direction as D (axis 1, normal_sign -1)
    "S": (2,  1, "middle"),  # same direction as F (axis 2, normal_sign +1)
    "x": (0,  1, "all"),     # whole cube, same direction as R
    "y": (1,  1, "all"),     # whole cube, same direction as U
    "z": (2,  1, "all"),     # whole cube, same direction as F
}


@dataclass
class MoveResult:
    """Result of applying a batch of moves."""

    moves_executed: int
    error: str | None = None  # non-None if any move token was invalid


class CubeGame:
    """Rubik's cube state machine for 2×2 or 3×3 cubes."""

    def __init__(self, size: int = 2):
        if size not in (2, 3):
            raise ValueError(f"size must be 2 or 3, got {size!r}")
        self._size = size
        self._stickers = self._make_solved(size)

    # -------------------------------------------------------------- state init
    @staticmethod
    def _make_solved(size: int) -> list[dict]:
        """Build the solved sticker list, matching JS `ol`."""
        half = (size - 1) / 2
        # `il(size)`: evenly spaced layer offsets, e.g. [-0.5, 0.5] or [-1, 0, 1].
        offsets = [i - half for i in range(size)]
        stickers: list[dict] = []
        for face, normal in NORMALS.items():
            axis = next(i for i, v in enumerate(normal) if v != 0)
            others = [i for i in range(3) if i != axis]
            for a_val in offsets:
                for b_val in offsets:
                    pos = [0.0, 0.0, 0.0]
                    pos[axis] = normal[axis] * half
                    pos[others[0]] = a_val
                    pos[others[1]] = b_val
                    stickers.append(
                        {"position": tuple(pos), "normal": normal, "color": face}
                    )
        return stickers

    # -------------------------------------------------------------- rotation
    @staticmethod
    def _rotate_vec(vec: tuple, axis: int, quarters: int) -> tuple:
        """Rotate a 3-vector around `axis` by `quarters` 90° turns.

        Mirrors JS `ll`: each quarter swaps two coordinates so that one
        quarter is a clockwise rotation as seen from the +axis side.
        `(-r[a] || 0)` in JS coerces -0 to 0; in Python -0.0 == 0.0 so the
        explicit coercion is unnecessary for equality, but we keep it to
        avoid producing -0.0 values in the stored state.
        """
        r = list(vec)
        i = (axis + 1) % 3
        a = (axis + 2) % 3
        for _ in range((quarters + 4) % 4):
            new_i = -r[a]
            if new_i == 0:  # normalize -0.0 to 0.0 / -0 to 0
                new_i = 0
            new_a = r[i]
            r[i] = new_i
            r[a] = new_a
        return tuple(r)

    @staticmethod
    def _parse_move(token: str, size: int) -> tuple[int, float, int]:
        """Parse one move token into (axis, layer, quarters), matching JS `cl`."""
        normal = NORMALS[token[0]]
        axis = next(i for i, v in enumerate(normal) if v != 0)
        if token.endswith("2"):
            mult = 2
        elif token.endswith("'"):
            mult = -1
        else:
            mult = 1
        quarters = -normal[axis] * mult
        layer = normal[axis] * ((size - 1) / 2)
        return axis, layer, quarters

    def _apply_token(self, token: str) -> None:
        axis, layer, quarters = self._parse_move(token, self._size)
        moved: list[dict] = []
        for s in self._stickers:
            pos = s["position"]
            if abs(pos[axis] - layer) < _EPS:
                moved.append(
                    {
                        "position": self._rotate_vec(pos, axis, quarters),
                        "normal": self._rotate_vec(s["normal"], axis, quarters),
                        "color": s["color"],
                    }
                )
            else:
                moved.append(s)
        self._stickers = moved

    def _apply_extended_token(self, token: str) -> None:
        """Apply an M/E/S/x/y/z token (3×3 only)."""
        base = token[0]
        if token.endswith("2"):
            mult = 2
        elif token.endswith("'"):
            mult = -1
        else:
            mult = 1
        axis, normal_sign, layer_type = _EXTENDED_MOVES[base]
        quarters = -normal_sign * mult
        moved: list[dict] = []
        for s in self._stickers:
            pos = s["position"]
            if layer_type == "all" or abs(pos[axis]) < _EPS:
                moved.append(
                    {
                        "position": self._rotate_vec(pos, axis, quarters),
                        "normal": self._rotate_vec(s["normal"], axis, quarters),
                        "color": s["color"],
                    }
                )
            else:
                moved.append(s)
        self._stickers = moved

    # -------------------------------------------------------------- projection
    def _project(self) -> dict[str, list[str]]:
        """Project stickers onto the six face grids, matching JS `hl`.

        Returns dict face -> flat list of color chars in row-major order
        (top-to-bottom rows, left-to-right columns).
        """

        def dot(v: tuple, w: tuple) -> float:
            return v[0] * w[0] + v[1] * w[1] + v[2] * w[2]

        result: dict[str, list[str]] = {}
        for face in FACES:
            normal = NORMALS[face]
            row_v = ROW_DIR[face]
            col_v = COL_DIR[face]
            face_stickers = [s for s in self._stickers if s["normal"] == normal]
            # Primary: descending row projection (top row first).
            # Secondary: ascending col projection (left column first).
            face_stickers.sort(
                key=lambda s: (-dot(s["position"], row_v), dot(s["position"], col_v))
            )
            result[face] = [s["color"] for s in face_stickers]
        return result

    @property
    def state(self) -> dict[str, list[str]]:
        """Current cube state as {face: [color chars]} per the brief."""
        return self._project()

    # -------------------------------------------------------------- public API
    def apply_scramble(self, moves: str) -> None:
        """Reset to solved, then apply a scramble sequence (no result)."""
        tokens = moves.split()
        for token in tokens:
            if not _is_valid_move(token, self._size, allow_extended=False):
                raise ValueError(f"Invalid scramble move token: {token!r}")
        self._stickers = self._make_solved(self._size)
        for token in tokens:
            self._apply_token(token)

    def apply_moves(
        self,
        moves: str,
        allow_extended: bool = False,
        max_moves: int | None = None,
    ) -> MoveResult:
        """Parse and execute space-separated moves.

        Validates all tokens before mutating state so invalid calls apply zero
        moves. Stops immediately within a batch upon reaching ``max_moves`` or
        as soon as the cube is solved.
        """
        tokens = moves.split()
        for token in tokens:
            if not _is_valid_move(token, self._size, allow_extended=allow_extended):
                if token and token[0] in _EXTENDED_MOVES:
                    err = "不支持中层/整体旋转"
                else:
                    err = f"非法动作：{token}"
                return MoveResult(moves_executed=0, error=err)

        executed = 0
        for token in tokens:
            if max_moves is not None and executed >= max_moves:
                break
            if token[0] in _EXTENDED_MOVES:
                self._apply_extended_token(token)
            else:
                self._apply_token(token)
            executed += 1
            if self.is_solved():
                break
        return MoveResult(moves_executed=executed)

    def render(self) -> str:
        """Render all six faces in the JS text format.

        2×2: one line per face: `U UU / UU`
        3×3: one line per face: `U UUU / UUU / UUU`
        Faces are emitted in order U R F D L B. Within a row, cells are
        concatenated (no spaces); rows are joined by ` / `.
        """
        faces = self._project()
        n = self._size
        lines: list[str] = []
        for face in FACES:
            cells = faces[face]
            rows = ["".join(cells[r * n : (r + 1) * n]) for r in range(n)]
            lines.append(f"{face} {' / '.join(rows)}")
        return "\n".join(lines)

    def is_solved(self) -> bool:
        """True if every face is non-empty and a uniform color.

        Matches JS `fl`. 2×2 cubes have no fixed centers, so the color on
        each face is irrelevant — only uniformity within a face matters.
        """
        faces = self._project()
        return all(bool(cells) and len(set(cells)) == 1 for cells in faces.values())


def _is_valid_move(token: str, size: int = 3, allow_extended: bool = False) -> bool:
    """True if `token` is a valid move for the given cube size."""
    if not token:
        return False
    base = token[0]
    suffix = token[1:]
    if suffix not in ("", "'", "2"):
        return False
    if base in "URFDLB":
        return True
    if allow_extended and base in "MESxyz":
        return size == 3
    return False
