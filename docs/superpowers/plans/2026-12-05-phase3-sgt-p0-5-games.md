# Phase 3：Simon Tatham 精选 P0（5 款）与专属 3D 场景 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 以纯 Python 洁净实现 `blackbox`、`bridges`、`loopy`、`dominosa`、`guess` 5 款 SGT P0 谜题（含严格唯一解/观测等价校验、三档生成器、ASCII/Rich 渲染与 5 个专属 Three.js 3D 场景），冻结 `official v0.3`（累计 **351 题**）。

**Architecture:** 复用 `GamePlugin`/`GameInstance` 协议、`games/_solvers/`（`exact_cover.py`、`union_find.py`）、`tests/games/contract.py` 与前端 `GameSceneRenderer`。规则参考 Simon Tatham's Portable Puzzle Collection（MIT）公开文档，不复制 C 源码。

**Tech Stack:** Python >= 3.11（stdlib + `numpy`）、TypeScript + Three.js（Vite）。

**Spec:** [docs/superpowers/specs/2026-12-04-puregamebenchmark-upgrade-design.md](../specs/2026-12-04-puregamebenchmark-upgrade-design.md)（前置：[Phase 2 Plan](./2026-12-05-phase2-classic-5-games.md)）

## Global Constraints

- 纯 Python 洁净实现，零 C/WASM 依赖；生成器搜索循环内直接检查 `deadline_mono` 与 `max_attempts`。
- 隐藏信息游戏（`blackbox`、`guess`）绝不在终局前泄露隐藏原子或目标密码。
- `bridges`、`loopy`、`dominosa` 的 `verify_puzzle` 必须验证**严格唯一解**（`count_solutions(limit=2) == 1`）。
- 每款严格 9 `easy` + 9 `medium` + 9 `hard` = 27 题，全部附可执行 `witness` 通过 `verify-suite`。

## Review Focus

1. **`blackbox` 边界折射与观测等价误判**：原子紧贴边界导致射入即 `REFLECT`、双原子夹角 180° 反射、`submit()` 提交另一组观测完全等价的原子被误判失败，以及答错后未立即终局（固定在 **Task 1** 测试）。
2. **`bridges` 交叉桥与孤立连通分量**：度数全部满足但存在交叉桥或分成两个不连通岛群被误判 `solved`（固定在 **Task 2** 测试）。
3. **`loopy` 多环与分支**：所有数字线索满足但存在两条分离小环（非单一闭合回路）或度数=3/4 分叉被误判 `solved`（固定在 **Task 3** 测试）。
4. **`dominosa` 重复骨牌对**：相邻配对铺满棋盘但出现两张 `(1,2)` 骨牌（或 `(1,2)` 与 `(2,1)` 视为不同）（固定在 **Task 4** 测试）。
5. **`guess` 重复色反馈计数错误**：秘密码 `[R, R, G, B]` 猜 `[R, G, R, R]` 时 `white` 重复计入已匹配 `black` 的槽位（固定在 **Task 5** 测试）。

---

### Task 1: `blackbox`（黑盒激光，隐藏信息 + 单次 `submit` 终局）

**Files:**
- Create: `src/puregamebench/games/blackbox/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_blackbox.py`

**Interfaces:**
- Produces: `BlackBoxPlugin`（ID `"blackbox"`，`has_hidden_state=True`，工具 `fire(ports: list[str])`、`toggle_guess(r, c)`、`submit(atoms: list[list[int]])`；**`submit()` 单次终局**，答错立即 `failed_final_attempt`；激光射线帧附完整路径点供 3D 发光动画）。

- [ ] **Step 1: Write failing `tests/games/test_blackbox.py`**
  覆盖：`assert_plugin_contract`；直击 `HIT`、边角斜邻立即 `REFLECT`、90° 偏转 `DETOUR -> EXIT:<port>`、双原子 180° 反射；两组不同但全端口激光签名一致的原子集 `submit()` 均判 `solved`（Review Focus #1）；答错 `submit()` 立即 `failed_final_attempt`；`hard`（8×8, 5–6 原子）强制检查最大射线预算；隐藏原子绝不提前泄露。三档：`easy`（5×5, 3 原子）、`medium`（7×7, 4–5 原子）、`hard`（8×8, 5–6 原子）。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_blackbox.py -v`
- [ ] **Step 3: Implement `games/blackbox/` 4 文件**
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_blackbox.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python blackbox with observational equivalence"`

---

### Task 2: `bridges`（数桥 / Hashiwokakero，唯一解 + 全局单连通）

**Files:**
- Create: `src/puregamebench/games/bridges/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_bridges.py`

**Interfaces:**
- Produces: `BridgesPlugin`（ID `"bridges"`，工具 `set_bridge(bridges: [{r1,c1,r2,c2,count:0|1|2}])`；复用 `UnionFind` 验全局单连通；`verify_puzzle` 验唯一解）。

- [ ] **Step 1: Write failing `tests/games/test_bridges.py`**
  覆盖：`assert_plugin_contract`；斜向/跨越中间岛/与现有桥交叉被拒绝；度数全满但分成 2 个连通分量时 `is_solved == False`（Review Focus #2）；双解棋盘被 `verify_puzzle` 拒绝。三档：`easy`（7×7, 8–12 岛）、`medium`（9×9, 14–20 岛）、`hard`（11×11, 22–30 岛）。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_bridges.py -v`
