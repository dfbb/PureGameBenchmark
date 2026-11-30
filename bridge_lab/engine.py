"""Bridge-Lab FEM engine – supports static, damage, load-cases, mechanism, and assembly levels.

All units SI: m, N, Pa, kg.  +x right, +y up.  All joints are pinned.
Uses numpy when available and falls back to a pure-Python Gaussian elimination
solver with partial pivoting when numpy is not installed.
"""
from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field
from typing import Any

try:
    import numpy as np
except ImportError:  # pragma: no cover - optional runtime fallback
    np = None  # type: ignore[assignment]

# Small tolerance replicating JS `Iz`
_IZ = 1e-9

_NODE_ID_RE = re.compile(r"^N[1-9]\d{0,2}$")
_MEMBER_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")


# ---------------------------------------------------------------------------
# Public dataclass
# ---------------------------------------------------------------------------

@dataclass
class AnalysisResult:
    passed: bool
    valid: bool
    first_failure: dict | None  # None if passed; dict with frame/front_m/limit if failed
    cost: float
    issues: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Geometry & numeric helpers
# ---------------------------------------------------------------------------

def _is_finite_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _coord_key(x: float, y: float) -> tuple[float, float]:
    return (round(float(x), 6), round(float(y), 6))


def _dist(a: dict, b: dict) -> float:
    """Euclidean distance between two node dicts."""
    return math.hypot(b["x_m"] - a["x_m"], b["y_m"] - a["y_m"])


def _cross2(a: dict, b: dict, c: dict) -> float:
    """2D signed cross product (b-a) × (c-a). JS: Bz(a,b,c)."""
    return (b["x_m"] - a["x_m"]) * (c["y_m"] - a["y_m"]) - \
           (b["y_m"] - a["y_m"]) * (c["x_m"] - a["x_m"])


def _point_on_segment(p: dict, a: dict, b: dict) -> bool:
    """True if p lies on segment a-b (collinear and between). JS: Vz."""
    if abs(_cross2(a, b, p)) > _IZ:
        return False
    min_x, max_x = min(a["x_m"], b["x_m"]), max(a["x_m"], b["x_m"])
    min_y, max_y = min(a["y_m"], b["y_m"]), max(a["y_m"], b["y_m"])
    return min_x - _IZ <= p["x_m"] <= max_x + _IZ and \
           min_y - _IZ <= p["y_m"] <= max_y + _IZ


def _segments_strictly_cross(a1: dict, b1: dict, a2: dict, b2: dict) -> bool:
    """True if open segments (a1,b1) and (a2,b2) properly cross."""
    return (
        _cross2(a1, b1, a2) * _cross2(a1, b1, b2) < -1e-8
        and _cross2(a2, b2, a1) * _cross2(a2, b2, b1) < -1e-8
    )


def _segments_overlap_collinear(a1: dict, b1: dict, a2: dict, b2: dict) -> bool:
    """True if collinear segments share more than a single endpoint."""
    if abs(_cross2(a1, b1, a2)) > 1e-7 or abs(_cross2(a1, b1, b2)) > 1e-7:
        return False
    dx = b1["x_m"] - a1["x_m"]
    dy = b1["y_m"] - a1["y_m"]
    length_sq = dx * dx + dy * dy
    if length_sq < _IZ:
        return False
    t2a = ((a2["x_m"] - a1["x_m"]) * dx + (a2["y_m"] - a1["y_m"]) * dy) / length_sq
    t2b = ((b2["x_m"] - a1["x_m"]) * dx + (b2["y_m"] - a1["y_m"]) * dy) / length_sq
    lo, hi = min(t2a, t2b), max(t2a, t2b)
    return min(1.0, hi) - max(0.0, lo) > 1e-6


def _point_in_rect(x: float, y: float, rect: dict, inclusive: bool = True) -> bool:
    eps = _IZ if inclusive else -_IZ
    return (
        rect["minX_m"] - eps <= x <= rect["maxX_m"] + eps
        and rect["minY_m"] - eps <= y <= rect["maxY_m"] + eps
    )


def _segment_intersects_rect(a: dict, b: dict, rect: dict, strict_interior: bool = False) -> bool:
    """Liang-Barsky segment vs AABB intersection test."""
    x0, y0 = float(a["x_m"]), float(a["y_m"])
    x1, y1 = float(b["x_m"]), float(b["y_m"])
    dx, dy = x1 - x0, y1 - y0
    xmin, xmax = float(rect["minX_m"]), float(rect["maxX_m"])
    ymin, ymax = float(rect["minY_m"]), float(rect["maxY_m"])

    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, x0 - xmin),
        (dx, xmax - x0),
        (-dy, y0 - ymin),
        (dy, ymax - y0),
    ):
        if abs(p) <= _IZ:
            if q < -_IZ:
                return False
        else:
            r = q / p
            if p < 0:
                if r > t1 + _IZ:
                    return False
                if r > t0:
                    t0 = r
            else:
                if r < t0 - _IZ:
                    return False
                if r < t1:
                    t1 = r
    if strict_interior:
        if t1 - t0 <= 1e-6:
            return False
        tm = 0.5 * (t0 + t1)
        xm, ym = x0 + dx * tm, y0 + dy * tm
        return (xmin + 1e-6 < xm < xmax - 1e-6) and (ymin + 1e-6 < ym < ymax - 1e-6)
    return t0 <= t1 + _IZ


def _all_nodes(problem: dict) -> list[dict]:
    """Deck nodes + anchorNodes (if any). JS: Sz."""
    return list(problem["deckNodes"]) + list(problem.get("anchorNodes") or [])


def _rotate_local_to_world(
    x: float,
    y: float,
    angle_deg: float,
    origin_x: float = 0.0,
    direction: float = 1.0,
    pivot_x: float = 0.0,
    pivot_y: float = 0.0,
) -> tuple[float, float]:
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    rx = x - pivot_x
    ry = y - pivot_y
    lx = pivot_x + rx * ca - ry * sa
    ly = pivot_y + rx * sa + ry * ca
    return (origin_x + direction * lx, ly)


def _angle_sweep(start_deg: float, end_deg: float, step_deg: float) -> list[float]:
    """Generate angles from start_deg to end_deg inclusive at step_deg increments."""
    step = max(abs(float(step_deg)), 1e-3)
    if abs(end_deg - start_deg) <= _IZ:
        return [float(end_deg)]
    sign = 1.0 if end_deg > start_deg else -1.0
    angles: list[float] = [float(start_deg)]
    cur = float(start_deg)
    while True:
        nxt = cur + sign * step
        if (sign > 0 and nxt >= end_deg - _IZ) or (sign < 0 and nxt <= end_deg + _IZ):
            if abs(angles[-1] - end_deg) > _IZ:
                angles.append(float(end_deg))
            break
        angles.append(round(nxt, 6))
        cur = nxt
    return angles


# ---------------------------------------------------------------------------
# Linear solver (numpy with pure-Python partial-pivoting Gaussian fallback)
# ---------------------------------------------------------------------------

def _solve_linear_system(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    n = len(rhs)
    if n == 0:
        return []
    if np is not None:
        a = np.asarray(matrix, dtype=float)
        b = np.asarray(rhs, dtype=float)
        try:
            sol = np.linalg.solve(a, b)
        except np.linalg.LinAlgError as exc:
            raise RuntimeError("结构几何可变或刚度矩阵奇异，无法求解。") from exc
        if not np.all(np.isfinite(sol)):
            raise RuntimeError("线性求解得到非有限位移，结构失稳。")
        return [float(v) for v in sol]

    # Pure-Python Gaussian elimination with partial pivoting
    a = [row[:] for row in matrix]
    b = list(rhs)
    max_diag = max((abs(a[i][i]) for i in range(n)), default=1.0)
    piv_tol = max(1e-12 * max_diag, 1e-18)

    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(a[r][col]))
        pivot_val = a[pivot_row][col]
        if not math.isfinite(pivot_val) or abs(pivot_val) <= piv_tol:
            raise RuntimeError("结构几何可变或刚度矩阵奇异，无法求解。")
        if pivot_row != col:
            a[col], a[pivot_row] = a[pivot_row], a[col]
            b[col], b[pivot_row] = b[pivot_row], b[col]
        piv = a[col][col]
        for r in range(col + 1, n):
            factor = a[r][col] / piv
            if factor == 0.0:
                continue
            a[r][col] = 0.0
            row_c = a[col]
            row_r = a[r]
            for c in range(col + 1, n):
                row_r[c] -= factor * row_c[c]
            b[r] -= factor * b[col]

    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = b[i]
        row_i = a[i]
        for j in range(i + 1, n):
            s -= row_i[j] * x[j]
        val = s / row_i[i]
        if not math.isfinite(val):
            raise RuntimeError("线性求解得到非有限位移，结构失稳。")
        x[i] = val
    return x


# ---------------------------------------------------------------------------
# validate_design  (JS: Uz + noBuildZones + mechanism + assembly)
# ---------------------------------------------------------------------------

