# Phase 2：经典 5 款纯 Python 游戏与专属 3D 场景 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 沉淀公共纯 Python 求解工具 `games/_solvers/`，新增 `sudoku`、`minesweeper`、`freecell`、`klotski`、`tangram` 5 款游戏（含唯一解/无猜测/可解三档生成器、ASCII/Rich 渲染、专属 Three.js 3D 场景与契约测试），冻结 `official v0.2`（累计 **216 题**）。

**Architecture:** 复用 Phase 1 锁定的 `GamePlugin` / `GameInstance` / `StepBudget` 协议、`tests/games/contract.py` 契约套件与前端 `GameSceneRenderer` 注册表。所有 5 款游戏零 C 依赖，统一左上角 `(0, 0)`、`(row, col)` 0-indexed 坐标与英文 `tool-use` 提示词。

**Tech Stack:** Python >= 3.11（stdlib + `numpy`）、TypeScript + Three.js（Vite）。

**Spec:** [docs/superpowers/specs/2026-12-04-puregamebenchmark-upgrade-design.md](../specs/2026-12-04-puregamebenchmark-upgrade-design.md)（前置：[Phase 1 Plan](./2026-12-05-phase1-core-and-existing-games.md)）

## Global Constraints

- 全部纯 Python（`engine.py` 仅依赖 stdlib、`numpy`、`games/_solvers/`），零 C/WASM 依赖。
- 生成器搜索循环内必须显式检查单调时钟 `deadline_mono` 与 `max_attempts`。
- `official` 每款严格 9 `easy` + 9 `medium` + 9 `hard` = 27 题，全部附可执行 `witness` 且通过 `pgb verify-suite --suite official`。
- 隐藏信息游戏（`minesweeper`）的 `initial_message()`、`feedback`、`render_ascii()`、`snapshot(reveal_secret=False)` **绝不泄露**真实雷位。
- 默认超时参考 `easy: 600s / medium: 900s / hard: 1800s`，按实际游戏设定初版 `LevelLimits`（在 Phase 4 冻结 `v1.0` 前校准）。

## Review Focus

1. **`sudoku` 多解漏网**：挖洞只验证“至少 1 解”而非“解数 == 1”（固定在 **Task 2** 双解反例测试）。
2. **`minesweeper` 首开泄露与纯猜局面**：未翻开前雷位泄露给 snapshot，或生成需 50/50 盲猜的棋盘（固定在 **Task 3** 逻辑求解器 + 信息泄露测试）。
3. **`freecell` 超长列移动与隐式回收**：未按空当+空列上限校验 `count`，或静默自动回收改变牌面状态（固定在 **Task 4** 测试）。
4. **`klotski` 越界/穿块移动**：多步滑动穿过其他木块或曹操 2×2 块未精确到达底部出口就误判通关（固定在 **Task 5** 测试）。
5. **`tangram` 浮点精度误判与非法翻转**：45° 旋转含 `√2` 坐标导致相邻边误报重叠/缝隙，或非平行四边形块被允许 `flipped=True`（固定在 **Task 1 & Task 6** `Q(√2)` 精确算术测试）。

---

### Task 1: 公共纯 Python 求解工具 `games/_solvers/`

**Files:**
- Create: `src/puregamebench/games/_solvers/__init__.py`
- Create: `src/puregamebench/games/_solvers/exact_cover.py`（DLX / 精确覆盖，支持 `count_solutions(limit=2)`）
- Create: `src/puregamebench/games/_solvers/union_find.py`（并查集，供 Phase 3 `bridges`/`loopy` 复用）
- Create: `src/puregamebench/games/_solvers/exact_sqrt2.py`（`Q(√2)` 精确半整数/有理数 `a + b√2`、45° 精确旋转矩阵、规范字符串 `"2+s2"`/`"1.5"` 解析、多边形面积/交叠/全覆盖判定）
- Test: `tests/games/test_solvers.py`

**Interfaces:**
- Produces: `solve_exact_cover(columns, rows, limit=2, deadline_mono=None) -> list[list[int]]`、`UnionFind`、`QSqrt2`（支持 `+ - * / < == hash`、`parse_qsqrt2(s)`、`format_qsqrt2()`）、`rotate45(pt, steps)`、`polygons_overlap_interior(poly_a, poly_b) -> bool`、`union_equals_target(pieces, target) -> tuple[bool, dict]`。

