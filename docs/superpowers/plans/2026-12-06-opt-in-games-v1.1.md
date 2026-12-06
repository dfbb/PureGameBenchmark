# 新增 3 个可选游戏（`kakuro`、`yinyang`、`marble_run`）与 `official v1.1` 实施计划

> **For agentic workers:** 本计划经用户授权采用 **`agy-ext-swarm` 隔离 git worktree 并行实施**（Tasks 1–3 三个游戏垂直切片互不重叠并发，Task 0 与 Tasks 4–6 由 Coordinator 在主工作区完成合入、冻结题库、构建、全量测试、最简关 `deepseek-flash` 冒烟与文档更新）。使用 `- [ ]` 复选框跟踪进度。

**Goal:** 洁净室新增 `kakuro`（`game17`）、`yinyang`（`game18`）、`marble_run`（`game19`）三个可选游戏（Python 引擎/生成器/渲染/插件 + Three.js 3D 场景 + 单测），冻结 `suites/official` 至 `v1.1`（19 游戏 / 513 题，16 个旧 JSON 零改动），保持 `v1.0` 历史榜单完全兼容，并通过全量测试与 `deepseek-flash` `easy-01` 冒烟验证。

**Architecture:** 先在 `main` 提交共享协议与 CLI 底座（Task 0），使三个并行 `agy-ext-swarm` worktree 各自直接拥有 `GAME_PROMPT_CODES`、`OPT_IN_ONLY_GAMES` 与 `phase=5` 契约支持且文件白名单完全互斥；合并后在主工作区统一注册 Three.js 场景、生成 81 道新官方题并升版 `manifest.json` 到 `v1.1`、补齐跨栈与历史兼容测试、构建 `web/dist/`、运行隔离目录 `deepseek-flash` `easy-01` 冒烟并更新文档。

**Tech Stack:** Python 3.11+（纯 stdlib + 既有 `rich` / `pytest`）、TypeScript + Three.js + Vite + `node:test`、`agy-ext-swarm`（`codex` / `claude` 隔离 worktree）。

**Spec:** `docs/superpowers/specs/2026-12-06-opt-in-games-design.md`

## Global Constraints

- 纯 Python stdlib 洁净室实现，零 C/WASM/ReportLab/外部抓题/新增第三方依赖；不复制任何无 License 仓库代码。
- 16 个既有官方 JSON 文件（`suites/official/*.json`）保持字节级零改动，SHA-256 必须与 `v1.0` `manifest.json` 完全一致。
- `OPT_IN_ONLY_GAMES = frozenset({"bridges", "dominosa", "flip", "sudoku", "kakuro", "yinyang", "marble_run"})`（共 7 个）；默认 `--games all` 维持 12 核心游戏（324 题，base `648`，`v2.0` max `810.0`）。
- `GAME_PROMPT_CODES` 原 `game1`–`game16` 绝对不动，末尾追加 `"kakuro": "game17"`、`"yinyang": "game18"`、`"marble_run": "game19"`。
- 全部 LLM 面向文本（`system_prompt`、`initial_message`、`tools`、`render_ascii`、运行时 `feedback`）使用 **英文**，严禁出现游戏真名、别名、`puzzle.id` 及禁词：`kakuro`、`cross sum`、`加算クロス`、`数和`、`yin-yang`、`yinyang`、`shiromaru`、`kuromaru`、`阴阳`、`marble`、`marble run`、`cuboro`、`gravity maze`、`thinkfun`、`\bcube\b`、`弹珠`。
- 三个游戏 `meta.phase = 5`、`meta.version = "1.0.0"`、`meta.rules_version = "1.0"`、`meta.has_hidden_state = False`、`max_duration_sec = DEFAULT_TIER_TIMEOUTS[tier]`（`600`）、`max_chances = 1`、`max_empty_retries = 3`、`fixed_initial_context() -> True`。
- 局内清盘工具统一命名为 **`clear_board`**（返回 `chance_reset=False`，非空时 `steps_delta=1`，已空时 `steps_delta=0`），绝不命名为 `reset` 或 `restart`。
- 难度主指标 `difficulty_metrics["primary"]` 严格分档：`easy: 1000..1999`、`medium: 2000..2999`、`hard: 3000..3999`；生成器全程检查 `deadline_mono`。
- `kakuro` 与 `yinyang` 必须严格验证 `count_solutions(limit=2)` `completed == True and count == 1`（`unique=True`）；`marble_run` 返回 `unique=None`。
- 真实 LLM 冒烟测试 **仅** 用 `deepseek-flash` 跑 3 个新游戏各自的 `easy-01`，写入隔离 scratch `--data-dir`，不污染 `data/benchmark.db`。
- 每次改动确认更新 `README.md`；提交前密钥扫描；推送前必须先展示本地 diff 与命令并获用户明确确认。