- [ ] **Step 3: Implement `games/bridges/` 4 文件**（随机无交叉连通生成树+双桥构造 + 约束传播/回溯求解器 `limit=2`）
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_bridges.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python bridges (Hashiwokakero) with unique solver"`

---

### Task 3: `loopy`（数回 / Slitherlink，矩形网 + 唯一单环）

**Files:**
- Create: `src/puregamebench/games/loopy/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_loopy.py`

**Interfaces:**
- Produces: `LoopyPlugin`（ID `"loopy"`，边标识 `h(r,c)` / `v(r,c)`，工具 `set_edges(edges: [{type:"h"|"v", r, c, state:"on"|"off"|"clear"}])`；`verify_puzzle` 验唯一单闭合回路）。

- [ ] **Step 1: Write failing `tests/games/test_loopy.py`**
  覆盖：`assert_plugin_contract`；满足全部数字线索但构成两条独立小环或含度数=3 顶点时 `is_solved == False`（Review Focus #3）；多解删线索反例被 `verify_puzzle` 拒绝。三档：`easy`（5×5）、`medium`（7×7）、`hard`（8×8~9×9）。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_loopy.py -v`
- [ ] **Step 3: Implement `games/loopy/` 4 文件**（单连通格块随机扩展取外边界生成单环 + 贪心删线索 + 顶点度/早闭环剪枝回溯 `limit=2`）
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_loopy.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python loopy (Slitherlink) with unique solver"`

---

### Task 4: `dominosa`（多米诺配对，唯一解）

**Files:**
- Create: `src/puregamebench/games/dominosa/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_dominosa.py`

**Interfaces:**
- Produces: `DominosaPlugin`（ID `"dominosa"`，工具 `place_domino(pairs: [{r1,c1,r2,c2}])`、`remove_domino(pairs: [...])`；牌对无序规范化 `(min(a,b), max(a,b))`）。

- [ ] **Step 1: Write failing `tests/games/test_dominosa.py`**
  覆盖：`assert_plugin_contract`；非正交相邻或占用已铺格拒绝；`(1,2)` 与 `(2,1)` 视为重复骨牌对（Review Focus #4）；复用 `exact_cover.py` / MRV 拒绝多解棋盘。三档：`easy`（`N=3`, 4×5）、`medium`（`N=4`, 5×6）、`hard`（`N=6`, 7×8）。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_dominosa.py -v`
- [ ] **Step 3: Implement `games/dominosa/` 4 文件**
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_dominosa.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python dominosa with unique-solution generator"`

---

### Task 5: `guess`（Mastermind 猜色，隐藏信息）

**Files:**
- Create: `src/puregamebench/games/guess/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_guess.py`

**Interfaces:**
- Produces: `GuessPlugin`（ID `"guess"`，`has_hidden_state=True`，工具 `guess(code: list[str])` 返回 `(exact_black, color_only_white)`；最多 10 次）。

- [ ] **Step 1: Write failing `tests/games/test_guess.py`**
  覆盖：`assert_plugin_contract`；重复色精确计分（secret `[R,R,G,B]` vs guess `[R,G,R,R]` → `black=1, white=2`，Review Focus #5）；10 次未猜中记 `out_of_steps`；秘密码绝不提前泄露。三档：`easy`（4 位 6 色，是否允许重复在 prompt 明示）、`medium`（5 位 7 色，允许重复）、`hard`（6 位 8 色，允许重复）。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_guess.py -v`
- [ ] **Step 3: Implement `games/guess/` 4 文件**
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_guess.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python guess (Mastermind)"`

---

### Task 6: 5 款专属 Three.js 3D 场景 & 冻结 `official v0.3`（351 题）

**Files:**
- Create: `web/src/scenes/{blackbox,bridges,loopy,dominosa,guess}.ts`
- Modify: `web/src/scenes/registry.ts`
- Create: `suites/official/{blackbox,bridges,loopy,dominosa,guess}.json`
- Modify: `suites/official/manifest.json`（升级至 `v0.3`，保持前 8 款哈希不变）

- [ ] **Step 1: Implement 5 `GameSceneRenderer` scenes**（半透明黑盒+发光激光折反射动画与原子显形、海面孤岛+单双桥搭建、编号立柱+发光霓虹回路脉冲、象牙骨牌扣合+冲突警示、立体密码架+彩色棋子与黑白反馈钉）。
- [ ] **Step 2: Register scenes & verify frontend build**
  Run: `cd web && npx tsc --noEmit && npm test && npm run build`
  Expected: Exit 0。
- [ ] **Step 3: Generate 5 new official suites & freeze `v0.3` (351 puzzles)**
  Run: `pgb generate --games blackbox,bridges,loopy,dominosa,guess --freeze-official --force --suite-version v0.3 --seed 20261205 && pgb verify-suite --suite official`
  Expected: Exit 0，13 款 × 27 = **351 题**全部校验通过。
- [ ] **Step 4: Run full pytest suite & commit**
  Run: `pytest tests/ -v`
  Expected: All PASS.
  Run: `git commit --only web/src/scenes suites/official -m "feat(phase3): add 5 SGT P0 3D scenes and freeze official suite v0.3 (351 puzzles)"`