def _validate_mechanism(
    design: dict,
    problem: dict,
    node_map: dict[str, dict],
    all_members: list[dict],
) -> tuple[list[str], float, float]:
    """Validate mechanism design and return (issues, actuator_cost, max_length_m)."""
    mech_spec = problem.get("mechanism")
    if not mech_spec:
        return [], 0.0, 0.0

    issues: list[str] = []
    anchor_id = mech_spec["actuatorAnchor"]
    pivot_id = mech_spec["pivot"]

    # Ordinary added members may not connect to the actuator anchor.
    for m in design.get("members") or []:
        if anchor_id in (m["a"], m["b"]):
            issues.append(f"普通新增杆件不允许连接液压锚点 {anchor_id}: {m['id']}")

    raw_mech = design.get("mechanism")
    if not isinstance(raw_mech, dict):
        issues.append("本题要求提交 mechanism（含 actuator_node 与 open_deg）。")
        return issues, 0.0, 0.0

    act_node = raw_mech.get("actuator_node")
    open_deg = raw_mech.get("open_deg")
    if not isinstance(act_node, str) or act_node not in node_map:
        issues.append(f"mechanism.actuator_node 无效或不存在: {act_node!r}")
    elif act_node in (anchor_id, pivot_id):
        issues.append(f"mechanism.actuator_node 不能为铰点 {pivot_id} 或锚点 {anchor_id}。")

    if not _is_finite_number(open_deg) or abs(open_deg - round(open_deg)) > _IZ:
        issues.append("mechanism.open_deg 必须为整数角度。")
    else:
        min_a = mech_spec.get("minAngle_deg", 0)
        max_a = mech_spec.get("maxAngle_deg", 80)
        if open_deg < min_a - _IZ or open_deg > max_a + _IZ:
            issues.append(f"mechanism.open_deg={open_deg} 超出允许范围 [{min_a}, {max_a}]。")

    if issues:
        return issues, 0.0, 0.0

    pivot = node_map[pivot_id]
    anchor = node_map[anchor_id]
    target = node_map[act_node]
    step_deg = mech_spec.get("angleStep_deg", 1)
    angles = _angle_sweep(0.0, float(open_deg), step_deg)

    lengths: list[float] = []
    min_len_lim = float(mech_spec.get("minLength_m", 0.0))
    max_len_lim = float(mech_spec.get("maxLength_m", float("inf")))
    max_stroke = float(mech_spec.get("maxStroke_m", float("inf")))

    for ang in angles:
        tx, ty = _rotate_local_to_world(
            target["x_m"], target["y_m"], ang,
            pivot_x=pivot["x_m"], pivot_y=pivot["y_m"],
        )
        cur_len = math.hypot(tx - anchor["x_m"], ty - anchor["y_m"])
        lengths.append(cur_len)
        if cur_len < min_len_lim - _IZ or cur_len > max_len_lim + _IZ:
            issues.append(
                f"角度 {ang:g}° 时液压杆长度 {cur_len:.3f} m 超出限值 [{min_len_lim}, {max_len_lim}] m。"
            )
            break

        # Cylinder interference check against members and third nodes at this pose
        rot_nodes: dict[str, dict] = {}
        for nid, nd in node_map.items():
            if nid == anchor_id:
                rot_nodes[nid] = {"id": nid, "x_m": nd["x_m"], "y_m": nd["y_m"]}
            else:
                rx, ry = _rotate_local_to_world(
                    nd["x_m"], nd["y_m"], ang,
                    pivot_x=pivot["x_m"], pivot_y=pivot["y_m"],
                )
                rot_nodes[nid] = {"id": nid, "x_m": rx, "y_m": ry}

        p_anc = rot_nodes[anchor_id]
        p_act = rot_nodes[act_node]
        for nid, nd in rot_nodes.items():
            if nid in (anchor_id, act_node):
                continue
            if _point_on_segment(nd, p_anc, p_act):
                issues.append(f"角度 {ang:g}° 时液压杆穿过节点 {nid}。")
                break
        if issues:
            break
        for m in all_members:
            if anchor_id in (m["a"], m["b"]) or act_node in (m["a"], m["b"]):
                if _segments_overlap_collinear(p_anc, p_act, rot_nodes[m["a"]], rot_nodes[m["b"]]):
                    issues.append(f"角度 {ang:g}° 时液压杆与杆件 {m['id']} 重叠。")
                    break
                continue
            if _segments_strictly_cross(p_anc, p_act, rot_nodes[m["a"]], rot_nodes[m["b"]]):
                issues.append(f"角度 {ang:g}° 时液压杆与杆件 {m['id']} 相交干涉。")
                break
        if issues:
            break

    if not issues and lengths:
        stroke = max(lengths) - min(lengths)
        if stroke > max_stroke + _IZ:
            issues.append(f"液压杆行程 {stroke:.3f} m 超过上限 {max_stroke} m。")

    if issues:
        return issues, 0.0, 0.0

    max_len = max(lengths) if lengths else 0.0
    act_profile = problem["profiles"][mech_spec["actuatorProfile"]]
    act_cost = float(mech_spec.get("actuatorBaseCost", 0.0)) + max_len * float(act_profile["price_per_m"])
    return [], act_cost, max_len


def _validate_single_design(
    design: dict,
    problem: dict,
    check_budget: bool = True,
) -> dict:
    """Validate a single-structure design (with optional noBuildZones and mechanism)."""
    issues: list[str] = []

    if not isinstance(design, dict) or \
       not isinstance(design.get("nodes"), list) or \
       not isinstance(design.get("members"), list):
        return {"issues": ["设计必须仅包含 nodes 与 members 两个数组。"], "cost": None}

    if len(design["nodes"]) > problem["maxNodes"] or \
       len(design["members"]) > problem["maxMembers"]:
        return {"issues": ["节点或杆件数量超过题设上限。"], "cost": None}

    base_nodes = _all_nodes(problem)
    node_map: dict[str, dict] = {n["id"]: n for n in base_nodes}
    seen_coords: set[tuple[float, float]] = {
        _coord_key(n["x_m"], n["y_m"]) for n in base_nodes
    }
    no_build_zones = problem.get("noBuildZones") or []

    # Validate added nodes
    for raw in design["nodes"]:
        if not isinstance(raw, dict) or \
           not isinstance(raw.get("id"), str) or \
           not _is_finite_number(raw.get("x_m")) or \
           not _is_finite_number(raw.get("y_m")) or \
           not _NODE_ID_RE.match(raw["id"]):
            issues.append("新增节点须使用 N1 至 N999 编号及有限数值 x_m、y_m。")
            continue
        n = raw
        if n["id"] in node_map:
            issues.append(f"节点编号重复: {n['id']}")
        bb = problem["buildBounds"]
        if n["x_m"] < bb["minX_m"] - _IZ or n["x_m"] > bb["maxX_m"] + _IZ or \
           n["y_m"] < bb["minY_m"] - _IZ or n["y_m"] > bb["maxY_m"] + _IZ:
            issues.append(f"新增节点越过施工区域: {n['id']}")
        g = problem["grid_m"]
        if abs(n["x_m"] / g - round(n["x_m"] / g)) > _IZ or \
           abs(n["y_m"] / g - round(n["y_m"] / g)) > _IZ:
            issues.append(f"坐标必须落在 {g} m 网格: {n['id']}")
        ck = _coord_key(n["x_m"], n["y_m"])
        if ck in seen_coords:
            issues.append(f"两个节点不能重合: {n['id']}")
        for zone in no_build_zones:
            if _point_in_rect(n["x_m"], n["y_m"], zone, inclusive=True):
                issues.append(f"新增节点进入禁建区 {zone.get('id', '')}: {n['id']}")
                break
        seen_coords.add(ck)
        node_map[n["id"]] = n

    if issues:
        return {"issues": issues, "cost": None}

    # Build member list (fixed + design)
    all_members = list(problem["fixedMembers"])
    seen_member_ids: set[str] = {m["id"] for m in all_members}
    seen_member_pairs: set[str] = {",".join(sorted([m["a"], m["b"]])) for m in all_members}
    build_profiles: set[str] = set(problem["buildProfiles"])

    for raw in design["members"]:
        if not isinstance(raw, dict) or \
           not isinstance(raw.get("id"), str) or \
           not isinstance(raw.get("a"), str) or \
           not isinstance(raw.get("b"), str) or \
           not isinstance(raw.get("profile"), str) or \
           not _MEMBER_ID_RE.match(raw["id"]):
            issues.append("杆件须仅含 id、a、b、profile，编号最多 32 个字母数字或下划线。")
            continue
        m = raw
        if m["id"] in seen_member_ids:
            issues.append(f"杆件编号重复或覆盖固定弦杆: {m['id']}")
        seen_member_ids.add(m["id"])
        if m["profile"] not in build_profiles:
            issues.append(f"新增杆件只能选择 {' 或 '.join(sorted(build_profiles))}: {m['id']}")
        na, nb = node_map.get(m["a"]), node_map.get(m["b"])
        if na is None or nb is None:
            issues.append(f"杆件引用了不存在的节点: {m['id']}")
            continue
        length = _dist(na, nb)
        if length < _IZ:
            issues.append(f"杆件两端必须不同: {m['id']}")
        if length > problem["maxMemberLength_m"] + _IZ:
            issues.append(f"杆件长度超过 {problem['maxMemberLength_m']} m: {m['id']}")
        pair = ",".join(sorted([m["a"], m["b"]]))
        if pair in seen_member_pairs:
            issues.append(f"同一对节点只能连接一根杆件: {m['id']}")
        seen_member_pairs.add(pair)
        for zone in no_build_zones:
            if _segment_intersects_rect(na, nb, zone, strict_interior=True):
                issues.append(f"新增杆件穿过禁建区 {zone.get('id', '')}: {m['id']}")
                break
        all_members.append(m)

    if issues:
        return {"issues": issues, "cost": None}

    # Profile material limits
    for profile_id, limit_m in (problem.get("profileLimits_m") or {}).items():
        total = sum(
            _dist(node_map[m["a"]], node_map[m["b"]])
            for m in design["members"]
            if m["profile"] == profile_id
        )
        if total > limit_m + _IZ:
            issues.append(f"{profile_id} 新增杆件用长 {total:.3f} m，超过配额 {limit_m} m")

    # Node-on-member check
    for m in all_members:
        for n in node_map.values():
            if n["id"] in (m["a"], m["b"]):
                continue
            if _point_on_segment(n, node_map[m["a"]], node_map[m["b"]]):
                issues.append(f"杆件穿过未作为端点连接的节点: {m['id']}, {n['id']}")

    # Crossing members check (no shared endpoint)
    for i, mi in enumerate(all_members):
        for mj in all_members[i + 1:]:
            shared = {mi["a"], mi["b"]} & {mj["a"], mj["b"]}
            if shared:
                continue
            ai, bi = node_map[mi["a"]], node_map[mi["b"]]
            aj, bj = node_map[mj["a"]], node_map[mj["b"]]
            if _segments_strictly_cross(ai, bi, aj, bj):
                issues.append(f"杆件在没有公共节点的位置相交: {mi['id']}, {mj['id']}")

    if issues:
        return {"issues": issues, "cost": None}

    # Connectivity BFS from first deck node
    adj: dict[str, list[str]] = {nid: [] for nid in node_map}
    for m in all_members:
        adj[m["a"]].append(m["b"])
        adj[m["b"]].append(m["a"])
    start = problem["deckNodes"][0]["id"]
    reachable: set[str] = set()
    queue = [start]
    while queue:
        nid = queue.pop()
        if nid in reachable:
            continue
        reachable.add(nid)
        queue.extend(adj.get(nid, []))

    anchor_ids = {n["id"] for n in (problem.get("anchorNodes") or [])}
    base_ids = {n["id"] for n in base_nodes}
    for n in node_map.values():
        if n["id"] not in reachable and n["id"] not in anchor_ids:
            issues.append(f"节点未接入承重结构: {n['id']}")
        if n["id"] not in base_ids:
            neighbors = adj.get(n["id"], [])
            if len(neighbors) < 3 or not any(
                abs(_cross2(n, node_map[neighbors[0]], node_map[nb])) > _IZ
                for nb in neighbors
            ):
                issues.append(f"新增节点至少需要三根杆件，且不能全部共线: {n['id']}")

    if issues:
        return {"issues": issues, "cost": None}

    mech_issues, act_cost, act_max_len = _validate_mechanism(
        design, problem, node_map, all_members
    )
    if mech_issues:
        return {"issues": mech_issues, "cost": None}

    # Cost calculation
    cost = (
        problem["span_m"] * problem["deck"]["price_per_m"]
        + sum(
            _dist(node_map[m["a"]], node_map[m["b"]]) * problem["profiles"][m["profile"]]["price_per_m"]
            for m in all_members
        )
        + act_cost
    )

    if check_budget and cost > problem["budget"] + _IZ:
        issues.append("总成本超过公开预算。")
        return {"issues": issues, "cost": cost}

    return {
        "design": copy.deepcopy(design),
        "issues": [],
        "cost": float(cost),
        "actuator_max_length_m": act_max_len,
    }


