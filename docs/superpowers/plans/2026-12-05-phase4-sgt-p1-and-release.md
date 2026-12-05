# Phase 4：Simon Tatham 精选 P1（3 款）、`official v1.0` 冻结与开源收口 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 以纯 Python 洁净实现 `pattern`、`flip`、`pegs` 3 款 SGT P1 游戏与专属 Three.js 3D 场景，校准并锁定全部 16 款 `LevelLimits`（`rules_version = "1.0"`），冻结 `official v1.0`（**432 题**），实测 `pgb generate` 全量耗时，补齐可选旧结果导入与开源文档，完成仓库外 wheel 最终验收。

**Architecture:** 延续 Phase 1–3 的 `GamePlugin` 与 `GameSceneRenderer` 契约。重点保证 `pattern` 严格唯一解、`flip` 精确最小按键数（满秩或零空间维数 `<= 12` 陪集枚举）、`pegs` 逆向逆跳 100% 可解。

**Tech Stack:** Python >= 3.11（stdlib + `numpy`）、TypeScript + Three.js（Vite）。

**Spec:** [docs/superpowers/specs/2026-12-04-puregamebenchmark-upgrade-design.md](../specs/2026-12-04-puregamebenchmark-upgrade-design.md)（前置：[Phase 3 Plan](./2026-12-05-phase3-sgt-p0-5-games.md)）

## Global Constraints

- 全部纯 Python 洁净实现，零 C/WASM 依赖；生成器搜索循环直接检查 `deadline_mono` 与 `max_attempts`。
- `official v1.0` 严格 **16 款 × 27 题 = 432 题**（144 `easy` / 144 `medium` / 144 `hard`，满分 **864 分**），全部带可执行 `witness` 与 SHA-256 `manifest.json`。
- 全量 `pgb generate` 耗时目标（1–2 分钟）须在明确硬件与固定种子下**实测记录**，不做未经验证的断言。
- 不涉及线上部署与发布托管。

## Review Focus

1. **`pattern` 空行线索 `[0]` 与多解棋盘**：全空白行线索表示错误或 DP 线求解器未做 `limit=2` 回溯导致放过双解 2×2 棋盘格（固定在 **Task 1** 测试）。
2. **`flip` 奇异矩阵误算最小按键数**：5×5 标准 Lights Out 矩阵在 GF(2) 上秩为 23（零空间维数 2，共 4 解），直接取高斯消元特解可能不是最少按键数（固定在 **Task 2** 精确陪集枚举测试）。
3. **`pegs` 越界/无子可吃/斜跳**：跳过空格、跳入已有弹珠格或对角线跳被误放行（固定在 **Task 3** 测试）。
4. **16 款 3D 场景注册遗漏**：Python `GameRegistry` 与前端 `web/src/scenes/registry.ts` 游戏 ID 集合不一致（固定在 **Task 4** 交叉一致性测试）。
5. **旧 `results/*.json` 导入重复与缺回放标记**：重复运行 `pgb db import-legacy` 产生重复 run 或把无 3D 回放记录标成 `has_replay=true`（固定在 **Task 5** 测试）。

---

### Task 1: `pattern`（数织 / Nonogram，唯一解）

**Files:**
- Create: `src/puregamebench/games/pattern/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_pattern.py`

**Interfaces:**
- Produces: `PatternPlugin`（ID `"pattern"`，工具 `set_cells(cells: [{r, c, state:"fill"|"empty"|"clear"}])`；全空行/列规范线索为 `[0]`；`verify_puzzle` 验唯一解）。

- [ ] **Step 1: Write failing `tests/games/test_pattern.py`**
  覆盖：`assert_plugin_contract`；全空行线索为 `[0]`；2×2 棋盘格 `[[1,0],[0,1]]`（线索全 `[1]`）被 `verify_puzzle` 拒绝为多解（Review Focus #1）；三档：`easy`（5×5~7×7 纯线求解）、`medium`（10×10 纯线求解）、`hard`（12×12~15×15 深层线求解/轻度分支）。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_pattern.py -v`