## Review Focus

1. **布尔与重复坐标原子拒绝：** Python 中 `isinstance(True, int)` 为 `True`；`set_cells` / `place_blocks` / `remove_blocks` 收到 `bool` 坐标/数值、越界、修改不可编辑格（暗格/线索格/固定格）、或同批重复坐标时，必须整批原子拒绝（`valid=False, steps_delta=0`）且不修改状态。
2. **求解器完备性零假阴性：** `kakuro` 位掩码和组合传播与 `yinyang` 4 条规则（2×2 三同色、2×2 棋盘禁形、外边界最多 2 次变色、单连通与割点强制）必须在小棋盘随机样本上与朴素暴力枚举交叉验证，解数完全一致。
3. **`marble_run` 动量与支撑边界：** `start` 发射首步跨格必须扣 1 点动量（进入首格为 `max_momentum - 1`）；`hard` 档 `max_momentum = 7` 至少包含 1 次真实 `cross` 双通道正交穿越；`place_blocks` 支持同批乱序叠放与原位替换退库存；`remove_blocks` 禁止抽掉下方支撑块（除非同批一并移除上方块）；`simulate()` 帧列表严格 `<= 32` 帧且保留关键节点。
4. **`clear_board()` 与匿名防泄密：** `clear_board()` 在 `max_chances=1` 下返回 `chance_reset=False` 且不触发 `OUT_OF_CHANCES`；全量 513 题的 `system_prompt` / `initial_message` / `render_ascii` / `tools` 与 `easy-01` 运行时/非法/过关反馈零泄名（特别注意 `marble_run` 不含 `marble` 与 `cube`）。
5. **历史 `official v1.0` 榜单兼容：** 升版至 `v1.1` 后，16 个原始官方 JSON 的 SHA-256 全部不变；`v1.0` 单题记录维持 `1/16` partial，`v1.0` 16 题完赛记录维持 `16/16` complete（含真实本地 `data/benchmark.db` 只读核验）；`v1.1` `v2.0` 计分要求 12 核心游戏（排除全部 7 个可选游戏）。

---

### Task 0: 共享协议、历史 `v1.0` 映射与契约底座（Coordinator 主工作区）

**Files:**
- Modify: `src/puregamebench/core/protocol.py:48-90`
- Modify: `src/puregamebench/core/__init__.py`
- Modify: `src/puregamebench/cli.py:226-242` 及 `cli.py:731`
- Modify: `tests/games/contract.py:258-262`
- Modify: `pyproject.toml:8`

**Interfaces:**
- Produces:
  - `puregamebench.core.protocol.OPT_IN_ONLY_GAMES: frozenset[str]`（7 项）
  - `puregamebench.core.protocol.GAME_PROMPT_CODES: dict[str, str]`（19 项，`game1`–`game19`）
  - `puregamebench.core.protocol.ORIGINAL_V1_0_GAMES: frozenset[str]`（原 16 游戏）
  - `puregamebench.core.protocol.HISTORICAL_OFFICIAL_MANIFEST_GAMES: dict[str, frozenset[str]]`（`{"v1.0": ORIGINAL_V1_0_GAMES}`）
  - `puregamebench.core.protocol.game_prompt_code(game_id: str) -> str`
  - `tests/games/contract.py::assert_plugin_contract` 允许 `meta.phase in (1, 2, 3, 4, 5)`