def validate_design(design: dict, problem: dict) -> dict:
    """Validate geometry and schema (single bridge or twin-leaf assembly)."""
    adv = problem.get("advanced") or {}
    if adv.get("kind") == "assembly":
        return _validate_assembly_design(design, problem)
    return _validate_single_design(design, problem, check_budget=True)


def _validate_assembly_design(design: dict, problem: dict) -> dict:
    """Validate a twin-leaf assembly submission."""
    issues: list[str] = []
    if not isinstance(design, dict):
        return {"issues": ["设计必须为对象。"], "cost": None}

    if design.get("nodes") != [] or design.get("members") != []:
        issues.append("双叶题根节点的 nodes 与 members 必须为空数组 []。")

    asm = design.get("assembly")
    if not isinstance(asm, dict):
        issues.append("双叶题必须提供 assembly 字段（含 left、right、stages）。")
        return {"issues": issues, "cost": None}

    adv = problem["advanced"]
    leaves_spec = {lf["id"]: lf for lf in adv.get("leaves", [])}
    if "left" not in leaves_spec or "right" not in leaves_spec:
        return {"issues": ["题面缺少 left/right 桥叶定义。"], "cost": None}

    leaf_vals: dict[str, dict] = {}
    total_cost = 0.0
    for side in ("left", "right"):
        sub_design = asm.get(side)
        if not isinstance(sub_design, dict):
            issues.append(f"assembly.{side} 缺失或格式无效。")
            continue
        val = _validate_single_design(sub_design, leaves_spec[side]["problem"], check_budget=False)
        if not val.get("design"):
            issues.extend([f"[{side}] {msg}" for msg in val["issues"]])
        else:
            leaf_vals[side] = val
            total_cost += val["cost"]

    if issues:
        return {"issues": issues, "cost": None}

    # Validate stages
    stages = asm.get("stages")
    max_stages = adv.get("maxStages", 10)
    if not isinstance(stages, list) or not (1 <= len(stages) <= max_stages):
        issues.append(f"assembly.stages 必须为长度 1..{max_stages} 的数组。")
        return {"issues": issues, "cost": None}

    task = adv.get("task", "")
    expected_actions: list[str] | None = None
    if task == "drawbridge":
        expected_actions = ["ship", "cross"]
    elif task == "three-docks":
        expected_actions = ["transfer", "deliver", "transfer", "deliver", "transfer", "deliver", "reset"]

    left_open = float(asm["left"]["mechanism"]["open_deg"])
    right_open = float(asm["right"]["mechanism"]["open_deg"])

    parsed_actions: list[str] = []
    for idx, st in enumerate(stages):
        if not isinstance(st, dict):
            issues.append(f"stage[{idx}] 格式无效。")
            continue
        angles = st.get("angles_deg")
        order = st.get("order")
        action = st.get("action")
        if (
            not isinstance(angles, list)
            or len(angles) != 2
            or not _is_finite_number(angles[0])
            or not _is_finite_number(angles[1])
        ):
            issues.append(f"stage[{idx}].angles_deg 必须为两个数值 [left_deg, right_deg]。")
            continue
        if not (0 - _IZ <= angles[0] <= left_open + _IZ):
            issues.append(f"stage[{idx}] 左叶角度 {angles[0]} 超出包络 [0, {left_open}]。")
        if not (0 - _IZ <= angles[1] <= right_open + _IZ):
            issues.append(f"stage[{idx}] 右叶角度 {angles[1]} 超出包络 [0, {right_open}]。")
        if not isinstance(order, list) or sorted(order) != ["left", "right"]:
            issues.append(f"stage[{idx}].order 必须为 ['left', 'right'] 的排列。")
        if not isinstance(action, str):
            issues.append(f"stage[{idx}].action 缺失。")
        else:
            parsed_actions.append(action)

    if expected_actions is not None and parsed_actions != expected_actions:
        issues.append(f"stages 动作序列必须为 {expected_actions}，当前为 {parsed_actions}。")

    if issues:
        return {"issues": issues, "cost": None}

    if total_cost > problem["budget"] + _IZ:
        return {"issues": ["总成本超过公开预算。"], "cost": float(total_cost)}

    return {
        "design": copy.deepcopy(design),
        "issues": [],
        "cost": float(total_cost),
        "leaf_validations": leaf_vals,
    }


# ---------------------------------------------------------------------------
# build_solver  (JS: Kz)
# ---------------------------------------------------------------------------