- [ ] **Step 3: Implement `games/pattern/` 4 文件**（程序化对称/连通像素图案生成 + DP 逐行/逐列线求解器 + MRV 回溯 `limit=2`）
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_pattern.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python pattern (Nonogram) with DP unique solver"`

---

### Task 2: `flip`（翻转点灯 / Lights Out，GF(2) 精确最小按键）

**Files:**
- Create: `src/puregamebench/games/flip/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_flip.py`

**Interfaces:**
- Produces: `FlipPlugin`（ID `"flip"`，工具 `press(cells: list[list[int]])`；题面显式给出翻转邻域/每格规则矩阵；GF(2) 求解器采用满秩矩阵或限制 `nullity <= 12` 精确枚举 `2**nullity` 陪集求最小汉明权重解）。

- [ ] **Step 1: Write failing `tests/games/test_flip.py`**
  覆盖：`assert_plugin_contract`；5×5 标准十字 Lights Out（`nullity == 2`）已知最小解用例验证求解器返回最小汉明权重而非任意特解（Review Focus #2）；`nullity > 12` 的随机规则矩阵被生成器拒绝重采样；非标准邻域矩阵在 `initial_message()` 清晰展示。三档：`easy`（4×4 标准十字）、`medium`（5×5 标准十字或 4×4 自定义邻域）、`hard`（5×5~6×6 每格/全局非标准规则）。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_flip.py -v`
- [ ] **Step 3: Implement `games/flip/` 4 文件**（整数位掩码 GF(2) 高斯消元）
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_flip.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python flip with exact GF(2) min-press solver"`

---

### Task 3: `pegs`（独立钻石跳棋，逆向逆跳 100% 可解）

**Files:**
- Create: `src/puregamebench/games/pegs/{__init__,engine,generator,render,plugin}.py`
- Test: `tests/games/test_pegs.py`

**Interfaces:**
- Produces: `PegsPlugin`（ID `"pegs"`，工具 `jump(moves: [{r, c, dir:"U"|"D"|"L"|"R"}])`；无合法跳跃且剩余 `> 1` 颗子立即判 `deadlock`；目标残子位置精确匹配且仅剩 1 颗判 `solved`）。

- [ ] **Step 1: Write failing `tests/games/test_pegs.py`**
  覆盖：`assert_plugin_contract`；跳过空格/跳入非空/越界/斜向均拒绝（Review Focus #3）；剩 2 颗孤立子判 `deadlock`；从目标残子逆向执行 `K` 步合法逆跳的逆序 `witness` 100% 通关。三档：`easy`（5×5 十字/小盘，8–10 步）、`medium`（7×7 盘，14–18 步）、`hard`（7×7 英式/欧式，22–31 步）。
- [ ] **Step 2: Run & verify fail** — `pytest tests/games/test_pegs.py -v`
- [ ] **Step 3: Implement `games/pegs/` 4 文件**
- [ ] **Step 4: Run & verify pass** — `pytest tests/games/test_pegs.py -v`
- [ ] **Step 5: Commit** — `git commit --only ... -m "feat(games): add pure-Python pegs (Peg Solitaire) with reverse-jump generator"`

---

### Task 4: 3 款专属 Three.js 3D 场景 + 16 游戏交叉一致性测试 + 冻结 `official v1.0`（432 题）

**Files:**
- Create: `web/src/scenes/{pattern,flip,pegs}.ts`
- Modify: `web/src/scenes/registry.ts`
- Create: `tests/games/test_all_games_registry.py`（核对 16 款游戏 ID、前后端注册表一致、满分 `16*54 = 864`）
- Create: `suites/official/{pattern,flip,pegs}.json`
- Modify: `suites/official/manifest.json`（冻结 **`v1.0`**，`rules_version = "1.0"`）