- [ ] **Step 1: 更新 `protocol.py` 与 `core/__init__.py`**
  - 扩充 `OPT_IN_ONLY_GAMES` 加入 `"kakuro"`, `"yinyang"`, `"marble_run"`。
  - 在 `GAME_PROMPT_CODES` 末尾追加 `"kakuro": "game17"`, `"yinyang": "game18"`, `"marble_run": "game19"`（`game1`–`game16` 不变）。
  - 定义 `ORIGINAL_V1_0_GAMES`（原 16 游戏）与 `HISTORICAL_OFFICIAL_MANIFEST_GAMES = {"v1.0": ORIGINAL_V1_0_GAMES}`，在 `core/__init__.py` 导出。
- [ ] **Step 2: 更新 `cli.py`、`contract.py`、`pyproject.toml`**
  - `cli.py:_load_official_manifest_games(paths)` 返回 `{k: set(v) for k, v in HISTORICAL_OFFICIAL_MANIFEST_GAMES.items()}` 并以磁盘 `manifest.json` 的 `sv -> set(games)` 合并覆盖。
  - `cli.py:731` 默认官方 `suite_version` 改为 `"v1.1"`。
  - `tests/games/contract.py:260` 改为 `assert meta.phase in (1, 2, 3, 4, 5)`。
  - `pyproject.toml:8` 改为 `"Pure Python benchmark for multi-turn LLM reasoning across 19 games (12 core + 7 opt-in)"`。
- [ ] **Step 3: 最小提交底座（先不跑全量 `test_all_games_registry`，等 3 个游戏合入后统一升断言）**
  - 快速自检 import 与 `game_prompt_code("kakuro") == "game17"`、`"yinyang" -> "game18"`、`"marble_run" -> "game19"`。
  - `git commit -m "feat(core): register game17..game19 opt-in codes and v1.1 manifest compat"`

---

### Task 1: 实现 `kakuro`（`game17`）垂直切片（Swarm Worker `kakuro`）

**Files (strict `allowed_files`):**
- Create: `src/puregamebench/games/kakuro/__init__.py`
- Create: `src/puregamebench/games/kakuro/engine.py`
- Create: `src/puregamebench/games/kakuro/generator.py`
- Create: `src/puregamebench/games/kakuro/render.py`
- Create: `src/puregamebench/games/kakuro/plugin.py`
- Create: `web/src/scenes/kakuro.ts`
- Create: `tests/games/test_kakuro.py`

**Interfaces:**
- Consumes: `puregamebench.core.protocol.*`, `puregamebench.games._solvers.union_find.UnionFind`, `web/src/engine3d/primitives.ts`, `web/src/scenes/canvasUtils.ts`, `web/src/scenes/registryBase.ts`
- Produces:
  - `KakuroPlugin` + `PLUGIN` / `get_plugin()`（`meta.id = "kakuro"`, `meta.phase = 5`, `meta.category = "logic"`, `meta.rules_version = "1.0"`, `meta.has_hidden_state = False`）
  - Tools: `set_cells(edits: list[{r: int, c: int, value: int}])`（`0..9`）, `clear_board()`（`chance_reset=False`）
  - Snapshot: `schema_version=1`, `game_id="kakuro"`, `state={rows, cols, cells, grid, conflicts, satisfied_runs}`, `meta={filled_count, total_white, satisfied_runs, total_runs, conflict_count, total_steps, solved}`, `anim_hint={type, cells?}`
  - Web: `registerScene("kakuro", ...)` + `export function buildKakuroSignature(snapshot: Snapshot): string`

- [ ] **Step 1: 编写 `tests/games/test_kakuro.py` 失败测试**
  - 覆盖：`assert_plugin_contract(KakuroPlugin())`；小棋盘（`4×4` / `5×5`）求解器与暴力枚举 100% 一致；非法输入（`bool` 坐标/值、越界、改暗格/线索格、同批重复坐标、超 `max_batch_size` / 超 `remaining_steps`）整批原子拒绝且棋盘不变；no-op 写入 `steps_delta == 0`；`clear_board()` 返回 `chance_reset is False`（非空 `steps_delta == 1`，已空 `0`）；匿名提示词不含 `kakuro`/`cross sum`/`cube`/`puzzle.id` 且含 `game17`。