def build_solver(nodes: list[dict], members: list[dict],
                 profiles: dict, supports: list[dict]):
    """Assemble global stiffness matrix K (2n×2n).

    Returns a function ``solve(f_full) -> dict`` with keys:
      u:         full displacement vector
      axial:     axial force per member (+tension)
      reactions: list of {id, fx_N, fy_N} at support nodes
      residual:  relative residual
      equilibriumError: max force/moment imbalance
    """
    idx = {n["id"]: i for i, n in enumerate(nodes)}
    n = len(nodes)
    size = 2 * n
    K: list[list[float]] = [[0.0] * size for _ in range(size)]
    member_info = []
    for m in members:
        ia, ib = idx[m["a"]], idx[m["b"]]
        a, b = nodes[ia], nodes[ib]
        l = _dist(a, b)
        if l < _IZ:
            raise RuntimeError(f"存在零长度杆件: {m['id']}")
        ux = (b["x_m"] - a["x_m"]) / l
        uy = (b["y_m"] - a["y_m"]) / l
        vec = (-ux, -uy, ux, uy)
        dofs = (2 * ia, 2 * ia + 1, 2 * ib, 2 * ib + 1)
        prof = profiles[m["profile"]]
        k = prof["E_Pa"] * prof["A_m2"] / l
        for r in range(4):
            dr = dofs[r]
            kr = k * vec[r]
            row_dr = K[dr]
            for c in range(4):
                row_dr[dofs[c]] += kr * vec[c]
        member_info.append({"dofs": dofs, "vec": vec, "k": k})

    # Constrained DOFs
    constrained: set[int] = set()
    for s in supports:
        if s["node"] not in idx:
            continue
        si = idx[s["node"]]
        if s.get("x"):
            constrained.add(2 * si)
        if s.get("y"):
            constrained.add(2 * si + 1)

    free_dofs = [i for i in range(size) if i not in constrained]

    # Check diagonal stiffness of free DOFs is positive (non-mechanism)
    K_free = [[K[r][c] for c in free_dofs] for r in free_dofs]
    for i in range(len(free_dofs)):
        diag_val = K_free[i][i]
        if not math.isfinite(diag_val) or diag_val <= 0.0:
            raise RuntimeError("结构存在没有刚度的自由方向。")
        for v in K_free[i]:
            if not math.isfinite(v):
                raise RuntimeError("结构刚度矩阵包含非有限数值。")

    def solve(f_full_in: list[float]) -> dict:
        f_full = [float(v) for v in f_full_in]
        f_free = [f_full[i] for i in free_dofs]
        u_free = _solve_linear_system(K_free, f_free)
        u = [0.0] * size
        for i, dof in enumerate(free_dofs):
            u[dof] = u_free[i]

        # Residual check: K @ u - f_full
        residual_vec = [
            sum(K[r][c] * u[c] for c in range(size)) - f_full[r]
            for r in range(size)
        ]
        f_norm = max(1.0, max((abs(v) for v in f_full), default=0.0))
        residual = max((abs(residual_vec[dof]) for dof in free_dofs), default=0.0) / f_norm
        if not math.isfinite(residual) or residual > 1e-7:
            raise RuntimeError("线性求解残差超过阈值，无法可靠验算。")

        # Axial force per member (+tension)
        axial = [
            mi["k"] * sum(mi["vec"][j] * u[mi["dofs"][j]] for j in range(4))
            for mi in member_info
        ]

        # Reactions at constrained DOFs
        reactions = []
        for i, node in enumerate(nodes):
            fx = float(residual_vec[2 * i]) if (2 * i) in constrained else 0.0
            fy = float(residual_vec[2 * i + 1]) if (2 * i + 1) in constrained else 0.0
            reactions.append({"id": node["id"], "fx_N": fx, "fy_N": fy})

        # Equilibrium check: sum of (external + reaction) forces and moments
        sum_fx = 0.0
        sum_fy = 0.0
        sum_m = 0.0
        scale_f = 1.0
        scale_m = 1.0
        for i, node in enumerate(nodes):
            fx = f_full[2 * i] + reactions[i]["fx_N"]
            fy = f_full[2 * i + 1] + reactions[i]["fy_N"]
            sum_fx += fx
            sum_fy += fy
            sum_m += node["x_m"] * fy - node["y_m"] * fx
            scale_f += abs(f_full[2 * i]) + abs(f_full[2 * i + 1])
            scale_m += abs(node["x_m"] * f_full[2 * i + 1]) + abs(node["y_m"] * f_full[2 * i])
        eq = max(abs(sum_fx) / scale_f, abs(sum_fy) / scale_f, abs(sum_m) / scale_m)
        if not math.isfinite(eq) or eq > 1e-7:
            raise RuntimeError("整体力与力矩平衡误差超过阈值。")

        support_nodes = {s["node"] for s in supports}
        return {
            "u": u,
            "axial": axial,
            "reactions": [r for r in reactions if r["id"] in support_nodes],
            "residual": residual,
            "equilibriumError": float(eq),
        }

    return solve


# ---------------------------------------------------------------------------
# compute_euler_lengths  (JS: Wz)
# ---------------------------------------------------------------------------

def compute_euler_lengths(nodes: list[dict], members: list[dict],
                          problem: dict) -> list[dict]:
    """For each member, find its collinear chain and Euler buckling load.

    Members marked with ``independent_euler=True`` (hydraulic actuators) use
    their own pin-to-pin length without collinear chain merging.
    """
    nmap = {n["id"]: n for n in nodes}
    chainable = [m for m in members if not m.get("independent_euler")]

    results = []
    for m in members:
        a, b = nmap[m["a"]], nmap[m["b"]]
        if m.get("independent_euler"):
            length = _dist(a, b)
            prof = problem["profiles"][m["profile"]]
            ei = prof["E_Pa"] * prof["I_m4"]
            results.append({"length_m": length, "euler_N": math.pi ** 2 * ei / length ** 2})
            continue

        # All collinear chainable members
        coll = [
            mm for mm in chainable
            if abs(_cross2(a, b, nmap[mm["a"]])) < _IZ
            and abs(_cross2(a, b, nmap[mm["b"]])) < _IZ
        ]
        # Flood fill the connected collinear chain
        chain_nodes: set[str] = {m["a"], m["b"]}
        growing = True
        while growing:
            growing = False
            for mm in coll:
                if mm["a"] in chain_nodes or mm["b"] in chain_nodes:
                    for endpoint in (mm["a"], mm["b"]):
                        if endpoint not in chain_nodes:
                            chain_nodes.add(endpoint)
                            growing = True
        chain_members = [
            mm for mm in coll
            if mm["a"] in chain_nodes and mm["b"] in chain_nodes
        ]
        total_length = sum(_dist(nmap[mm["a"]], nmap[mm["b"]]) for mm in chain_members)
        min_ei = min(
            problem["profiles"][mm["profile"]]["E_Pa"]
            * problem["profiles"][mm["profile"]]["I_m4"]
            for mm in chain_members
        )
        euler_n = math.pi ** 2 * min_ei / total_length ** 2
        results.append({"length_m": total_length, "euler_N": euler_n})
    return results


# ---------------------------------------------------------------------------
# beam_analysis  (JS: Gz)
# ---------------------------------------------------------------------------

def beam_analysis(span: float, EI: float, w: float,
                  point_loads: list[dict], dy0: float = 0.0,
                  dy1: float = 0.0) -> dict:
    """Simply supported beam with UDL w, point loads, end settlements dy0/dy1.

    point_loads: list of {x_m, force_N} (x within (0, span)).
    Returns {deflection(x), maxDeflection, peakX, maxMoment, maxShear}.
    Downward displacement is negative.
    """
    interior = [
        p for p in point_loads
        if p["x_m"] > 1e-9 and p["x_m"] < span - 1e-9
    ]
    R_left = (
        w * span / 2
        + sum(p["force_N"] * (span - p["x_m"]) / span for p in interior)
    )

    def deflection(x: float) -> float:
        s = -(dy0 + (dy1 - dy0) * x / span)
        s += w * x * (span ** 3 - 2 * span * x ** 2 + x ** 3) / (24 * EI)
        for p in interior:
            px, a = p["x_m"], span - p["x_m"]
            if x <= px:
                s += p["force_N"] * a * x * \
                     (span ** 2 - a ** 2 - x ** 2) / (6 * span * EI)
            else:
                s += p["force_N"] * px * (span - x) * \
                     (span ** 2 - px ** 2 - (span - x) ** 2) / (6 * span * EI)
        return s

    def slope(x: float) -> float:
        s = -(dy1 - dy0) / span
        s += w * (span ** 3 - 6 * span * x ** 2 + 4 * x ** 3) / (24 * EI)
        for p in interior:
            px, a = p["x_m"], span - p["x_m"]
            if x <= px:
                s += p["force_N"] * a * \
                     (span ** 2 - a ** 2 - 3 * x ** 2) / (6 * span * EI)
            else:
                s += -p["force_N"] * px * \
                     (span ** 2 - px ** 2 - 3 * (span - x) ** 2) / (6 * span * EI)
        return s

    def moment(x: float) -> float:
        s = R_left * x - w * x ** 2 / 2
        for p in interior:
            s -= p["force_N"] * max(0.0, span - p["x_m"] - (span - x))
        return s

    samples = sorted(set(
        [span * i / 12 for i in range(13)]
        + [p["x_m"] for p in interior]
    ))
    max_moment = 0.0
    max_shear = 0.0
    max_def = 0.0
    for x in samples:
        V_left = R_left - w * x - sum(p["force_N"] for p in interior if p["x_m"] < x)
        V_right = R_left - w * x - sum(p["force_N"] for p in interior if p["x_m"] <= x)
        max_shear = max(max_shear, abs(V_left), abs(V_right))
        max_moment = max(max_moment, abs(moment(x)))
        max_def = max(max_def, abs(deflection(x)))

    # Check moment extremum between samples where shear crosses zero: V(x) = V0 - w*(x - x0) = 0
    if w > 0:
        for i in range(len(samples) - 1):
            x0, x1 = samples[i], samples[i + 1]
            V0 = R_left - w * x0 - sum(p["force_N"] for p in interior if p["x_m"] <= x0)
            xm = x0 + V0 / w
            if x0 < xm < x1:
                max_moment = max(max_moment, abs(moment(xm)))
                max_def = max(max_def, abs(deflection(xm)))

    # Find peak deflection location via bisection on slope (zero crossing)
    if slope(0.0) <= 0:
        peak_x = 0.0
    elif slope(span) >= 0:
        peak_x = span
    else:
        lo, hi = 0.0, span
        for _ in range(48):
            mid = (lo + hi) / 2
            if slope(mid) > 0:
                lo = mid
            else:
                hi = mid
        peak_x = (lo + hi) / 2

    max_def = max(
        max_def,
        abs(deflection(0.0)),
        abs(deflection(span)),
        abs(deflection(peak_x)),
    )

    return {
        "deflection": deflection,
        "maxDeflection": max_def,
        "peakX": peak_x,
        "maxMoment": max_moment,
        "maxShear": max_shear,
    }


# ---------------------------------------------------------------------------
# _sample_positions  (JS: Fz)
# ---------------------------------------------------------------------------