- [ ] **Step 1: Implement 3 `GameSceneRenderer` scenes**（3D 体素画板浮雕 `pattern`、悬浮双面斜角磁砖 180° 同步翻转 `flip`、实木凹槽棋盘+弹珠抛物线跳跃收子 `pegs`）。
- [ ] **Step 2: Write `tests/games/test_all_games_registry.py` verifying all 16 game IDs match `web/src/scenes/registry.ts` (Review Focus #4)**
- [ ] **Step 3: Calibrate & lock `LevelLimits` (`rules_version = "1.0"`), build `web/dist`, freeze `official v1.0` (432 puzzles)**
  Run:
  ```bash
  cd web && npx tsc --noEmit && npm test && npm run build && cd ..
  pgb generate --games pattern,flip,pegs --freeze-official --force --suite-version v1.0 --seed 20261205
  pgb verify-suite --suite official
  ```
  Expected: Exit 0，**16 款 × 27 = 432 题**（144/144/144）全量校验通过。
- [ ] **Step 4: Benchmark full `custom` generation speed on concrete hardware + fixed seed**
  Run: `time pgb generate --games all --per-tier 9 --seed 12345 && pgb verify-suite --suite custom`
  Expected: 记录 CPU 型号、核数、Python 版本、种子 `12345` 与实测秒数（写入 `docs/architecture.md`）。
- [ ] **Step 5: Commit** — `git commit --only web/src/scenes suites/official tests/games/test_all_games_registry.py -m "feat(phase4): add SGT P1 3D scenes and freeze official suite v1.0 (432 puzzles)"`

---

### Task 5: 可选 `pgb db import-legacy`、开源文档与最终 Wheel 全量验收

**Files:**
- Modify: `src/puregamebench/storage/db.py` & `src/puregamebench/cli.py`（`schema_meta` 升级至 v2 增加 `level_attempts.has_replay INTEGER NOT NULL DEFAULT 1`，新增 `pgb db import-legacy --dir <path>`，幂等去重并标 `has_replay = 0`）
- Create: `docs/architecture.md`（架构图、依赖边界、新增游戏插件指南、`pgb generate` 实测耗时）
- Create: `docs/game-specs.md`（16 款游戏规则、坐标、tool schema 与默认 `LevelLimits` 速查，致谢 Simon Tatham's Portable Puzzle Collection MIT）
- Modify: `README.md`（清晰总览、16 款游戏表、快速开始、`pgb` CLI、双题库与 Leaderboard/3 路并行回放说明）
- Test: `tests/storage/test_legacy_import.py`

- [ ] **Step 1: Write failing `tests/storage/test_legacy_import.py`**（断言导入旧 `results/*.json` 标 `has_replay=false`，重复导入幂等不产生重复行，Review Focus #5）。
- [ ] **Step 2: Run & verify fail** — `pytest tests/storage/test_legacy_import.py -v`
- [ ] **Step 3: Implement `import-legacy` and write `README.md`, `docs/architecture.md`, `docs/game-specs.md`**
- [ ] **Step 4: Final verification (pytest + frontend build + out-of-repo wheel test)**
  Run:
  ```bash
  pytest tests/ -v
  python3 -m build --wheel
  python3 -m venv /tmp/pgb-v1-venv
  /tmp/pgb-v1-venv/bin/pip install dist/puregamebench-*.whl
  (cd /tmp && /tmp/pgb-v1-venv/bin/pgb list-games && /tmp/pgb-v1-venv/bin/pgb verify-suite --suite official && /tmp/pgb-v1-venv/bin/pgb leaderboard build --data-dir /tmp/pgb-v1-data --out /tmp/pgb-v1-site)
  rm -rf /tmp/pgb-v1-venv /tmp/pgb-v1-data /tmp/pgb-v1-site
  ```
  Expected: 全部 Exit 0，16 款 432 题全部验证通过，静态站点生成完整。
- [ ] **Step 5: Commit** — `git commit --only src/puregamebench/storage/db.py src/puregamebench/cli.py docs/architecture.md docs/game-specs.md README.md tests/storage/test_legacy_import.py -m "docs: add v1.0 open-source docs and optional legacy results importer"`