- [ ] **Step 2: 实现 `engine.py`、`generator.py`、`render.py`、`plugin.py`、`__init__.py`**
  - `engine.py`：预计算 `SUM_MASKS[(length, total)]`；`KakuroRun` / `SolveResult(count, prop_waves, branches, completed)` / `KakuroGame` / `validate_payload` / `count_solutions(rows, cols, cells, limit=2, node_limit=...)`（位掩码和组合不动点传播 + MRV 回溯）。严格 `not isinstance(v, bool) and isinstance(v, int)`。
  - `generator.py`：`KAKURO_TIER_SPECS`（`easy`: `5×5, 6×6` max_len `4` `branches==0`；`medium`: `7×7, 8×8` max_len `5`；`hard`: `9×9, 10×10` max_len `6`）；180° 旋转对称/半对称连通掩码（`UnionFind` 校验单连通、每白格同时属 across & down 且 `2 <= len <= max_run_len`）→ 随机 MRV 填 `1..9` → 提取线索 → `count_solutions(limit=2)` 要求 `completed and count == 1`；严格分档 `primary`（`1000..1999` / `2000..2999` / `3000..3999`）；全程 `_check_deadline(deadline_mono)`；生成分批 `set_cells` `witness.tool_calls`。
  - `render.py`：5 字符宽格 ASCII（`#####`, `16\ 7`, `16\--`, `--\ 7`, `  .  `, `  5  `）+ 下方紧凑未满足/冲突 run 清单；Rich 彩色渲染；`build_kakuro_snapshot`。
  - `plugin.py`：英文匿名提示词（`game17`），默认限额 `easy 40/100/40`, `medium 80/200/60`, `hard 140/320/80`，统一 `600s`。
- [ ] **Step 3: 实现 `web/src/scenes/kakuro.ts`**
  - 深石板底盘、斜切暗墙、对角线分格 `CanvasTexture` 线索块（满足时柔绿边条）、下凹暖白陶瓷数字格（填入弹起、冲突红光），导出 `buildKakuroSignature`，零 `as any`，完整 `dispose()`。
- [ ] **Step 4: 验证并提交分支**
  - `PYTHONPATH="$PWD/src" /Sites/PureGameBenchmark/.venv/bin/pytest tests/games/test_kakuro.py -v` 全绿。
  - 确认 9E+9M+9H（27 题）离线生成耗时合理（例如 `< 30s`）。
  - `git commit -m "feat(games): add kakuro (game17) opt-in plugin and 3D scene"`

---

### Task 2: 实现 `yinyang`（`game18`）垂直切片（Swarm Worker `yinyang`）

**Files (strict `allowed_files`):**
- Create: `src/puregamebench/games/yinyang/__init__.py`
- Create: `src/puregamebench/games/yinyang/engine.py`
- Create: `src/puregamebench/games/yinyang/generator.py`
- Create: `src/puregamebench/games/yinyang/render.py`
- Create: `src/puregamebench/games/yinyang/plugin.py`
- Create: `web/src/scenes/yinyang.ts`
- Create: `tests/games/test_yinyang.py`

**Interfaces:**
- Consumes: `puregamebench.core.protocol.*`, `puregamebench.games._solvers.union_find.UnionFind`, `web/src/engine3d/primitives.ts`, `web/src/scenes/registryBase.ts`
- Produces:
  - `YinYangPlugin` + `PLUGIN` / `get_plugin()`（`meta.id = "yinyang"`, `meta.phase = 5`, `meta.category = "logic"`, `meta.rules_version = "1.0"`, `meta.has_hidden_state = False`）
  - Tools: `set_cells(edits: list[{r: int, c: int, color: "W"|"B"|"clear"}])`, `clear_board()`（`chance_reset=False`）
  - Snapshot: `schema_version=1`, `game_id="yinyang"`, `state={rows, cols, givens, grid, violations_2x2, white_components, black_components}`, `meta={given_count, filled_count, empty_count, total_cells, white_count, black_count, violation_count, total_steps, solved}`, `anim_hint={type, cells?}`
  - Web: `registerScene("yinyang", ...)` + `export function buildYinYangSignature(snapshot: Snapshot): string`