def _sample_positions(
    problem: dict,
    axles: list[dict] | None = None,
    start_m: float = 0.0,
    end_m: float | None = None,
) -> list[float]:
    """Generate sorted vehicle front positions for a load sweep."""
    step = problem.get("sampleStep_m", 0.1)
    if not _is_finite_number(step) or step < 0.01 or step > 1.0:
        raise ValueError("sample step must be 0.01~1.0m")
    ax_list = axles if axles is not None else problem["axles"]
    max_offset = max((ax["offset_m"] for ax in ax_list), default=0.0)
    end = float(end_m) if end_m is not None else float(
        problem.get("vehicleStop_m") or problem["span_m"] + max_offset
    )
    start = float(start_m)

    positions: set[float] = {start, end}
    if end > start:
        i = 0
        while start + i * step < end:
            positions.add(round(start + i * step, 8))
            i += 1

    side = problem.get("nodeSideOffset_m")
    for dn in problem["deckNodes"]:
        for ax in ax_list:
            pos = dn["x_m"] + ax["offset_m"]
            if start <= pos <= end:
                positions.add(pos)
                if side:
                    for sign in (-1, 1):
                        p2 = round(pos + sign * side, 8)
                        if start <= p2 <= end:
                            positions.add(p2)

    return sorted(positions)


# ---------------------------------------------------------------------------
# Single-structure / single-leaf pose solver
# ---------------------------------------------------------------------------

def _prepare_leaf_pose(
    problem: dict,
    design: dict,
    angle_deg: float = 0.0,
    origin_x: float = 0.0,
    direction: float = 1.0,
    supports_override: list[dict] | None = None,
    members_override: list[dict] | None = None,
    actuator_max_length_m: float | None = None,
) -> dict:
    """Build world-space nodes, members, self-weight vector, Euler loads, and solver."""
    mech_spec = problem.get("mechanism")
    anchor_id = mech_spec["actuatorAnchor"] if mech_spec else None
    pivot_id = mech_spec["pivot"] if mech_spec else None

    raw_nodes = _all_nodes(problem) + list(design["nodes"])
    raw_nmap = {n["id"]: n for n in raw_nodes}
    pivot = raw_nmap[pivot_id] if pivot_id and pivot_id in raw_nmap else {"x_m": 0.0, "y_m": 0.0}

    world_nodes: list[dict] = []
    for nd in raw_nodes:
        if nd["id"] == anchor_id:
            wx, wy = origin_x + direction * nd["x_m"], float(nd["y_m"])
        else:
            wx, wy = _rotate_local_to_world(
                nd["x_m"], nd["y_m"], angle_deg,
                origin_x=origin_x, direction=direction,
                pivot_x=pivot["x_m"], pivot_y=pivot["y_m"],
            )
        world_nodes.append({"id": nd["id"], "x_m": wx, "y_m": wy})

    all_members = list(members_override) if members_override is not None else (
        list(problem["fixedMembers"]) + list(design["members"])
    )
    if mech_spec and isinstance(design.get("mechanism"), dict):
        act_member = {
            "id": "__actuator__",
            "a": anchor_id,
            "b": design["mechanism"]["actuator_node"],
            "profile": mech_spec["actuatorProfile"],
            "independent_euler": True,
            "weight_length_m": actuator_max_length_m,
        }
        all_members = all_members + [act_member]

    nmap = {n["id"]: n for n in world_nodes}
    nidx = {n["id"]: i for i, n in enumerate(world_nodes)}
    deck_nodes = problem["deckNodes"]
    n_panels = len(deck_nodes) - 1
    profiles = problem["profiles"]

    f_sw = [0.0] * (2 * len(world_nodes))
    g = problem["gravity_m_s2"]
    for m in all_members:
        ia, ib = nidx[m["a"]], nidx[m["b"]]
        p = profiles[m["profile"]]
        w_len = m.get("weight_length_m") or _dist(nmap[m["a"]], nmap[m["b"]])
        sw = w_len * p["A_m2"] * p["density_kg_m3"] * g
        f_sw[2 * ia + 1] -= sw / 2.0
        f_sw[2 * ib + 1] -= sw / 2.0

    for panel_i in range(n_panels):
        dn_a = deck_nodes[panel_i]
        dn_b = deck_nodes[panel_i + 1]
        panel_len = dn_b["x_m"] - dn_a["x_m"]
        dead = problem["deck"]["deadLoad_N_m"] * panel_len / 2.0
        ia = nidx[dn_a["id"]]
        ib = nidx[dn_b["id"]]
        f_sw[2 * ia + 1] -= dead
        f_sw[2 * ib + 1] -= dead

    euler = compute_euler_lengths(world_nodes, all_members, problem)
    supports = supports_override if supports_override is not None else problem["supports"]
    solver = build_solver(world_nodes, all_members, profiles, supports)

    return {
        "nodes": world_nodes,
        "nmap": nmap,
        "nidx": nidx,
        "members": all_members,
        "f_sw": f_sw,
        "euler": euler,
        "solver": solver,
        "angle_deg": angle_deg,
        "direction": direction,
        "deck_nodes": deck_nodes,
        "n_panels": n_panels,
        "problem": problem,
    }


def _evaluate_leaf_loads(
    pose: dict,
    local_axles: list[tuple[float, float]],
    id_prefix: str = "",
) -> dict:
    """Solve one load state on a prepared pose.

    local_axles: list of (local_s_m, vertical_load_N) on this leaf's deck [0, span_m].
    Returns {limits, worst, ratios, tip_pos_deformed, u}.
    """
    problem = pose["problem"]
    deck_nodes = pose["deck_nodes"]
    n_panels = pose["n_panels"]
    nidx = pose["nidx"]
    profiles = problem["profiles"]
    all_members = pose["members"]
    euler = pose["euler"]
    rad = math.radians(pose["angle_deg"])
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    direction = pose["direction"]

    f = list(pose["f_sw"])
    panel_loads: list[list[dict]] = [[] for _ in range(n_panels)]

    for s_m, load_n in local_axles:
        if s_m < -_IZ or s_m > problem["span_m"] + _IZ:
            continue
        s_clamped = min(max(s_m, 0.0), float(problem["span_m"]))
        panel = 0
        for pi in range(n_panels - 1, -1, -1):
            if s_clamped >= deck_nodes[pi]["x_m"] - _IZ:
                panel = pi
                break
        panel = min(max(panel, 0), n_panels - 1)
        dn_a = deck_nodes[panel]
        dn_b = deck_nodes[panel + 1]
        span_p = dn_b["x_m"] - dn_a["x_m"]
        d = (s_clamped - dn_a["x_m"]) / span_p
        ia = nidx[dn_a["id"]]
        ib = nidx[dn_b["id"]]
        f[2 * ia + 1] -= load_n * (1.0 - d)
        f[2 * ib + 1] -= load_n * d
        panel_loads[panel].append({
            "x_m": s_clamped - dn_a["x_m"],
            "force_N": load_n * cos_a,
        })

    sol = pose["solver"](f)
    u = sol["u"]

    limits: list[dict] = []
    for mi, m in enumerate(all_members):
        p = profiles[m["profile"]]
        force = sol["axial"][mi]
        comp_cap = p["A_m2"] * p["compression_Pa"]
        if force >= 0:
            cap = p["A_m2"] * p["tension_Pa"]
            kind = "tension"
        else:
            cap = min(comp_cap, euler[mi]["euler_N"])
            kind = "buckling" if euler[mi]["euler_N"] < comp_cap else "compression"
        ratio = abs(force) / cap
        limits.append({
            "kind": kind,
            "id": f"{id_prefix}{m['id']}",
            "value": abs(force),
            "capacity": cap,
            "ratio": ratio,
        })

    deck_EI = problem["deck"]["E_Pa"] * problem["deck"]["I_m4"]
    deck_dload_n = problem["deck"]["deadLoad_N_m"] * cos_a
    dk = problem["deck"]

    for pi in range(n_panels):
        dn_a = deck_nodes[pi]
        dn_b = deck_nodes[pi + 1]
        ia = nidx[dn_a["id"]]
        ib = nidx[dn_b["id"]]
        panel_span = dn_b["x_m"] - dn_a["x_m"]
        # Displacement component normal to the deck surface
        dy0 = -direction * u[2 * ia] * sin_a + u[2 * ia + 1] * cos_a
        dy1 = -direction * u[2 * ib] * sin_a + u[2 * ib + 1] * cos_a
        ba = beam_analysis(panel_span, deck_EI, deck_dload_n, panel_loads[pi], dy0, dy1)
        pid = f"{id_prefix}p{pi}"
        limits.append({
            "kind": "deck_moment",
            "id": pid,
            "value": ba["maxMoment"],
            "capacity": dk["momentCapacity_Nm"],
            "ratio": ba["maxMoment"] / dk["momentCapacity_Nm"],
        })
        limits.append({
            "kind": "deck_shear",
            "id": pid,
            "value": ba["maxShear"],
            "capacity": dk["shearCapacity_N"],
            "ratio": ba["maxShear"] / dk["shearCapacity_N"],
        })
        limits.append({
            "kind": "deflection",
            "id": pid,
            "value": ba["maxDeflection"],
            "capacity": problem["maxDeflection_m"],
            "ratio": ba["maxDeflection"] / problem["maxDeflection_m"],
        })

    limits.sort(key=lambda x: -x["ratio"])
    worst = limits[0]
    ratios: dict[str, float] = {}
    for lim in limits:
        ratios[lim["id"]] = max(ratios.get(lim["id"], 0.0), lim["ratio"])

    tip_id = deck_nodes[-1]["id"]
    ti = nidx[tip_id]
    tip_node = pose["nmap"][tip_id]
    tip_pos = (tip_node["x_m"] + u[2 * ti], tip_node["y_m"] + u[2 * ti + 1])

    return {
        "limits": limits,
        "worst": worst,
        "ratios": ratios,
        "tip_pos": tip_pos,
        "u": u,
    }