- [ ] **Step 1: Write failing tests in `tests/games/test_solvers.py`**
  覆盖：精确覆盖 0 解 / 唯一解 / >=2 解截断；`QSqrt2` 旋转 8 次 45° 严格等于原点（零误差）；两个仅共享边或顶点的三角形 `polygons_overlap_interior == False`，真正重叠返回 `True`；标准 7 巧板拼正方形 `union_equals_target == (True, ...)`。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_solvers.py -v`
- [ ] **Step 3: Implement `exact_cover.py`, `union_find.py`, `exact_sqrt2.py`**
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_solvers.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(solvers): add pure-Python DLX, UnionFind, and exact Q(sqrt2) geometry"`

---

### Task 2: `sudoku`（数独）

**Files:**
- Create: `src/puregamebench/games/sudoku/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_sudoku.py`

**Interfaces:**
- Produces: `SudokuPlugin`（ID `"sudoku"`，工具 `set_cells(moves: [{r,c,v}])`、`clear_cells(cells: [[r,c]])`；固定提示格不可覆写；`verify_puzzle` 强制 `unique == True`）。

- [ ] **Step 1: Write failing `tests/games/test_sudoku.py`**
  覆盖：`assert_plugin_contract`；覆写给定提示格报错不改状态；双解棋盘被 `verify_puzzle` 拒绝（Review Focus #1）；人类逻辑分级器确认 `easy`（仅 Naked/Hidden Singles）、`medium`（含 Pointing/Pairs/Triples）、`hard`（含 X-Wing/XY-Wing 或受控分支深度）单调分层。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_sudoku.py -v`
- [ ] **Step 3: Implement `games/sudoku/` 4 文件**（复用 `exact_cover.py` `limit=2` 验唯一解）
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_sudoku.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python sudoku with graded unique-solution generator"`

---

### Task 3: `minesweeper`（扫雷，隐藏信息 + 无猜测）

**Files:**
- Create: `src/puregamebench/games/minesweeper/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_minesweeper.py`

**Interfaces:**
- Produces: `MinesweeperPlugin`（ID `"minesweeper"`，`has_hidden_state=True`，工具 `reveal(cells)`、`flag(cells)`、`unflag(cells)`；首格预先安全展开 0 邻雷连通区；触雷立即 `failed_final_attempt` 并记 `extra_metrics["hit_mine"] = [r, c]`）。

- [ ] **Step 1: Write failing `tests/games/test_minesweeper.py`**
  覆盖：`assert_plugin_contract`；未终局时 `snapshot(reveal_secret=False)`、`render_ascii()`、`feedback` 绝不含雷位（Review Focus #2），`public_secret_truth()` 返回完整雷图；触雷立即终局且 `StepBudget` 阻止继续翻开后续格；集合差分逻辑求解器验证三档（`easy` 8×8/10雷、`medium` 12×12/24雷、`hard` 16×16/45雷）全程**无需纯猜**。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_minesweeper.py -v`
- [ ] **Step 3: Implement `games/minesweeper/` 4 文件**
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_minesweeper.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add no-guess pure-Python minesweeper"`

---

### Task 4: `freecell`（空当接龙）

**Files:**
- Create: `src/puregamebench/games/freecell/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_freecell.py`

**Interfaces:**
- Produces: `FreeCellPlugin`（ID `"freecell"`，短码 `C0..C7`、`F0..F3`、`H0..H3`；工具 `move(moves: [{src, dst, count?}])`、`auto_move_foundations()`；**关闭隐式自动回收**）。

- [ ] **Step 1: Write failing `tests/games/test_freecell.py`**
  覆盖：`assert_plugin_contract`；超能力移动（`count > (1 + empty_freecells) * 2**empty_non_target_cols`）被拒绝；普通 `move()` 后**不**隐式把安全牌送入 `H0..H3`（Review Focus #3）；显式 `auto_move_foundations()` 正确推进；三档牌量：`easy` 24 张（6/花色）、`medium` 36 张（9/花色）、`hard` 52 张（标准），均带启发式求解器验证的 `witness`。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_freecell.py -v`
- [ ] **Step 3: Implement `games/freecell/` 4 文件**
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_freecell.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python freecell with solvable deal generator"`