- [ ] **Step 1: 编写 `tests/games/test_yinyang.py` 失败测试**
  - 覆盖：`assert_plugin_contract(YinYangPlugin())`；在 `4×4`（≥30 个随机残局）与 `5×5`（≥20 个随机残局）上与朴素暴力枚举交叉验证 `count_solutions(limit=2)` 零假阴性/零假阳性；`2×2` 全同色与不连通棋盘判未解；非法输入（`bool` 坐标、修改 `givens`、非法 color、重复 `(r, c)`、超 budget）整批原子拒绝；`clear_board()` 返回 `chance_reset is False`；匿名提示词不含 `yin-yang`/`yinyang`/`shiromaru`/`kuromaru`/`cube`/`puzzle.id` 且含 `game18`。
- [ ] **Step 2: 实现 `engine.py`、`generator.py`、`render.py`、`plugin.py`、`__init__.py`**
  - `engine.py`：4 条完备传播规则至不动点（2×2 三同色、2×2 对角棋盘禁形、外边界顺时针最多 2 次变色 + 单弧强制、`UnionFind`/BFS 单连通性与割点强制）+ MRV DFS `count_solutions(rows, cols, givens, limit=2, node_limit=...)`；`YinYangGame`、`validate_payload`。
  - `generator.py`：`YINYANG_TIER_SPECS`（`easy`: `6×6` `branches==0` ~42–58% clues；`medium`: `8×8` ~34–50%；`hard`: `10×10` ~28–44%）；先用带传播的随机化 DFS 构造完整合法终盘，再批量+逐格有界 `del_node_limit` 挖空，最后执行高上限精确 `count_solutions(limit=2)` 确认 `completed and count == 1`；严格分档 `primary`（`1000..1999` / `2000..2999` / `3000..3999`）；全程 `_check_deadline(deadline_mono)`。
  - `render.py`：`[W]`/`[B]` 只读线索、` W `/` B ` 玩家棋子、` . ` 空格，附白/黑连通分量数与 `2×2` 违规清单；Rich 渲染；`build_yinyang_snapshot`。
  - `plugin.py`：英文匿名提示词（`game18`），默认限额 `easy 40/100/40`, `medium 80/200/60`, `hard 140/320/80`，统一 `600s`。
- [ ] **Step 3: 实现 `web/src/scenes/yinyang.ts`**
  - 温润木框与亚光灰绿棋盘、扁球形围棋子（象牙白 `W` / 黑曜石黑 `B`）、初始线索金属细底环、落子弹跳缩放、`2×2` 违规红框、连通分量指示灯；导出 `buildYinYangSignature`，零 `as any`，完整 `dispose()`。
- [ ] **Step 4: 验证并提交分支**
  - `PYTHONPATH="$PWD/src" /Sites/PureGameBenchmark/.venv/bin/pytest tests/games/test_yinyang.py -v` 全绿。
  - 确认 9E+9M+9H（27 题）离线生成耗时合理（例如 `< 30s`）。
  - `git commit -m "feat(games): add yinyang (game18) opt-in plugin and 3D scene"`

---

### Task 3: 实现 `marble_run`（`game19`）垂直切片（Swarm Worker `marble-run`）

**Files (strict `allowed_files`):**
- Create: `src/puregamebench/games/marble_run/__init__.py`
- Create: `src/puregamebench/games/marble_run/engine.py`
- Create: `src/puregamebench/games/marble_run/generator.py`
- Create: `src/puregamebench/games/marble_run/render.py`
- Create: `src/puregamebench/games/marble_run/plugin.py`
- Create: `web/src/scenes/marble_run.ts`
- Create: `tests/games/test_marble_run.py`