def _sweep_static_pose(
    pose: dict,
    problem: dict,
    axles: list[dict],
    start_m: float = 0.0,
    end_m: float | None = None,
    trace: list | None = None,
    frame_offset: int = 0,
    meta: dict | None = None,
) -> tuple[dict | None, int]:
    """Run a moving-load sweep on a static pose; returns (first_failure, frames_added)."""
    first_failure = None
    n_frames = 0
    for front_m in _sample_positions(problem, axles=axles, start_m=start_m, end_m=end_m):
        axle_xs = [front_m - ax["offset_m"] for ax in axles]
        local_axles = [(x, ax["load_N"]) for x, ax in zip(axle_xs, axles)]
        ev = _evaluate_leaf_loads(pose, local_axles)
        if trace is not None:
            trace.append({
                "front_m": front_m,
                "axle_xs": axle_xs,
                "ratios": ev["ratios"],
                "worst": ev["worst"],
            })
        if first_failure is None and ev["worst"]["ratio"] > 1 + 1e-9:
            first_failure = {
                "frame": frame_offset + n_frames,
                "front_m": front_m,
                "limit": ev["worst"],
            }
            if meta:
                first_failure.update(meta)
        n_frames += 1
    return first_failure, n_frames


# ---------------------------------------------------------------------------
# Advanced mode evaluators
# ---------------------------------------------------------------------------

def _analyze_cargo_lift(
    problem: dict,
    design: dict,
    cost: float,
    act_max_len: float,
    trace: list | None = None,
) -> AnalysisResult:
    """Evaluate a cargo-lift drawbridge with lifting/docking/return cycle."""
    mech = problem["mechanism"]
    open_deg = float(design["mechanism"]["open_deg"])
    step_deg = float(mech.get("angleStep_deg", 1))
    cargo_front = float(mech["cargoFront_m"])
    dock = mech["dock"]
    tol = float(dock["tolerance_m"])
    axles = problem["axles"]
    max_offset = max((ax["offset_m"] for ax in axles), default=0.0)

    # Supports: grounded (0°) vs lifted (pivot + actuatorAnchor only)
    pivot_id = mech["pivot"]
    anchor_id = mech["actuatorAnchor"]
    lifted_supports = [s for s in problem["supports"] if s["node"] in (pivot_id, anchor_id)]
    tip_id = problem["deckNodes"][-1]["id"]
    docked_supports = lifted_supports + [{"node": tip_id, "x": False, "y": True}]

    frame_count = 0
    first_failure = None

    try:
        # Phase 1: truck drives onto 0° bridge up to cargoFront_m
        pose_closed = _prepare_leaf_pose(
            problem, design, angle_deg=0.0, actuator_max_length_m=act_max_len,
        )
        ff, added = _sweep_static_pose(
            pose_closed, problem, axles, start_m=0.0, end_m=cargo_front,
            trace=trace, frame_offset=frame_count, meta={"phase": "load"},
        )
        frame_count += added
        if ff is not None:
            return AnalysisResult(passed=False, valid=True, first_failure=ff, cost=cost)

        # Phase 2: lift loaded bridge from 0° to open_deg without far bearing
        parked_axles = [(cargo_front - ax["offset_m"], ax["load_N"]) for ax in axles]
        for ang in _angle_sweep(0.0, open_deg, step_deg):
            pose_ang = _prepare_leaf_pose(
                problem, design, angle_deg=ang,
                supports_override=lifted_supports,
                actuator_max_length_m=act_max_len,
            )
            ev = _evaluate_leaf_loads(pose_ang, parked_axles)
            if ev["worst"]["ratio"] > 1 + 1e-9:
                return AnalysisResult(
                    passed=False, valid=True,
                    first_failure={
                        "frame": frame_count,
                        "front_m": cargo_front,
                        "angle_deg": ang,
                        "phase": "lift",
                        "limit": ev["worst"],
                    },
                    cost=cost,
                )
            frame_count += 1

        # Check docking alignment at open_deg (including elastic displacement)
        pose_open_free = _prepare_leaf_pose(
            problem, design, angle_deg=open_deg,
            supports_override=lifted_supports,
            actuator_max_length_m=act_max_len,
        )
        ev_open = _evaluate_leaf_loads(pose_open_free, parked_axles)
        tip_x, tip_y = ev_open["tip_pos"]
        dock_err = math.hypot(tip_x - dock["x_m"], tip_y - dock["y_m"])
        if dock_err > tol + _IZ:
            return AnalysisResult(
                passed=False, valid=True,
                first_failure={
                    "frame": frame_count,
                    "front_m": cargo_front,
                    "angle_deg": open_deg,
                    "phase": "dock",
                    "limit": {
                        "kind": "dock_alignment",
                        "id": tip_id,
                        "value": dock_err,
                        "capacity": tol,
                        "ratio": dock_err / tol,
                    },
                },
                cost=cost,
            )

        # Phase 3: truck drives off onto high dock (vertical support permitted when docked)
        pose_docked = _prepare_leaf_pose(
            problem, design, angle_deg=open_deg,
            supports_override=docked_supports,
            actuator_max_length_m=act_max_len,
        )
        ff, added = _sweep_static_pose(
            pose_docked, problem, axles,
            start_m=cargo_front, end_m=problem["span_m"] + max_offset,
            trace=None, frame_offset=frame_count, meta={"phase": "unload", "angle_deg": open_deg},
        )
        frame_count += added
        if ff is not None:
            return AnalysisResult(passed=False, valid=True, first_failure=ff, cost=cost)

        # Phase 4: empty bridge lowers from open_deg back to 0°
        for ang in _angle_sweep(open_deg, 0.0, step_deg):
            pose_ang = _prepare_leaf_pose(
                problem, design, angle_deg=ang,
                supports_override=lifted_supports,
                actuator_max_length_m=act_max_len,
            )
            ev = _evaluate_leaf_loads(pose_ang, [])
            if ev["worst"]["ratio"] > 1 + 1e-9:
                return AnalysisResult(
                    passed=False, valid=True,
                    first_failure={
                        "frame": frame_count,
                        "front_m": 0.0,
                        "angle_deg": ang,
                        "phase": "lower",
                        "limit": ev["worst"],
                    },
                    cost=cost,
                )
            frame_count += 1

        # Phase 5: another truck crosses the lowered 0° bridge
        ff, added = _sweep_static_pose(
            pose_closed, problem, axles,
            trace=None, frame_offset=frame_count, meta={"phase": "cross"},
        )
        if ff is not None:
            first_failure = ff
    except RuntimeError as exc:
        return AnalysisResult(passed=False, valid=True, first_failure=None, cost=cost, issues=[str(exc)])

    return AnalysisResult(passed=first_failure is None, valid=True, first_failure=first_failure, cost=cost)


def _check_two_leaves_collision(pose_l: dict, pose_r: dict) -> str | None:
    """Return error string if left and right leaves intersect outside tip contact."""
    tip_l = pose_l["deck_nodes"][-1]["id"]
    tip_r = pose_r["deck_nodes"][-1]["id"]
    p_tip_l = pose_l["nmap"][tip_l]
    p_tip_r = pose_r["nmap"][tip_r]
    tips_touching = _dist(p_tip_l, p_tip_r) <= 0.1

    for ml in pose_l["members"]:
        al, bl = pose_l["nmap"][ml["a"]], pose_l["nmap"][ml["b"]]
        for mr in pose_r["members"]:
            ar, br = pose_r["nmap"][mr["a"]], pose_r["nmap"][mr["b"]]
            if _segments_strictly_cross(al, bl, ar, br):
                return f"左叶 {ml['id']} 与右叶 {mr['id']} 发生交叉碰撞。"
            if _segments_overlap_collinear(al, bl, ar, br):
                return f"左叶 {ml['id']} 与右叶 {mr['id']} 发生重叠碰撞。"
            if not tips_touching:
                # Non-tip endpoint touching another leaf's member
                for pt in (al, bl):
                    if _point_on_segment(pt, ar, br):
                        return f"左叶节点与右叶杆件 {mr['id']} 发生碰撞。"
                for pt in (ar, br):
                    if _point_on_segment(pt, al, bl):
                        return f"右叶节点与左叶杆件 {ml['id']} 发生碰撞。"
    return None


def _check_boat_clearance(pose_l: dict, pose_r: dict, boat: dict) -> str | None:
    """Ensure no member/cylinder/deck of either leaf enters the boat clearance box."""
    for side, pose in (("left", pose_l), ("right", pose_r)):
        for m in pose["members"]:
            a, b = pose["nmap"][m["a"]], pose["nmap"][m["b"]]
            if _segment_intersects_rect(a, b, boat, strict_interior=False):
                return f"{side} 叶杆件 {m['id']} 侵入通航净空区。"
    return None