---

### Task 5: `klotski`（华容道）

**Files:**
- Create: `src/puregamebench/games/klotski/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_klotski.py`

**Interfaces:**
- Produces: `KlotskiPlugin`（ID `"klotski"`，4×5 棋盘，工具 `move(moves: [{piece, dir, steps?}])`；状态去重 BFS 验证精确最短步数：`easy` 12–25、`medium` 30–55、`hard` 65–120）。

- [ ] **Step 1: Write failing `tests/games/test_klotski.py`**
  覆盖：`assert_plugin_contract`；滑块穿块/越界拒绝（Review Focus #4）；仅当 2×2 主块精确落于底部出口 `(3, 1)` 才判 `solved`；三档生成题 BFS 最短步数落入对应区间且不重叠。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_klotski.py -v`
- [ ] **Step 3: Implement `games/klotski/` 4 文件**（BFS 使用形状规范化对称哈希加速去重）
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_klotski.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python klotski with BFS-graded generator"`

---

### Task 6: `tangram`（七巧板，精确 `Q(√2)` + 草稿态）

**Files:**
- Create: `src/puregamebench/games/tangram/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_tangram.py`

**Interfaces:**
- Produces: `TangramPlugin`（ID `"tangram"`，工具 `place(pieces: [{id, x, y, angle, flipped?}])`、`remove(ids)`、`submit()`；`place()` 允许临时重叠/越界作为草稿；`submit()` 最多 **3 次**，第 3 次仍错记 `failed_final_attempt`；`easy` 固定 **4~5 块子集**，`medium` 7 块多角凹凸，`hard` 7 块紧凑/近凸）。

- [ ] **Step 1: Write failing `tests/games/test_tangram.py`**
  覆盖：`assert_plugin_contract`；非 45° 倍数角度或对非平行四边形传 `flipped=True` 报错（Review Focus #5）；`place()` 临时重叠允许保留草稿；`submit()` 失败 2 次后仍可修正、第 3 次通过返回 `solved`、第 3 次失败返回 `failed_final_attempt`；`easy` 题块数严格 `4 <= len(pieces) <= 5`，`medium`/`hard` 严格 `== 7`。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_tangram.py -v`
- [ ] **Step 3: Implement `games/tangram/` 4 文件**（复用 `exact_sqrt2.py`）
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_tangram.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add exact Q(sqrt2) pure-Python tangram"`

---

### Task 7: 5 款专属 Three.js 3D 场景 & 冻结 `official v0.2`（216 题）

**Files:**
- Create: `web/src/scenes/{sudoku,minesweeper,freecell,klotski,tangram}.ts`
- Modify: `web/src/scenes/registry.ts`（注册 5 个新场景）
- Create: `suites/official/{sudoku,minesweeper,freecell,klotski,tangram}.json`
- Modify: `suites/official/manifest.json`（升级至 `v0.2`，保留 `v0.1` 原 3 款题面与 SHA-256 不变）

- [ ] **Step 1: Implement 5 `GameSceneRenderer` scenes**（对齐 Spec §9.1：大理石浮雕数独、立体草坪下沉波纹扫雷（支持终局/真值开关揭雷）、绿绒牌桌弧线飞牌空当接龙、红木雕纹滑块华容道、亚克力多边形+剪影凹槽七巧板）。
- [ ] **Step 2: Register scenes & verify frontend build**
  Run: `cd web && npx tsc --noEmit && npm test && npm run build`
  Expected: Exit 0。
- [ ] **Step 3: Generate 5 new official suites & freeze `v0.2` (216 puzzles)**
  Run: `pgb generate --games sudoku,minesweeper,freecell,klotski,tangram --freeze-official --force --suite-version v0.2 --seed 20261205 && pgb verify-suite --suite official`
  Expected: Exit 0，8 款 × 27 = **216 题**全部校验通过（且 `sokoban`/`cube`/`bridge_lab` 哈希与 `v0.1` 一致）。
- [ ] **Step 4: Run full pytest suite & commit**
  Run: `pytest tests/ -v`
  Expected: All PASS.
  Run: `git commit --only web/src/scenes suites/official -m "feat(phase2): add 5 classic 3D scenes and freeze official suite v0.2 (216 puzzles)"`