**Interfaces:**
- Consumes: `puregamebench.core.protocol.*`, `web/src/engine3d/primitives.ts`, `web/src/scenes/canvasUtils.ts`, `web/src/scenes/registryBase.ts`
- Produces:
  - `MarbleRunPlugin` + `PLUGIN` / `get_plugin()`（`meta.id = "marble_run"`, `meta.phase = 5`, `meta.category = "spatial"`, `meta.rules_version = "1.0"`, `meta.has_hidden_state = False`）
  - Tools: `place_blocks(blocks: list[{r, c, z, kind, rot?}])`, `remove_blocks(cells: list[{r, c, z}])`, `simulate()`, `clear_board()`（`chance_reset=False`）
  - Snapshot: `schema_version=1`, `game_id="marble_run"`, `state={rows, cols, layers, max_momentum, start, goal, obstacles, checkpoints, blocks, inventory_remaining, last_sim, ball_pos}`, `meta={placed_count, remaining_total, checkpoints_total, checkpoints_hit, sim_count, total_steps, solved}`, `anim_hint={type, changed?, sim_path?}`
  - Web: `registerScene("marble_run", ...)` + `export function buildMarbleRunSignature(snapshot: Snapshot): string`

- [ ] **Step 1: 编写 `tests/games/test_marble_run.py` 失败测试**
  - 覆盖：`assert_plugin_contract(MarbleRunPlugin())`；6 种积木（`straight`/`turn`/`drop`/`ramp`/`cross`/`spacer`）× 4 旋转（`0/90/180/270`）精确通道映射；`start` 发射首步扣 1 动量（进入相邻首格时 `momentum == max_momentum - 1`）；垂直下落 `B->T` 在 `momentum == 0` 时合法并恢复 `max_momentum`；全部 7 种失败原因（`out_of_bounds`, `empty_cell`, `hit_obstacle`, `blocked_face`, `out_of_momentum`, `wrong_goal_face`, `missing_checkpoints`）；`hard` 档生成题 witness 至少包含 **1 次真实 `cross` 双通道正交穿越**；`place_blocks` 乱序同批叠放成功、悬空原子回滚、原位替换退旧库存扣新库存、`bool` 坐标/重复坐标原子拒绝；`remove_blocks` 禁止抽掉下方支撑（除非同批移除上方块）；`simulate()` 返回 `len(frames) <= 32` 且首尾/关键节点完整；`clear_board()` 返回 `chance_reset is False`；匿名提示词不含 `marble`/`cuboro`/`gravity maze`/`thinkfun`/`cube`/`puzzle.id` 且含 `game19`。
- [ ] **Step 2: 实现 `engine.py`、`generator.py`、`render.py`、`plugin.py`、`__init__.py`**
  - `engine.py`：精确 6 积木状态机、旋转规范化（`cross`/`spacer` 归 `0`）、整批原子支撑与库存校验、`simulate()` 确定性追踪 `path: list[{r, c, z, entry_face, exit_face, momentum}]`（保证 `(z, momentum)` 严格递减）。
  - `generator.py`：`MARBLE_RUN_TIER_SPECS`（`easy`: `4×4×3, max_momentum=3, checkpoints=0, decoy=0, min_drops=2`；`medium`: `5×5×4, max_momentum=4, checkpoints=1..2, decoy=0..1, min_drops=3`；`hard`: `6×6×5, max_momentum=7, checkpoints=2..3, decoy=1..2, min_drops=4, require_double_cross=True`）；反向路径构造 + 最小 `spacer` 补支撑 + 带支撑 `obstacles` 封近路 + 空盘必败与 `witness`（`place_blocks` + `simulate`）必胜校验；`verify_puzzle()` 返回 `unique=None`。
  - `render.py`：按层 `z = layers-1..0` 对齐 2D 网格（3 字符无歧义码：`S>E`, `G<W`, `OBS`, `ST-`/`ST|`, `TNE`/`TES`/`TSW`/`TWN`, `DWv`/`DNv`/`DEv`/`DSv`, `RvE`/`RvS`/`RvW`/`RvN`, `CRS`, `SPC`, `(*)`, ` . `）+ 剩余库存 + 检查点命中 + 最近 `simulate` 摘要；`build_marble_run_frames()` 关键节点优先降采样至 `<= 32` 帧；Rich 渲染。
  - `plugin.py`：英文匿名提示词（`game19`，使用 `sphere` / `ball`、`track block`、`voxel`，绝对禁用 `marble` 和 `cube`），默认限额 `easy 30/120/24`, `medium 50/220/36`, `hard 80/340/48`，统一 `600s`。
