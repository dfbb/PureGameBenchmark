"""Bridge-Lab FEM engine – Python port of JS functions Kz/Gz/Wz/qz/Uz.

All units SI: m, N, Pa, kg.  +x right, +y up.  All joints are pinned.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

# Small tolerance replicating JS `Iz`
_IZ = 1e-9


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
# Geometry helpers
# ---------------------------------------------------------------------------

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


def _all_nodes(problem: dict) -> list[dict]:
    """Deck nodes + anchorNodes (if any). JS: Sz."""
    return list(problem["deckNodes"]) + list(problem.get("anchorNodes") or [])


# ---------------------------------------------------------------------------
# validate_design  (JS: Uz)
# ---------------------------------------------------------------------------

def validate_design(design: dict, problem: dict) -> dict:
    """Validate geometry and schema. Returns {design|None, cost, issues}."""
    issues: list[str] = []

    # Schema check
    if not isinstance(design, dict) or \
       not isinstance(design.get("nodes"), list) or \
       not isinstance(design.get("members"), list):
        return {"issues": ["设计必须仅包含 nodes 与 members 两个数组。"], "cost": None}

    if len(design["nodes"]) > problem["maxNodes"] or \
       len(design["members"]) > problem["maxMembers"]:
        return {"issues": ["节点或杆件数量超过题设上限。"], "cost": None}

    base_nodes = _all_nodes(problem)
    node_map: dict[str, dict] = {n["id"]: n for n in base_nodes}
    seen_coords: set[str] = {f"{n['x_m']},{n['y_m']}" for n in base_nodes}

    # Validate added nodes
    for raw in design["nodes"]:
        if not isinstance(raw, dict) or \
           not isinstance(raw.get("id"), str) or \
           not isinstance(raw.get("x_m"), (int, float)) or \
           not isinstance(raw.get("y_m"), (int, float)) or \
           not math.isfinite(raw["x_m"]) or not math.isfinite(raw["y_m"]) or \
           not __import__("re").match(r"^N[1-9]\d{0,2}$", raw["id"]):
            issues.append("新增节点须使用 N1 至 N999 编号及有限数值 x_m、y_m。")
            continue
        n = raw
        if n["id"] in node_map:
            issues.append(f"节点编号重复: {n['id']}")
        bb = problem["buildBounds"]
        if n["x_m"] < bb["minX_m"] or n["x_m"] > bb["maxX_m"] or \
           n["y_m"] < bb["minY_m"] or n["y_m"] > bb["maxY_m"]:
            issues.append(f"新增节点越过施工区域: {n['id']}")
        g = problem["grid_m"]
        if abs(n["x_m"] / g - round(n["x_m"] / g)) > _IZ or \
           abs(n["y_m"] / g - round(n["y_m"] / g)) > _IZ:
            issues.append(f"坐标必须落在 {g} m 网格: {n['id']}")
        coord_key = f"{n['x_m']},{n['y_m']}"
        if coord_key in seen_coords:
            issues.append(f"两个节点不能重合: {n['id']}")
        seen_coords.add(coord_key)
        node_map[n["id"]] = n

    if issues:
        return {"issues": issues, "cost": None}

    # Build member list (fixed + design)
    all_members = list(problem["fixedMembers"])
    seen_member_ids: set[str] = {m["id"] for m in all_members}
    seen_member_pairs: set[str] = {",".join(sorted([m["a"], m["b"]])) for m in all_members}
    build_profiles: set[str] = set(problem["buildProfiles"])

    for raw in design["members"]:
        import re
        if not isinstance(raw, dict) or \
           not isinstance(raw.get("id"), str) or \
           not isinstance(raw.get("a"), str) or \
           not isinstance(raw.get("b"), str) or \
           not isinstance(raw.get("profile"), str) or \
           not re.match(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$", raw["id"]):
            issues.append("杆件须仅含 id、a、b、profile，编号最多 32 个字母数字或下划线。")
            continue
        m = raw
        if m["id"] in seen_member_ids:
            issues.append(f"杆件编号重复或覆盖固定弦杆: {m['id']}")
        seen_member_ids.add(m["id"])
        if m["profile"] not in build_profiles:
            issues.append(f"新增杆件只能选择 {' 或 '.join(build_profiles)}: {m['id']}")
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
            if _cross2(ai, bi, aj) * _cross2(ai, bi, bj) < -1e-8 and \
               _cross2(aj, bj, ai) * _cross2(aj, bj, bi) < -1e-8:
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
            # Added node: must have ≥3 non-collinear incident members
            neighbors = adj.get(n["id"], [])
            if len(neighbors) < 3 or not any(
                abs(_cross2(n, node_map[neighbors[0]], node_map[nb])) > _IZ
                for nb in neighbors
            ):
                issues.append(f"新增节点至少需要三根杆件，且不能全部共线: {n['id']}")

    if issues:
        return {"issues": issues, "cost": None}

    # Cost calculation
    cost = (problem["span_m"] * problem["deck"]["price_per_m"] +
            sum(_dist(node_map[m["a"]], node_map[m["b"]]) * problem["profiles"][m["profile"]]["price_per_m"]
                for m in all_members))

    if cost > problem["budget"] + _IZ:
        issues.append("总成本超过公开预算。")
        return {"issues": issues, "cost": cost}

    import copy
    return {"design": copy.deepcopy(design), "issues": [], "cost": cost}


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
    K = np.zeros((2 * n, 2 * n))
    member_info = []
    for m in members:
        ia, ib = idx[m["a"]], idx[m["b"]]
        a, b = nodes[ia], nodes[ib]
        l = _dist(a, b)
        ux = (b["x_m"] - a["x_m"]) / l
        uy = (b["y_m"] - a["y_m"]) / l
        vec = np.array([-ux, -uy, ux, uy])
        dofs = [2 * ia, 2 * ia + 1, 2 * ib, 2 * ib + 1]
        prof = profiles[m["profile"]]
        k = prof["E_Pa"] * prof["A_m2"] / l
        for r in range(4):
            for c in range(4):
                K[dofs[r], dofs[c]] += k * vec[r] * vec[c]
        member_info.append({"dofs": dofs, "vec": vec, "k": k})

    # Constrained DOFs
    constrained: set[int] = set()
    for s in supports:
        si = idx[s["node"]]
        if s.get("x"):
            constrained.add(2 * si)
        if s.get("y"):
            constrained.add(2 * si + 1)

    free_dofs = [i for i in range(2 * n) if i not in constrained]

    # Check diagonal stiffness of free DOFs is positive (non-mechanism)
    K_free = K[np.ix_(free_dofs, free_dofs)]
    if np.any(~np.isfinite(K_free)) or np.any(np.diag(K_free) <= 0):
        raise RuntimeError("结构存在没有刚度的自由方向。")

    def solve(f_full: list[float]) -> dict:
        f_full = np.asarray(f_full, dtype=float)
        f_free = f_full[free_dofs]
        # numpy.linalg.solve — replaces JS manual Cholesky
        u_free = np.linalg.solve(K_free, f_free)
        u = np.zeros(2 * n)
        u[free_dofs] = u_free

        # Residual check
        residual_vec = K @ u - f_full
        f_norm = max(1.0, float(np.max(np.abs(f_full))))
        residual = float(np.max(np.abs(residual_vec[free_dofs]))) / f_norm
        if not math.isfinite(residual) or residual > 1e-7:
            raise RuntimeError("线性求解残差超过阈值，无法可靠验算。")

        # Axial force per member (+tension)
        axial = [mi["k"] * float(np.dot(mi["vec"], u[mi["dofs"]]))
                 for mi in member_info]

        # Reactions at constrained DOFs
        reactions = []
        for i, node in enumerate(nodes):
            fx = float(residual_vec[2 * i]) if (2 * i) in constrained else 0.0
            fy = float(residual_vec[2 * i + 1]) if (2 * i + 1) in constrained else 0.0
            reactions.append({"id": node["id"], "fx_N": fx, "fy_N": fy})

        # Equilibrium check: sum of (external + reaction) forces and moments
        sum_fx = sum_fx_m = 0.0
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
        if eq > 1e-7:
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
    """For each member, find its collinear chain and Euler buckling load."""
    nmap = {n["id"]: n for n in nodes}

    def collinear(a_id: str, b_id: str, ref_a: dict, ref_b: dict) -> bool:
        """True if member a-b is collinear with ref member (ref_a→ref_b)."""
        return (abs(_cross2(ref_a, ref_b, nmap[a_id])) < _IZ and
                abs(_cross2(ref_a, ref_b, nmap[b_id])) < _IZ)

    results = []
    for m in members:
        a, b = nmap[m["a"]], nmap[m["b"]]
        # All collinear members
        coll = [mm for mm in members
                if abs(_cross2(a, b, nmap[mm["a"]])) < _IZ and
                   abs(_cross2(a, b, nmap[mm["b"]])) < _IZ]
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
        chain_members = [mm for mm in coll
                         if mm["a"] in chain_nodes and mm["b"] in chain_nodes]
        total_length = sum(_dist(nmap[mm["a"]], nmap[mm["b"]])
                           for mm in chain_members)
        min_ei = min(problem["profiles"][mm["profile"]]["E_Pa"] *
                    problem["profiles"][mm["profile"]]["I_m4"]
                    for mm in chain_members)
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
    interior = [p for p in point_loads
                if p["x_m"] > 1e-9 and p["x_m"] < span - 1e-9]
    # Left reaction (upward positive)
    R_left = (w * span / 2 +
              sum(p["force_N"] * (span - p["x_m"]) / span for p in interior))

    def deflection(x: float) -> float:
        # Settlement interpolation (downward → negative y)
        s = -(dy0 + (dy1 - dy0) * x / span)
        # UDL term: w*x*(L^3 - 2*L*x^2 + x^3)/(24*EI)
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

    # Sample points: 13 evenly spaced + peakX + point-load positions
    samples = sorted(set(
        [span * i / 12 for i in range(13)] +
        [p["x_m"] for p in interior]
    ))
    max_moment = 0.0
    max_shear = 0.0
    max_def = 0.0
    for x in samples:
        # Shear just left and right of x (point loads cause jumps)
        V_left = R_left - w * x - sum(p["force_N"] for p in interior if p["x_m"] < x)
        V_right = R_left - w * x - sum(p["force_N"] for p in interior if p["x_m"] <= x)
        max_shear = max(max_shear, abs(V_left), abs(V_right))
        max_moment = max(max_moment, abs(moment(x)))
        max_def = max(max_def, abs(deflection(x)))

    # Check moment peak between samples if UDL present
    if w > 0:
        for i in range(len(samples) - 1):
            # Shear zero crossing → moment extremum
            x0, x1 = samples[i], samples[i + 1]
            V0 = R_left - w * x0 - sum(p["force_N"] for p in interior if p["x_m"] <= x0)
            xm = V0 / w
            if x0 < xm < x1:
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

    max_def = max(max_def, abs(deflection(0.0)), abs(deflection(span)),
                  abs(deflection(peak_x)))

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

def _sample_positions(problem: dict) -> list[float]:
    """Generate sorted vehicle front positions for the load sweep."""
    step = problem.get("sampleStep_m", 0.1)
    if not math.isfinite(step) or step < 0.01 or step > 1.0:
        raise ValueError("sample step must be 0.01~1.0m")
    max_offset = max(ax["offset_m"] for ax in problem["axles"])
    end = problem.get("vehicleStop_m") or problem["span_m"] + max_offset

    positions: set[float] = {0.0, end}
    i = 0
    while i * step < end:
        positions.add(round(i * step, 8))
        i += 1

    side = problem.get("nodeSideOffset_m")
    for dn in problem["deckNodes"]:
        for ax in problem["axles"]:
            pos = dn["x_m"] + ax["offset_m"]
            if 0.0 <= pos <= end:
                positions.add(pos)
                if side:
                    for sign in (-1, 1):
                        p2 = round(pos + sign * side, 8)
                        if 0.0 <= p2 <= end:
                            positions.add(p2)

    return sorted(positions)


# ---------------------------------------------------------------------------
# analyze_bridge  (JS: qz)
# ---------------------------------------------------------------------------

def analyze_bridge(problem: dict, design: dict, trace: list | None = None) -> AnalysisResult:
    """Main entry point. Returns AnalysisResult.

    If `trace` is a list, one dict per load position is appended to it:
    {"front_m", "axle_xs", "ratios": {member/panel id: worst ratio}, "worst": limit}
    (used only for the TUI animation).
    """
    validation = validate_design(design, problem)
    issues_raw: list[Any] = validation["issues"]
    # issues may be strings or dicts; normalise to strings
    issues: list[str] = [
        (x["message"] if isinstance(x, dict) else str(x)) for x in issues_raw
    ]
    cost: float = validation.get("cost") or 0.0

    if not validation.get("design"):
        return AnalysisResult(passed=False, valid=False,
                              first_failure=None, cost=cost, issues=issues)

    # Build combined node and member lists
    all_base_nodes = _all_nodes(problem)
    all_nodes = all_base_nodes + list(validation["design"]["nodes"])
    all_members = list(problem["fixedMembers"]) + list(validation["design"]["members"])
    nmap = {n["id"]: n for n in all_nodes}
    deck_nodes = problem["deckNodes"]
    n_panels = len(deck_nodes) - 1
    profiles = problem["profiles"]

    # Self-weight force vector (all zeros, then fill)
    n_nodes = len(all_nodes)
    f_sw = np.zeros(2 * n_nodes)
    nidx = {n["id"]: i for i, n in enumerate(all_nodes)}

    # Member self-weight (evenly split to end nodes)
    g = problem["gravity_m_s2"]
    for m in all_members:
        ia, ib = nidx[m["a"]], nidx[m["b"]]
        p = profiles[m["profile"]]
        sw = _dist(nmap[m["a"]], nmap[m["b"]]) * p["A_m2"] * p["density_kg_m3"] * g
        f_sw[2 * ia + 1] -= sw / 2
        f_sw[2 * ib + 1] -= sw / 2

    # Deck dead load (panel by panel to deck nodes)
    for panel_i in range(n_panels):
        dn_a = deck_nodes[panel_i]
        dn_b = deck_nodes[panel_i + 1]
        panel_len = dn_b["x_m"] - dn_a["x_m"]
        dead = problem["deck"]["deadLoad_N_m"] * panel_len / 2
        ia = nidx[dn_a["id"]]
        ib = nidx[dn_b["id"]]
        f_sw[2 * ia + 1] -= dead
        f_sw[2 * ib + 1] -= dead

    # Euler lengths
    euler = compute_euler_lengths(all_nodes, all_members, problem)

    # Build solver – raises if structure is unstable
    try:
        solver = build_solver(all_nodes, all_members, profiles, problem["supports"])
    except RuntimeError as exc:
        return AnalysisResult(
            passed=False, valid=True,
            first_failure=None, cost=cost,
            issues=issues + [str(exc)],
        )

    # EI for deck panels
    deck_EI = problem["deck"]["E_Pa"] * problem["deck"]["I_m4"]
    deck_dload = problem["deck"]["deadLoad_N_m"]

    first_failure = None
    n_frames = 0

    # Load sweep
    try:
        for front_m in _sample_positions(problem):
            axle_xs = [front_m - ax["offset_m"] for ax in problem["axles"]]

            # Build force vector for this position
            f = f_sw.copy()
            # Per-panel point load collections
            panel_loads: list[list[dict]] = [[] for _ in range(n_panels)]

            for ax_idx, ax in enumerate(problem["axles"]):
                ax_x = axle_xs[ax_idx]
                if ax_x < 0 or ax_x > problem["span_m"]:
                    continue
                # Find panel
                panel = -1
                for pi in range(n_panels - 1, -1, -1):
                    if ax_x >= deck_nodes[pi]["x_m"]:
                        panel = pi
                        break
                if panel < 0:
                    panel = 0
                # Clamp to last panel if at right end
                if panel > n_panels - 1:
                    panel = n_panels - 1

                dn_a = deck_nodes[panel]
                dn_b = deck_nodes[panel + 1]
                span_p = dn_b["x_m"] - dn_a["x_m"]
                d = (ax_x - dn_a["x_m"]) / span_p  # fractional position in panel
                ia = nidx[dn_a["id"]]
                ib = nidx[dn_b["id"]]
                f[2 * ia + 1] -= ax["load_N"] * (1 - d)
                f[2 * ib + 1] -= ax["load_N"] * d
                panel_loads[panel].append({
                    "x_m": ax_x - dn_a["x_m"],
                    "force_N": ax["load_N"],
                })

            # Solve
            sol = solver(f)
            u = sol["u"]

            # Collect limit checks
            limits: list[dict] = []

            # Member checks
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
                limits.append({"kind": kind, "id": m["id"],
                                "value": abs(force), "capacity": cap,
                                "ratio": ratio})

            # Deck panel checks
            for pi in range(n_panels):
                dn_a = deck_nodes[pi]
                dn_b = deck_nodes[pi + 1]
                ia = nidx[dn_a["id"]]
                ib = nidx[dn_b["id"]]
                panel_span = dn_b["x_m"] - dn_a["x_m"]
                dy0 = float(u[2 * ia + 1])
                dy1 = float(u[2 * ib + 1])
                ba = beam_analysis(panel_span, deck_EI, deck_dload,
                                   panel_loads[pi], dy0, dy1)
                pid = f"p{pi}"
                dk = problem["deck"]
                limits.append({"kind": "deck_moment", "id": pid,
                                "value": ba["maxMoment"],
                                "capacity": dk["momentCapacity_Nm"],
                                "ratio": ba["maxMoment"] / dk["momentCapacity_Nm"]})
                limits.append({"kind": "deck_shear", "id": pid,
                                "value": ba["maxShear"],
                                "capacity": dk["shearCapacity_N"],
                                "ratio": ba["maxShear"] / dk["shearCapacity_N"]})
                limits.append({"kind": "deflection", "id": pid,
                                "value": ba["maxDeflection"],
                                "capacity": problem["maxDeflection_m"],
                                "ratio": ba["maxDeflection"] / problem["maxDeflection_m"]})

            limits.sort(key=lambda x: -x["ratio"])
            worst = limits[0]
            if trace is not None:
                ratios: dict[str, float] = {}
                for lim in limits:
                    ratios[lim["id"]] = max(ratios.get(lim["id"], 0.0), lim["ratio"])
                trace.append({"front_m": front_m, "axle_xs": axle_xs, "ratios": ratios, "worst": worst})
            if first_failure is None and worst["ratio"] > 1 + 1e-9:
                first_failure = {
                    "frame": n_frames,
                    "front_m": front_m,
                    "limit": worst,
                }
            n_frames += 1

    except RuntimeError as exc:
        return AnalysisResult(
            passed=False, valid=True,
            first_failure=None, cost=cost,
            issues=issues + [str(exc)],
        )

    passed = first_failure is None
    return AnalysisResult(
        passed=passed,
        valid=True,
        first_failure=first_failure,
        cost=cost,
        issues=issues,
    )