def _analyze_assembly(
    problem: dict,
    validation: dict,
    trace: list | None = None,
) -> AnalysisResult:
    """Evaluate twin-leaf assembly levels (twin-leaf drawbridge & three-docks)."""
    adv = problem["advanced"]
    design = validation["design"]
    asm = design["assembly"]
    cost = validation["cost"]
    leaf_vals = validation["leaf_validations"]

    leaves_spec = {lf["id"]: lf for lf in adv["leaves"]}
    left_spec = leaves_spec["left"]
    right_spec = leaves_spec["right"]
    left_prob = left_spec["problem"]
    right_prob = right_spec["problem"]
    left_span = float(left_prob["span_m"])
    right_span = float(right_prob["span_m"])
    total_span = left_span + right_span
    tol = float(adv.get("alignmentTolerance_m", 0.04))
    step_deg = float(adv.get("angleStep_deg", 1))
    parking_front = float(adv.get("parkingFront_m", 6.0))
    init_angles = list(adv.get("initialAngles_deg", [0.0, 0.0]))
    cur_angles = [float(init_angles[0]), float(init_angles[1])]
    frame_idx = 0

    def build_poses(al: float, ar: float) -> tuple[dict, dict]:
        pl = _prepare_leaf_pose(
            left_prob, asm["left"], angle_deg=al,
            origin_x=float(left_spec["originX_m"]),
            direction=float(left_spec["direction"]),
            actuator_max_length_m=leaf_vals["left"]["actuator_max_length_m"],
        )
        pr = _prepare_leaf_pose(
            right_prob, asm["right"], angle_deg=ar,
            origin_x=float(right_spec["originX_m"]),
            direction=float(right_spec["direction"]),
            actuator_max_length_m=leaf_vals["right"]["actuator_max_length_m"],
        )
        return pl, pr

    def fail(phase: str, limit: dict, front_m: float = 0.0) -> AnalysisResult:
        return AnalysisResult(
            passed=False, valid=True,
            first_failure={
                "frame": frame_idx,
                "front_m": front_m,
                "phase": phase,
                "angles_deg": list(cur_angles),
                "limit": limit,
            },
            cost=cost,
        )

    def check_pose(
        al: float,
        ar: float,
        left_axles: list[tuple[float, float]],
        right_axles: list[tuple[float, float]],
        phase: str,
        front_m: float = 0.0,
    ) -> tuple[dict | None, dict | None, AnalysisResult | None]:
        nonlocal frame_idx
        pl, pr = build_poses(al, ar)
        coll = _check_two_leaves_collision(pl, pr)
        if coll:
            return None, None, AnalysisResult(passed=False, valid=True, first_failure=None, cost=cost, issues=[coll])
        ev_l = _evaluate_leaf_loads(pl, left_axles, id_prefix="left:")
        ev_r = _evaluate_leaf_loads(pr, right_axles, id_prefix="right:")
        worst = ev_l["worst"] if ev_l["worst"]["ratio"] >= ev_r["worst"]["ratio"] else ev_r["worst"]
        if trace is not None:
            merged_ratios = {**ev_l["ratios"], **ev_r["ratios"]}
            trace.append({
                "front_m": front_m,
                "axle_xs": [s for s, _ in left_axles] + [total_span - s for s, _ in right_axles],
                "ratios": merged_ratios,
                "worst": worst,
            })
        if worst["ratio"] > 1 + 1e-9:
            return ev_l, ev_r, fail(phase, worst, front_m=front_m)
        frame_idx += 1
        return ev_l, ev_r, None

    def check_connected_sweep(
        al: float,
        ar: float,
        axles: list[dict],
        start_s: float,
        end_s: float,
        phase: str,
    ) -> AnalysisResult | None:
        nonlocal frame_idx
        pl, pr = build_poses(al, ar)
        coll = _check_two_leaves_collision(pl, pr)
        if coll:
            return AnalysisResult(passed=False, valid=True, first_failure=None, cost=cost, issues=[coll])
        # Build sweep positions over connected road [0, left_span + right_span]
        step = float(problem.get("sampleStep_m", 0.1))
        positions: set[float] = {start_s, end_s}
        i = 0
        while start_s + i * step < end_s:
            positions.add(round(start_s + i * step, 8))
            i += 1
        # Add deck node events on both leaves
        side_off = problem.get("nodeSideOffset_m") or 0.0
        road_xs = [dn["x_m"] for dn in left_prob["deckNodes"]] + [
            left_span + (right_span - dn["x_m"]) for dn in right_prob["deckNodes"]
        ]
        for rx in road_xs:
            for ax in axles:
                p = rx + ax["offset_m"]
                if start_s <= p <= end_s:
                    positions.add(p)
                    if side_off:
                        for sgn in (-1, 1):
                            p2 = round(p + sgn * side_off, 8)
                            if start_s <= p2 <= end_s:
                                positions.add(p2)

        for front_s in sorted(positions):
            l_ax: list[tuple[float, float]] = []
            r_ax: list[tuple[float, float]] = []
            world_xs: list[float] = []
            for ax in axles:
                s = front_s - ax["offset_m"]
                world_xs.append(s)
                if 0.0 <= s <= left_span:
                    l_ax.append((s, ax["load_N"]))
                elif left_span < s <= total_span:
                    # Right leaf local x runs from right pivot (D0) towards tip (left_span)
                    r_ax.append((total_span - s, ax["load_N"]))
            ev_l = _evaluate_leaf_loads(pl, l_ax, id_prefix="left:")
            ev_r = _evaluate_leaf_loads(pr, r_ax, id_prefix="right:")
            tip_gap = math.hypot(
                ev_l["tip_pos"][0] - ev_r["tip_pos"][0],
                ev_l["tip_pos"][1] - ev_r["tip_pos"][1],
            )
            worst = ev_l["worst"] if ev_l["worst"]["ratio"] >= ev_r["worst"]["ratio"] else ev_r["worst"]
            if tip_gap > tol + _IZ:
                gap_lim = {
                    "kind": "tip_alignment",
                    "id": "tips",
                    "value": tip_gap,
                    "capacity": tol,
                    "ratio": tip_gap / tol,
                }
                if gap_lim["ratio"] >= worst["ratio"]:
                    worst = gap_lim
            if trace is not None:
                trace.append({
                    "front_m": front_s,
                    "axle_xs": world_xs,
                    "ratios": {**ev_l["ratios"], **ev_r["ratios"]},
                    "worst": worst,
                })
            if worst["ratio"] > 1 + 1e-9:
                return fail(phase, worst, front_m=front_s)
            frame_idx += 1
        return None

    def move_leaves_to(
        target_angles: list[float],
        order: list[str],
        left_axles: list[tuple[float, float]],
        right_axles: list[tuple[float, float]],
        phase: str,
    ) -> AnalysisResult | None:
        for side in order:
            idx_s = 0 if side == "left" else 1
            for ang in _angle_sweep(cur_angles[idx_s], float(target_angles[idx_s]), step_deg):
                cur_angles[idx_s] = ang
                _, _, err = check_pose(cur_angles[0], cur_angles[1], left_axles, right_axles, phase)
                if err is not None:
                    return err
        return None

    try:
        task = adv.get("task", "")
        # Test initial pose
        _, _, err = check_pose(cur_angles[0], cur_angles[1], [], [], "initial")
        if err is not None:
            return err

        if task == "drawbridge":
            axles = problem["axles"]
            max_off = max((ax["offset_m"] for ax in axles), default=0.0)
            # Initial closed-deck crossing
            err = check_connected_sweep(cur_angles[0], cur_angles[1], axles, 0.0, total_span + max_off, "initial_cross")
            if err is not None:
                return err

            for si, st in enumerate(asm["stages"]):
                target = [float(st["angles_deg"][0]), float(st["angles_deg"][1])]
                action = st["action"]
                err = move_leaves_to(target, st["order"], [], [], f"stage{si}_move")
                if err is not None:
                    return err
                if action == "ship":
                    pl, pr = build_poses(cur_angles[0], cur_angles[1])
                    boat_err = _check_boat_clearance(pl, pr, adv["boat"])
                    if boat_err:
                        return AnalysisResult(passed=False, valid=True, first_failure=None, cost=cost, issues=[boat_err])
                elif action == "cross":
                    if abs(cur_angles[0]) > _IZ or abs(cur_angles[1]) > _IZ:
                        return AnalysisResult(
                            passed=False, valid=True, first_failure=None, cost=cost,
                            issues=["cross 阶段双叶角度必须回到 [0, 0]。"],
                        )
                    err = check_connected_sweep(0.0, 0.0, axles, 0.0, total_span + max_off, "return_cross")
                    if err is not None:
                        return err

        elif task == "three-docks":
            deliveries = adv.get("deliveries") or []
            deliv_idx = 0
            car_on: str | None = None  # None | "left" | "right"
            cur_truck: dict | None = None

            for si, st in enumerate(asm["stages"]):
                target = [float(st["angles_deg"][0]), float(st["angles_deg"][1])]
                action = st["action"]

                if action == "transfer":
                    if car_on is not None:
                        return AnalysisResult(
                            passed=False, valid=True, first_failure=None, cost=cost,
                            issues=[f"stage[{si}] transfer 前桥上仍有未送达车辆。"],
                        )
                    if deliv_idx >= len(deliveries):
                        return AnalysisResult(
                            passed=False, valid=True, first_failure=None, cost=cost,
                            issues=[f"stage[{si}] 多余的 transfer 阶段。"],
                        )
                    if abs(cur_angles[0]) > _IZ:
                        return AnalysisResult(
                            passed=False, valid=True, first_failure=None, cost=cost,
                            issues=[f"stage[{si}] 接车前左叶必须回到 0°（当前 {cur_angles[0]:g}°）。"],
                        )
                    cur_truck = deliveries[deliv_idx]
                    axles = cur_truck["axles"]
                    # Truck drives onto left leaf to parkingFront_m BEFORE either leaf moves
                    pl0, pr0 = build_poses(cur_angles[0], cur_angles[1])
                    ff, added = _sweep_static_pose(
                        pl0, left_prob, axles, start_m=0.0, end_m=parking_front,
                        trace=None, frame_offset=frame_idx, meta={"phase": f"stage{si}_load"},
                    )
                    frame_idx += added
                    if ff is not None:
                        return AnalysisResult(passed=False, valid=True, first_failure=ff, cost=cost)
                    car_on = "left"
                    parked_l = [(parking_front - ax["offset_m"], ax["load_N"]) for ax in axles]
                    err = move_leaves_to(target, st["order"], parked_l, [], f"stage{si}_move")
                    if err is not None:
                        return err
                    # Transfer across joined tips onto right leaf up to right local parkingFront_m
                    end_transfer = total_span - parking_front + max((ax["offset_m"] for ax in axles), default=0.0)
                    err = check_connected_sweep(
                        cur_angles[0], cur_angles[1], axles,
                        parking_front, min(end_transfer, total_span), f"stage{si}_transfer",
                    )
                    if err is not None:
                        return err
                    car_on = "right"

                elif action == "deliver":
                    if car_on != "right" or cur_truck is None:
                        return AnalysisResult(
                            passed=False, valid=True, first_failure=None, cost=cost,
                            issues=[f"stage[{si}] deliver 前车辆不在右叶上。"],
                        )
                    axles = cur_truck["axles"]
                    dock = cur_truck["dock"]
                    parked_r = [(parking_front - ax["offset_m"], ax["load_N"]) for ax in axles]
                    err = move_leaves_to(target, st["order"], [], parked_r, f"stage{si}_move")
                    if err is not None:
                        return err
                    # Drive off along right tip; check right tip alignment with dock under every axle position
                    pl, pr = build_poses(cur_angles[0], cur_angles[1])
                    max_off = max((ax["offset_m"] for ax in axles), default=0.0)
                    for front_m in _sample_positions(right_prob, axles=axles, start_m=parking_front, end_m=right_span + max_off):
                        r_ax = [(front_m - ax["offset_m"], ax["load_N"]) for ax in axles]
                        ev_r = _evaluate_leaf_loads(pr, r_ax, id_prefix="right:")
                        dock_err = math.hypot(
                            ev_r["tip_pos"][0] - dock["x_m"],
                            ev_r["tip_pos"][1] - dock["y_m"],
                        )
                        worst = ev_r["worst"]
                        if dock_err > tol + _IZ:
                            dl = {
                                "kind": "dock_alignment",
                                "id": f"dock:{cur_truck['id']}",
                                "value": dock_err,
                                "capacity": tol,
                                "ratio": dock_err / tol,
                            }
                            if dl["ratio"] >= worst["ratio"]:
                                worst = dl
                        if worst["ratio"] > 1 + 1e-9:
                            return fail(f"stage{si}_deliver", worst, front_m=front_m)
                        frame_idx += 1
                    car_on = None
                    cur_truck = None
                    deliv_idx += 1

                elif action == "reset":
                    if car_on is not None or deliv_idx != len(deliveries):
                        return AnalysisResult(
                            passed=False, valid=True, first_failure=None, cost=cost,
                            issues=["reset 前必须完成全部三辆车的送达任务。"],
                        )
                    err = move_leaves_to(target, st["order"], [], [], f"stage{si}_reset")
                    if err is not None:
                        return err
                    if (
                        abs(cur_angles[0] - init_angles[0]) > _IZ
                        or abs(cur_angles[1] - init_angles[1]) > _IZ
                    ):
                        return AnalysisResult(
                            passed=False, valid=True, first_failure=None, cost=cost,
                            issues=[f"reset 必须恢复初始角度 {init_angles}，当前为 {cur_angles}。"],
                        )
    except RuntimeError as exc:
        return AnalysisResult(passed=False, valid=True, first_failure=None, cost=cost, issues=[str(exc)])

    return AnalysisResult(passed=True, valid=True, first_failure=None, cost=cost)