- [ ] **Step 3: 实现 `web/src/scenes/marble_run.ts`**
  - 浅橡木/石板网格底盘与坐标刻度、深灰石柱障碍、温润原木/半透明圆角模块化轨道块（清晰雕刻凹槽、弯槽、下陷漏斗+箭头、接球坡面、双层立交内穿隧道、素面支撑块）、悬浮金色检查点圆环、青色起点门与翠绿终点槽、高反光金属球沿 `sim_path` 平滑滚动下落动画；导出 `buildMarbleRunSignature`，零 `as any`，完整 `dispose()`。
- [ ] **Step 4: 验证并提交分支**
  - `PYTHONPATH="$PWD/src" /Sites/PureGameBenchmark/.venv/bin/pytest tests/games/test_marble_run.py -v` 全绿。
  - 确认 9E+9M+9H（27 题）离线生成耗时合理（例如 `< 30s`）。
  - `git commit -m "feat(games): add marble_run (game19) opt-in plugin and 3D scene"`

---

### Task 4: 合并分支、注册 3D 场景、冻结 `official v1.1` 与跨栈测试（Coordinator）

**Files:**
- Modify: `web/src/scenes/registry.ts`
- Create: `web/src/scenes/__tests__/phase5Scenes.test.ts`
- Modify: `web/src/scenes/__tests__/phase4Scenes.test.ts`
- Create: `suites/official/kakuro.json`
- Create: `suites/official/yinyang.json`
- Create: `suites/official/marble_run.json`
- Modify: `suites/official/manifest.json`
- Modify: `tests/games/test_all_games_registry.py`
- Modify: `tests/core/test_display_exporter_cli.py`

- [ ] **Step 1: 审查并合并三个 worktree**
  - 调 `ext_swarm_status(include_diff=true)` 核验三路无越界改动。
  - 依次 `ext_swarm_merge(action="preview")` → `ext_swarm_merge(action="apply", mode="squash")`。
- [ ] **Step 2: 注册 3 个 Three.js 场景并补前端单测**
  - `web/src/scenes/registry.ts` 追加 `./kakuro.ts`、`./yinyang.ts`、`./marble_run.ts`。
  - 创建 `web/src/scenes/__tests__/phase5Scenes.test.ts` 验证 19 个注册场景及 `kakuro` / `yinyang` / `marble_run` 的 init / applySnapshot / update / dispose / signature 稳定性。
  - 更新 `web/src/scenes/__tests__/phase4Scenes.test.ts:370` 改为子集包含断言（对齐 `phase3Scenes.test.ts`）或更新为 19 场景。
- [ ] **Step 3: 增量冻结 `official v1.1`（+81 题，16 旧文件零改动）**
  - 运行 `.venv/bin/pgb generate-suite --suite official --games kakuro,yinyang,marble_run --suite-version v1.1 --seed 20261206 --force`。
  - 核查 `git status --short suites/official/` 确认仅新增 3 个 JSON 与修改 `manifest.json`，16 个旧 JSON SHA-256 全部不变。
- [ ] **Step 4: 更新跨栈与历史 `v1.0` 兼容测试**
  - `tests/games/test_all_games_registry.py`：更新 `EXPECTED_19_GAMES`（513 题、`v1.1`、base `1026`、`v2.0` max `1282.5`、7 opt-in、12 核心 324 题 base `648` max `810.0`）；扩展 `_FORBIDDEN_PROMPT_NAME_RE`（`kakuro|cross[\s_-]*sums?|加算クロス|数和|yin[\s_-]*yang|yinyang|shiromaru|kuromaru|阴阳|\bmarble\b|cuboro|gravity[\s_-]*maze|thinkfun|弹珠`）；锁定 16 个原始官方 JSON 的精确 SHA-256。
  - `tests/core/test_display_exporter_cli.py`：更新 `len(manifest["games"]) == 19`、`len(listed) == 19`；确认既有 `v1.0` 单题 `cube` 用例保持 `1/16` partial；补充 `v1.0` 16 题完赛保持 `16/16` complete 及 `v1.1` `v2.0` 要求 `12` 核心断言。
- [ ] **Step 5: 构建前端并跑全量门禁**
  - `cd web && npm test && npm run build`
  - `.venv/bin/pgb verify-suite --suite official` → 预期 `19 game(s), 513 puzzles OK`
  - `.venv/bin/pytest -q` → 预期全绿
  - 对本地 `data/benchmark.db` 只读运行 `.venv/bin/pgb leaderboard show --suite official --json`，确认历史 `v1.0` 16 题完赛记录仍在 `leaderboard`（`16/16`）。
  - 提交合入与 `v1.1` 冻结变更。

---

### Task 5: `deepseek-flash` 最简关（`easy-01`）真实 LLM 冒烟验证（Coordinator）

- [ ] **Step 1: 在隔离 scratch 目录跑 3 局 `easy-01`**
  - 使用 `bash -ic` 加载环境变量，向 `/home/dfbb.guest/.gemini/antigravity-cli/brain/54458223-a0ef-41a1-8ac3-fbb057b6ec0a/scratch/v11_smoke/data` 分别运行：
    - `kakuro`（`kakuro-easy-01`）
    - `yinyang`（`yinyang-easy-01`）
    - `marble_run`（`marble_run-easy-01`）
    均指定 `--models deepseek-flash --suite official --levels ...`（或按 CLI 支持的单关过滤参数），绝不触碰生产 `data/benchmark.db`。
- [ ] **Step 2: 离线审计 JSONL / replay / SQLite**
  - 核查每局：`messages`、`tools`、每轮 `feedback` 均使用 `game17`/`game18`/`game19` 且命中 `_FORBIDDEN_PROMPT_NAME_RE` 为 `0`；tool call 合法解析无引擎异常；SQLite `PRAGMA integrity_check == ok`；replay JSON 可读且帧数完整；记录胜负、步数、耗时与 token 统计。
  - 若发现真实 LLM 交互暴露的提示词歧义或引擎 bug，修复后补单测并重跑对应单关。

---

### Task 6: 文档更新、清场与收尾（Coordinator）

**Files:**
- Modify: `README.md`
- Modify: `docs/game-specs.md`
- Modify: `docs/architecture.md`

- [ ] **Step 1: 更新文档（遵循 constraint `[690234cb]`）**
  - `README.md`：更新 19 游戏（12 默认核心 + 7 可选）、`official v1.1` 513 题（16 旧题不变、`v1.0` 榜单兼容说明）、游戏总表补齐 `kakuro`（`game17`）、`yinyang`（`game18`）、`marble_run`（`game19`）并程序化核对 19/19 与 `GAME_PROMPT_CODES` & `OPT_IN_ONLY_GAMES` 一致。
  - `docs/game-specs.md`：补充 `kakuro`、`yinyang`、`marble_run` 规则、工具、快照与三档参数。
  - `docs/architecture.md`：更新游戏数量与 Phase 5 场景清单。
- [ ] **Step 2: 清理 swarm worktree 与安全扫描**
  - `ext_swarm_kill(name="all", remove_worktree=true)`；确认 `git worktree list` 仅剩主工作区。
  - 运行密钥扫描确认工作区与提交中无任何 token/secret。
  - 提交文档变更；在 `agy-memory` 记录最终里程碑；向用户汇报完整验证结果、`git diff --stat` 与推送确认请求（**未获确认前不执行 `git push`**）。