# ---------------------------------------------------------------------------
# analyze_bridge  (JS: qz + advanced modes)
# ---------------------------------------------------------------------------

def analyze_bridge(problem: dict, design: dict, trace: list | None = None) -> AnalysisResult:
    """Main entry point. Returns AnalysisResult.

    Supports static, damage, load-cases, mechanism (cargo-lift), and assembly
    (twin-leaf / three-docks) problem definitions.
    """
    validation = validate_design(design, problem)
    issues_raw: list[Any] = validation["issues"]
    issues: list[str] = [
        (x["message"] if isinstance(x, dict) else str(x)) for x in issues_raw
    ]
    cost: float = float(validation.get("cost") or 0.0)

    if not validation.get("design"):
        return AnalysisResult(
            passed=False, valid=False,
            first_failure=None, cost=cost, issues=issues,
        )

    adv = problem.get("advanced") or {}
    adv_kind = adv.get("kind", "static")

    # 1. Twin-leaf assembly levels (twin-leaf, three-docks)
    if adv_kind == "assembly":
        return _analyze_assembly(problem, validation, trace=trace)

    # 2. Single-bridge mechanism levels (cargo-lift)
    if problem.get("mechanism"):
        return _analyze_cargo_lift(
            problem,
            validation["design"],
            cost,
            validation.get("actuator_max_length_m", 0.0),
            trace=trace,
        )

    # 3. Load-cases levels (convoy)
    if adv_kind == "load-cases":
        cases = adv.get("cases") or []
        first_failure = None
        frame_count = 0
        try:
            pose = _prepare_leaf_pose(problem, validation["design"])
            for ci, case in enumerate(cases):
                ff, added = _sweep_static_pose(
                    pose, problem, case["axles"],
                    trace=trace if ci == 0 else None,
                    frame_offset=frame_count,
                    meta={"case_id": case.get("id"), "case_label": case.get("label")},
                )
                frame_count += added
                if first_failure is None and ff is not None:
                    first_failure = ff
                    break
        except RuntimeError as exc:
            return AnalysisResult(
                passed=False, valid=True,
                first_failure=None, cost=cost,
                issues=issues + [str(exc)],
            )
        return AnalysisResult(
            passed=first_failure is None,
            valid=True,
            first_failure=first_failure,
            cost=cost,
            issues=issues,
        )

    # 4. Damage resilience levels (resilience)
    if adv_kind == "damage" or problem.get("damage"):
        first_failure = None
        frame_count = 0
        try:
            # 4a. Intact bridge first
            pose_intact = _prepare_leaf_pose(problem, validation["design"])
            ff, added = _sweep_static_pose(
                pose_intact, problem, problem["axles"],
                trace=trace, frame_offset=frame_count,
                meta={"removed_member": None},
            )
            frame_count += added
            if ff is not None:
                return AnalysisResult(
                    passed=False, valid=True,
                    first_failure=ff, cost=cost, issues=issues,
                )

            # 4b. Remove EACH added ordinary member separately and re-test
            fixed_members = list(problem["fixedMembers"])
            added_members = list(validation["design"]["members"])
            for drop_idx, dropped in enumerate(added_members):
                residual_members = fixed_members + [
                    m for j, m in enumerate(added_members) if j != drop_idx
                ]
                try:
                    pose_dmg = _prepare_leaf_pose(
                        problem, validation["design"],
                        members_override=residual_members,
                    )
                    ff_d, added_d = _sweep_static_pose(
                        pose_dmg, problem, problem["axles"],
                        trace=None, frame_offset=frame_count,
                        meta={"removed_member": dropped["id"]},
                    )
                except RuntimeError as exc:
                    return AnalysisResult(
                        passed=False, valid=True,
                        first_failure={
                            "frame": frame_count,
                            "front_m": 0.0,
                            "removed_member": dropped["id"],
                            "limit": {
                                "kind": "instability",
                                "id": dropped["id"],
                                "value": float("inf"),
                                "capacity": 1.0,
                                "ratio": float("inf"),
                            },
                        },
                        cost=cost,
                        issues=issues + [f"移除杆件 {dropped['id']} 后结构失稳: {exc}"],
                    )
                frame_count += added_d
                if ff_d is not None:
                    first_failure = ff_d
                    break
        except RuntimeError as exc:
            return AnalysisResult(
                passed=False, valid=True,
                first_failure=None, cost=cost,
                issues=issues + [str(exc)],
            )
        return AnalysisResult(
            passed=first_failure is None,
            valid=True,
            first_failure=first_failure,
            cost=cost,
            issues=issues,
        )

    # 5. Default static bridge level (long-span, etc.)
    try:
        pose = _prepare_leaf_pose(problem, validation["design"])
        first_failure, _ = _sweep_static_pose(
            pose, problem, problem["axles"], trace=trace,
        )
    except RuntimeError as exc:
        return AnalysisResult(
            passed=False, valid=True,
            first_failure=None, cost=cost,
            issues=issues + [str(exc)],
        )

    return AnalysisResult(
        passed=first_failure is None,
        valid=True,
        first_failure=first_failure,
        cost=cost,
        issues=issues,
    )
