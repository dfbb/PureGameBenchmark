# 新增 3 个可选游戏（`kakuro`、`yinyang`、`marble_run`）设计文档

- **日期：** 2026-12-06
- **状态：** 已批准（已合入独立审阅 4 项修正，用户预授权采用默认推荐并启动 swarm 实施）
- **基线版本：** `main @ eeb02a4`（16 游戏 / 12 默认核心 + 4 可选 / `official v1.0` 432 题）
- **目标版本：** `official v1.1`（19 游戏 / 12 默认核心 + 7 可选 / 513 题）

---

## 1. 意图与背景

为 PureGameBenchmark 扩展一批纯智力、单人、纯文本交互、无操作门槛的新谜题，全部放入 **可选测试池（`OPT_IN_ONLY_GAMES`）**，在不改变现有 `v2.0` 默认 12 题核心榜单（324 题，满分 `810.0`）的前提下，为用户提供更多维度的逻辑与 3D 空间推理评测题型。

用户原始请求列出 5 个候选游戏及 10 个 GitHub 参考仓。经一手核查：

| 候选游戏 | 核查结论 | 决策 |
| :--- | :--- | :--- |
| 数织（Nonogram） | 已内置为 `pattern`（`game15`，默认核心，5×5–15×15 DP 唯一解） | **跳过重复**，保留 `pattern` 原样不动 |
| 数回（Slitherlink） | 已内置为 `loopy`（`game13`，默认核心，5×5–9×9 唯一解） | **跳过重复**，保留 `loopy` 原样不动 |
| 数和（Kakuro） | 新游戏；参考 `sen-ltd/kakuro`（MIT）与 `SKR-35/Kakuro-Generator`（Apache-2.0） | **新增可选 `kakuro`（`game17`）** |
| 阴阳（Yin-Yang） | 新游戏；参考 `robx/pzprjs`（MIT）；`DingYibin/puzzle-yin-yang` 无 License 且仅抓题求解、无生成器 | **新增可选 `yinyang`（`game18`）** |
| 弹珠轨道（Marble Run） | 新游戏；`Nurgak/Endless-Marble-Run`（MIT）与 `jamescarruthers/marble_run`（无 License）均为程序化滚球模拟玩具，无谜题规则 | **新增可选 `marble_run`（`game19`），洁净室定义 3D 积木拼装规则** |

> **开源协议与洁净室原则：** 所有新引擎、求解器、生成器与 Three.js 场景均以 **纯 Python stdlib + 仓库现有依赖（`rich` / `three`）洁净室独立编写**，不复制任何无 License 仓库代码，不引入 ReportLab / C / WASM / 物理引擎等新依赖。

---

## 2. 目标、非目标与反目标

### 目标（Goals）
1. 新增 `kakuro`（`game17`）、`yinyang`（`game18`）、`marble_run`（`game19`）三个完整 `GamePlugin` / `GameInstance` 实现，均纳入 `OPT_IN_ONLY_GAMES`（总数 7 个）。
2. 每个游戏支持确定性 `--seed` 批量生成 `easy` / `medium` / `hard` 三档题目，均含可执行 `witness.tool_calls`、`deadline_mono` 超时检查与严格不重叠的 `difficulty_metrics["primary"]` 区间（`1000–1999` / `2000–2999` / `3000–3999`）。
3. 冻结 `suites/official/{kakuro,yinyang,marble_run}.json`（各 27 题 = 9E / 9M / 9H，共 +81 题），将 `suites/official/manifest.json` 升版至 `v1.1`（19 游戏 / 513 题），**16 个既有官方 JSON 文件保持字节级零改动**。
4. 保护 `data/benchmark.db` 中已有的 `official v1.0 / rules_version="1.0"` 历史榜单语义：16 题完赛记录继续作为完整 `16/16` 榜单展示，单题 `v1.0` 记录继续作为 `1/16` 部分榜单展示。
5. 为 3 个游戏各提供 1 个专用 Three.js 3D 场景并注册至 `web/src/scenes/registry.ts`，重新构建 `web/dist/`；支持单局实时观战与静态榜单 3-LLM 并行 3D 回放（复用共享 `WebGLRenderer`）。
6. 严格执行 LLM 侧匿名代号（`game17` / `game18` / `game19`），`system_prompt`、`initial_message`、`tools`、`render_ascii` 及运行时 `feedback` 均零泄名，且不破坏规则描述完整性。
7. 同步更新 `README.md`、`docs/game-specs.md`、`docs/architecture.md` 与 `pyproject.toml`。

### 非目标（Non-Goals）
- 不修改现有 16 个游戏的引擎、提示词、3D 场景或官方 JSON 题目。
- 不将 `pattern`、`loopy` 移入可选池，也不改动默认 `--games all` 的 12 核心游戏列表与 `v2.0` 满分基线（`810.0` = `648` base + `162` speed）。
- 不新增连续刚体物理引擎（`marble_run` 采用纯整数离散确定性状态机）。
- 不引入任何外部联网抓题逻辑（所有题目 100% 本地离线确定性生成）。
- 不自动执行大规模真实 LLM API 评测；真实模型冒烟验证 **仅** 使用 `deepseek-flash` 对 3 个新游戏各跑最简单 1 关（`easy-01`），写入隔离的 scratch `--data-dir`，不污染正式 `data/benchmark.db`。

### 反目标（Anti-Goals）
- **禁止破坏不可变套件契约：** 绝不在保持 `suite_version="v1.0"` 的情况下篡改 `manifest.json`，避免历史 `v1.0` 全量完赛记录被降级或产生双套 `db.py` 特判。
- **禁止静默放行多解或未验证题：** `kakuro` 与 `yinyang` 必须严格证明 `count_solutions(limit=2) == 1`；若因节点上限未决，生成器必须丢弃重试，绝不输出未证实唯一解的题目。
- **禁止向 LLM 泄露游戏真名或敏感词：** 包括但不限于 `kakuro`、`cross sum`、`yin-yang`、`shiromaru`、`marble run`、`marble`、`cuboro`、`gravity maze`、`thinkfun`、`cube`（沿用既有 `\bcube\b` 禁词规则）及 `puzzle.id`。
- **禁止悬空积木或无限循环：** `marble_run` 每帧快照中的积木必须物理落地支撑，滚球仿真必须数学保证有限步终止。

---

## 3. 架构方案对比（Approaches）

| 方案 | 做法 | 权衡 | 结论 |
| :--- | :--- | :--- | :--- |
| **方案 I：追加官方 JSON + 清单升版 `v1.1`** | 新增 `suites/official/{kakuro,yinyang,marble_run}.json`，`manifest.json` 升为 `v1.1`（19 游戏 / 513 题），16 个旧 JSON 零改动；`_load_official_manifest_games()` 同时保留历史 `v1.0` 16 游戏集合映射 | 沿用 `v0.1 → v1.0` 不可变冻结惯例；本地已有 `v1.0` 完赛记录与单题部分记录语义 100% 保留；当前库无 `official v2.0` 记录，零迁移成本 | **已选定（用户确认）** |
| **方案 II：维持 `v1.0` + 改 `db.py` 特判** | 不改 `suite_version`，在 `db.py` 拆分“旧 4 个 opt-in（v1.0 计入）”与“新 3 个 opt-in（v1.0 排除）” | 破坏同 `suite_version` 对应不可变 `manifest_hash` 的契约，增加两套 opt-in 分支复杂度 | 弃用 |
| **方案 III：新建 `suites/optional/` 第三套件** | 新增 `suite_type="optional"` 与独立加载/榜单链路 | 将新 3 题与旧 4 个可选游戏（`bridges`/`dominosa`/`flip`/`sudoku`）割裂，无法统一 `--suite official --games <id>` | 弃用 |

### `marble_run` 玩法形态对比（已前置决策）
- **方案 1（已选定，用户确认）：** 3D 模块化体素积木轨道拼装（CUBORO 风格，离散确定性状态机）。用户曾一度提出参考 ThinkFun Gravity Maze PDF（该 URL 实测 20s 超时 0 字节），随后明确切回 **方案 1**。
- **方案 2（弃用）：** 连续物理斜坡仿真（类似 `bridge_lab`）——文本坐标数值敏感度高、易卡球穿模。
- **方案 3（弃用）：** 3D 接口旋转唯一解谜题——弱化了从库存自由搭积木跑球的特色，与 `loopy` 体感重叠。

---

## 4. 平台与共享约束（用户沿用既有 16 游戏技术决策）

1. **纯 Python + 既有依赖：** `src/puregamebench/games/<gid>/{__init__,engine,generator,render,plugin}.py`，由 `GameRegistry().discover_builtins()` 自动发现（模块提供 `PLUGIN` 或零参 `GamePlugin` 类 / `get_plugin()`）。
2. **`GameMeta` 统一字段：**
   - `phase = 5`（设计者提议；不改变 `game1`–`game16` 排序；同步放宽 `tests/games/contract.py:260` 断言为 `meta.phase in (1, 2, 3, 4, 5)`）
   - `version = "1.0.0"`、`rules_version = "1.0"`（由 `effective_rules_version("1.0")` 映射至 `runs.rules_version = "2.0"` 计分队列）
   - `has_hidden_state = False`（3 个游戏均为完全信息谜题，`public_secret_truth()` 返回 `None`）
   - 三档 `max_duration_sec` 均为 `DEFAULT_TIER_TIMEOUTS[tier]`（统一 `600` 秒）
   - `max_chances = 1`、`max_empty_retries = 3`
3. **固定可选池与匿名代号（`src/puregamebench/core/protocol.py`）：**
   - `OPT_IN_ONLY_GAMES` 扩充为 7 个：`{"bridges", "dominosa", "flip", "sudoku", "kakuro", "yinyang", "marble_run"}`。
   - `GAME_PROMPT_CODES` 仅在末尾追加（`game1`–`game16` 绝对不动）：
     - `"kakuro": "game17"`
     - `"yinyang": "game18"`
     - `"marble_run": "game19"`
   - 新增常量 `HISTORICAL_OFFICIAL_MANIFEST_GAMES: dict[str, frozenset[str]]`（`protocol.py` 或 `cli.py`）：记录 `"v1.0"` 对应的原始 16 游戏 `frozenset`。
4. **CLI 与官方清单（`src/puregamebench/cli.py`）：**
   - `generate-suite --suite official` 默认 `suite_version` 改为 `"v1.1"`。
   - `_load_official_manifest_games(paths)` 先载入 `HISTORICAL_OFFICIAL_MANIFEST_GAMES`（`"v1.0"` → 16 游戏），再用磁盘 `manifest.json` 覆盖对应 `suite_version`（`"v1.1"` → 19 游戏）。
   - 生成官方新题时通过 `generate_suite(..., games=["kakuro", "yinyang", "marble_run"], suite_version="v1.1", allow_official_overwrite=True)` 增量合并现有 `manifest.json` 中的 16 个条目，并在测试中校验 16 个旧 JSON 的 SHA-256 与 `v1.0` 完全一致。
5. **上下文与提示词约定：**
   - 统一 **英文** LLM 提示词（`system_prompt()`、`initial_message()`、`tools()` 描述、运行时 `feedback`）。
   - `fixed_initial_context()` 返回 `True`（使初始局面与题目约束在 512K 截断时保持固定在上下文头部）。
   - 坐标统一为 **0-indexed 整数**（`r` 行从北/上 `0` 起，`c` 列从西/左 `0` 起；`marble_run` 增加 `z` 层从地面 `0` 起）。
   - 所有批量工具严格校验 `StepBudget`：若单次批量数超过 `budget.max_batch_size` 或所需步数超过 `budget.remaining_steps`，整批 **原子拒绝**（`valid=False, steps_delta=0`，不修改棋盘状态，不消耗步数）。
   - 所有无变化（no-op）写入或非法参数不修改棋盘（设计者提议：非法调用 `valid=False, steps_delta=0`；完全合法但无格变化的调用 `valid=True, steps_delta=0` 并明确提示 no changes，与现有网格题契约一致）。
6. **快照协议（`schema_version = 1`）：**
   - 顶层键固定：`schema_version: 1`、`game_id: str`、`state: dict`、`meta: dict`、`anim_hint: dict`；严格 JSON 可序列化（`allow_nan=False`）。

---

## 5. 游戏详细设计

> 以下三档尺寸、预算上限、工具参数名与 3D 视觉细节除用户已确认的核心玩法外，均标记为 **[设计者提议]**，实现前由用户审批确认。

### 5.1 `kakuro`（`game17` — 数和，Logic，Opt-in）

- **参考来源：** 规则与位掩码和组合传播参考 `sen-ltd/kakuro`（MIT）；模板连通性与难度分级思路参考 `SKR-35/Kakuro-Generator`（Apache-2.0）。复用 `src/puregamebench/games/_solvers/union_find.py` 校验白格四连通。
- **核心规则：**
  - 网格大小为 `rows × cols`，第 `0` 行与第 `0` 列必为不可填暗格（墙或线索格）。
  - 每个格子为三类之一：白格（可填 `1..9`，`0` 表示清空）、实心暗墙（无线索）、线索暗格（含 `across` 向右连续白格段目标和、`down` 向下连续白格段目标和，至少一个非 `None`）。
  - 每条水平/垂直连续白格段（run）长度严格满足 `2 <= len <= 9`；每个白格同时属于 **恰好 1 条水平 run** 与 **恰好 1 条垂直 run**；所有白格构成单一四连通分量。
  - 胜利条件：所有白格均填入 `1..9`，每条 run 内数字互不重复且求和等于对应线索值。
- **三档规格与默认限额 [设计者提议]：**

| 档位 | 网格尺寸（含外框） | 单段最大长度 | 白格目标占比 | 求解难度约束 | `primary` 区间 | `max_tool_calls` / `max_steps` / `max_batch_size` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `easy` | `5×5`, `6×6` | `4` | ~45–60% | 唯一解，纯传播 `branches == 0` | `1000–1999` | `40 / 100 / 40` |
| `medium` | `7×7`, `8×8` | `5` | ~50–65% | 唯一解，更高传播波次或轻度分支 | `2000–2999` | `80 / 200 / 60` |
| `hard` | `9×9`, `10×10` | `6` | ~50–68% | 唯一解，更多白格/线索与更深传播或分支 | `3000–3999` | `140 / 320 / 80` |

- **`payload` 结构 [设计者提议]：**
  ```json
  {
    "rows": 6,
    "cols": 6,
    "cells": [
      [{}, {"down": 16}, {"down": 7}, ...],
      [{"across": 11}, null, null, ...]
    ]
  }
  ```
  其中 `null` = 白格，`{}` = 实心暗墙，`{"across": int, "down": int}` = 线索格（仅保留存在的键）。`runs` 由引擎从 `cells` 确定性派生，避免冗余漂移。
- **求解器与生成器：**
  - 预计算 `SUM_MASKS[(length, total)] -> tuple[int, ...]`（9-bit 掩码，bit `d-1` 表示数字 `d`）。
  - `count_solutions(limit=2, node_limit=...)`：每轮迭代对每条 run 依据各格当前候选掩码做精确子集和回溯/过滤，更新各格候选交集至不动点；若仍未决，按 MRV（最少候选格，优先关联紧 run）分支搜索。记录 `prop_waves`、`branches`、`completed`（是否未撞 `node_limit`）。
  - 生成流程：构造 180° 旋转对称（或半对称）暗格掩码 → 校验无长度 `1` 或 `> max_run_len` 的 run 且白格 `UnionFind` 单连通 → 随机 MRV 填满合法 `1..9` 数字 → 提取 `across`/`down` 线索和 → 调用 `count_solutions(limit=2)` 要求 `completed == True and count == 1` → 校验落入当前档位难度条件与 `deadline_mono`。
  - `verify_puzzle()`：校验网格外框/run 合法性、连通性、`puzzle_hash`、唯一解（`unique=True`）及 `witness` 回放必胜。
- **Tool 接口 [设计者提议]：**
  - `set_cells(edits: list[{r: int, c: int, value: int}])`：`value` 为 `1..9`（填数）或 `0`（清空）；整批坐标必须为白格且在界内、无重复 `(r, c)`（重复则原子拒绝）；`steps_delta` 为本次实际发生值变化的格数（上限受 `budget.remaining_steps` 约束）。每次变更后自动检查是否胜利，达成即返回 `TerminalReason.SOLVED`。
  - `clear_board()`：局内清空所有白格为 `0`（`chance_reset=False`，避免触发 `contract.py`/`runner.py` 在 `max_chances=1` 下对 `reset`/`restart` 的 `OUT_OF_CHANCES` 判负语义），`steps_delta = 1`（若已全空则 `0`）。
- **ASCII / 文本呈现 [设计者提议]：**
  - 5 字符宽格渲染（`#####` 暗墙、`16\ 7` 双线索、`16\--` 仅向下、`--\ 7` 仅向右、`  .  ` 空白、`  5  ` 已填），附行列号 `r0..` / `c0..`。
  - 棋盘下方附紧凑 **未满足 run 清单**（如 `A(1,0)=11 [len 2: (1,1)=., (1,2)=.]`），避免纯文本 LLM 误读斜杠对齐，并标注冲突（重复数字 / 超和 / 满段和不对）。
- **Snapshot（`schema_version: 1`, `game_id: "kakuro"`）：**
  - `state`: `{rows, cols, cells, grid, conflicts: [[r,c],...], satisfied_runs: [{dir, r, c, length, sum, satisfied, conflict}, ...]}`
  - `meta`: `{filled_count, total_white, satisfied_runs, total_runs, conflict_count, total_steps, solved}`
  - `anim_hint`: `{type: "idle"|"set_cells"|"clear_board"|"solved", cells?: [{r, c, value, prev}]}`
- **Three.js 3D 场景（`web/src/scenes/kakuro.ts`）：**
  - 深石板底盘；实心暗墙为低矮斜切深灰块；线索格为带对角斜线凹槽与高清 `CanvasTexture`（复用 `canvasUtils.ts`）标注 `down`（左下）/ `across`（右上）数字的斜切块，整段满足时对应方向边条泛柔绿光；白格为下凹暖白陶瓷块，填入数字时弹起贴片，冲突格泛红光提示。
- **匿名化禁词：** 提示词称 `game17`，禁止出现 `kakuro`、`cross sum`、`加算クロス`、`数和`。

---

### 5.2 `yinyang`（`game18` — 阴阳，Logic，Opt-in）

- **参考来源：** 规则与校验参考 `robx/pzprjs`（MIT，Yin-Yang / Shiromaru-Kuromaru）；经典局部/拓扑传播规则（2×2 三同色、2×2 棋盘禁形、边界最多 2 次变色、单连通与割点强制）均为公开数学定理，洁净室独立实现。复用 `src/puregamebench/games/_solvers/union_find.py`。
- **核心规则：**
  - 网格大小为 `rows × cols`（至少 `4×4`）。部分格子为只读初始线索（`givens`：`"W"` 或 `"B"`）。
  - 玩家为所有非线索格填入 `"W"`（白）或 `"B"`（黑），可随时改色或清空为 `"."`。
  - 胜利条件：
    1. 所有格子均已填满（无 `"."`）。
    2. 全部 `"W"` 格构成 **单一** 四连通分量。
    3. 全部 `"B"` 格构成 **单一** 四连通分量。
    4. 不存在任何 `2×2` 子块 4 格全同色（全 `"W"` 或全 `"B"`）。
- **三档规格与默认限额 [设计者提议]：**

| 档位 | 网格尺寸 | 求解难度约束 | 线索留存参考 | `primary` 区间 | `max_tool_calls` / `max_steps` / `max_batch_size` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `easy` | `6×6` | 唯一解，纯传播 `branches == 0` | ~42–58% | `1000–1999` | `40 / 100 / 40` |
| `medium` | `8×8` | 唯一解，较高传播波次或轻度分支 | ~34–50% | `2000–2999` | `80 / 200 / 60` |
| `hard` | `10×10` | 唯一解，稀疏线索与更深传播/分支 | ~28–44% | `3000–3999` | `140 / 320 / 80` |

- **`payload` 结构 [设计者提议]：**
  ```json
  {
    "rows": 6,
    "cols": 6,
    "givens": [
      ".W..B.",
      "......"
    ]
  }
  ```
  每行长度 `cols`，字符仅限 `.` / `W` / `B`。
- **求解器与 4 条完备（Sound）传播规则：**
  1. **2×2 三同色：** 任一 `2×2` 内 3 格为 `X`、1 格为 `.` → 该空位必为 `not X`；若 4 格全 `X` 则矛盾。
  2. **2×2 对角棋盘禁形（Jordan 曲线定理）：** 矩形上任何合法解均不含 `[W, B / B, W]`；若对角 2 格为 `X`、第 3 格为 `not X`、第 4 格为 `.` → 第 4 格必为 `X`；若已成棋盘则矛盾。
  3. **外边界最多 2 次变色：** 顺时针遍历外圈边界格，任意合法解中 `W`/`B` 最多各成一段连续弧；若外圈已知色出现 `W...B...W...B` 交替（≥4 次变色）则矛盾；若两个已知同色 `X` 之间的某侧弧不含 `not X` 而另一侧已含 `not X`，则前者弧上全部空位必为 `X`。
  4. **单连通与割点强制（BFS / `UnionFind`）：** 对每种颜色 `X`，所有已知 `X` 格必须在 `{X ∪ .}` 诱导子图中同属一个连通分量（否则矛盾）；若某个空位是连接多个已知 `X` 格的必经割点（移除该空位后已知 `X` 格被拆散），则该空位必为 `X`。
  - *单测要求：* 必须在 `4×4` 及 `5×5` 随机题目上与朴素暴力枚举器交叉验证 **0 假阴性 / 0 假阳性**，确保 4 条传播规则绝对可靠。
- **生成器：**
  - 步骤 1：用带上述 4 条传播规则的随机化 MRV DFS 生成多样化的完整合法终盘（随机打乱优先尝试色与候选格）。
  - 步骤 2：随机洗牌全部坐标，按“先快速批量试删、再逐格贪心试删”策略挖空；每次试删以有界 `del_node_limit` 调用 `count_solutions(limit=2)`，仅在 `completed and count == 1` 时提交删除；挖至落入目标档位难度/线索率区间后，再执行一次高上限精确 `count_solutions(limit=2)` 终验（必须 `completed and count == 1`）。全程检查 `deadline_mono`。
  - `verify_puzzle()`：校验尺寸、字符合法性、`puzzle_hash`、唯一解（`unique=True`）及 `witness` 回放必胜。
- **Tool 接口 [设计者提议]：**
  - `set_cells(edits: list[{r: int, c: int, color: "W"|"B"|"clear"}])`：禁止修改 `givens` 格、禁止越界或重复 `(r, c)`（整批原子拒绝）；`steps_delta` 为实际发生状态变化的格数。填满且全部规则满足时自动返回 `TerminalReason.SOLVED`。
  - `clear_board()`：局内将所有非线索格重置为 `"."`（`chance_reset=False`），`steps_delta = 1`（若无变化则 `0`）。
- **ASCII / 文本呈现 [设计者提议]：**
  - 区分线索与玩家填色：`[W]` / `[B]`（只读线索）、` W ` / ` B `（玩家填入）、` . `（空），附行列号与状态摘要（已填数、白/黑连通分量数、`2×2` 同色违规列表）。
- **Snapshot（`schema_version: 1`, `game_id: "yinyang"`）：**
  - `state`: `{rows, cols, givens, grid, violations_2x2: [[r,c],...], white_components: int, black_components: int}`
  - `meta`: `{given_count, filled_count, empty_count, total_cells, white_count, black_count, violation_count, total_steps, solved}`
  - `anim_hint`: `{type: "idle"|"set_cells"|"clear_board"|"solved", cells?: [{r, c, color, prev}]}`
- **Three.js 3D 场景（`web/src/scenes/yinyang.ts`）：**
  - 温润木框 + 柔和亚光灰绿棋盘格；棋子采用圆润扁球形围棋子质感（象牙白 `W` 与黑曜石黑 `B`）；初始线索棋子带金属细底环区分不可移动；落子带弹性缩放动画；`2×2` 同色违规子块底部亮起红色警示框；连通分量 `> 1` 时在棋盘外框以状态指示灯区分。
- **匿名化禁词：** 提示词称 `game18`，禁止出现 `yin-yang`、`yinyang`、`shiromaru`、`kuromaru`、`阴阳`。

---

### 5.3 `marble_run`（`game19` — 3D 模块化积木轨道拼装，Spatial，Opt-in）

- **参考来源：** 仅借鉴 `Nurgak/Endless-Marble-Run`（MIT）的 CUBORO 风格单格模块化 3D 积木概念与 `jamescarruthers/marble_run` 的接口（socket）匹配思路；规则、离散状态机、生成器与 Three.js 场景均 **洁净室独立设计**。
- **坐标系与旋转：**
  - 三维体素网格 `(r, c, z)`，0-indexed：`r ∈ [0, rows-1]`（`N: r-1`, `S: r+1`），`c ∈ [0, cols-1]`（`W: c-1`, `E: c+1`），`z ∈ [0, layers-1]`（`z=0` 为底板地面，重力沿 `-z` 方向）。
  - 6 个面标识：水平 `"N"`, `"E"`, `"S"`, `"W"`，顶面 `"T"`（来自 `z+1`），底面 `"B"`（去往 `z-1`）。
  - 水平顺时针旋转 `rot ∈ {0, 90, 180, 270}`（俯视视角：`N → E → S → W → N`）。
- **6 种单格（1×1×1）可摆放积木（`rot = 0` 基准）：**

| `kind` | `rot = 0` 通道映射（`entry_face -> exit_face`） | 旋转含义 | 说明 |
| :--- | :--- | :--- | :--- |
| `straight` | `W -> E`, `E -> W` | `0/180` 东西，`90/270` 南北 | 双向水平直槽 |
| `turn` | `N -> E`, `E -> N` | `0:NE`, `90:ES`, `180:SW`, `270:WN` | 双向水平 90° 弯槽 |
| `drop` | `W -> B`, `T -> B` | 水平入口随 `rot` 转向（`0:W, 90:N, 180:E, 270:S`）；`T -> B` 始终开放 | 侧入下坠漏斗；叠加时自动构成多层竖井 |
| `ramp` | `T -> E` | 出口随 `rot` 转向（`0:E, 90:S, 180:W, 270:N`） | 承接上方落球并水平弹出 |
| `cross` | `W -> E`, `E -> W`, `N -> S`, `S -> N` | 旋转不变（接受 `0/90/180/270` 并规范为 `0`） | 上下独立双通道立交块（两条路互不串道，可各经过一次） |
| `spacer` | 无通道 | 旋转不变（规范为 `0`） | 纯实心支撑块，防止上方积木悬空 |

- **固定不可移除元素：**
  - `start`: `{r, c, z, exit_face}`（`exit_face ∈ {N, E, S, W}`），发射球体并赋予初始动量 `momentum = max_momentum`。
  - `goal`: `{r, c, z, entry_face}`（`entry_face ∈ {N, E, S, W, T}`），球体必须从指定 `entry_face` 进入。
  - `obstacles`: `list[{r, c, z}]`，实心障碍块（不可放置、不可进入，但 **可作为支撑** 承托其正上方 `z+1` 的积木）。
  - `checkpoints`: `list[{r, c, z}]`（中/高档启用），标记为必经检查点的可建造空位；玩家仍需在该格放置合适的轨道积木，且球体仿真轨迹必须经过每一个检查点后进入 `goal`。
  - *关卡不变量：* 题目给定的 `start`、`goal` 与 `obstacles` 自身全部满足落地支撑（在 `z=0` 或下方有固定 `obstacle` / `start` / `goal`）。
- **物理支撑与离散滚球规则（100% 确定性）：**
  1. **禁止悬空（支撑规则）：** 任意 `z > 0` 的已放置积木 `(r, c, z)`，其正下方 `(r, c, z - 1)` 必须被 `start`、`goal`、`obstacle` 或另一块已放置积木占据。`place_blocks` 与 `remove_blocks` 在 **整批变更应用后** 原子校验支撑关系、界内、不重叠与库存上限；任一违反则整批回滚（`valid=False, steps_delta=0`）。
  2. **动量与重力转移：**
     - 球体初始位于 `start` 内部，初始动量 `momentum = max_momentum`。
     - **首次发射与所有水平跨格**（`exit_face ∈ {N, E, S, W}`）采用完全统一规则：要求当前 `momentum >= 1`（否则在当前格出口处以 `out_of_momentum` 停住），跨入相邻格对应对面 `entry_face`，同时 `momentum -= 1`。因此从 `start` 跨入首个相邻格后，剩余动量为 **`max_momentum - 1`**（与从 `ramp` 出口水平发射完全一致）。
     - **垂直下落**（`exit_face == "B"`）：不消耗动量（`momentum == 0` 也可从 `drop` 落下），落入 `(r, c, z - 1)` 的 `"T"` 面，同时 **恢复满动量 `momentum = max_momentum`**。
     - 若到达 `goal`：检查 `entry_face == goal.entry_face`（否则 `wrong_goal_face`）及全部 `checkpoints` 均已访问（否则 `missing_checkpoints`）；全满足即判 **胜利（`TerminalReason.SOLVED`）**。
     - 其余失败原因：`out_of_bounds`（越出网格或 `z=0` 向下撞底板）、`empty_cell`（滚入空位）、`hit_obstacle`（撞上障碍或 `start` 外壁）、`blocked_face`（进入积木无对应通道的封闭面）。
  3. **有限终止数学证明：** 每一次水平跨格保持 `z` 不变且严格减少 `momentum`；每一次垂直下落严格减少 `z`（`z >= 0`）。故字典序二元组 `(z, momentum)` **每步严格递减**，绝不可能产生死循环；总跨格转移次数严格不超过 `layers * (max_momentum + 1) - 1`。
- **三档规格与默认限额 [设计者提议，已按审阅修正 `cross` 动量可达性]：**

  > *数学说明：* 单球同层正交双穿同一 `cross` 至少需要 6 次水平跨格（入 1 + `Z²` 最短回路 4 + 出 1），因此 `hard` 设 `max_momentum = 7`（预留 1 步缓冲，保证 `cross` 双穿数学可达且严格有限终止）。

| 档位 | 网格 `(rows, cols, layers)` | `max_momentum` | 检查点数 | 额外干扰库存 | 路径最小落差层数 | `primary` 区间 | `max_tool_calls` / `max_steps` / `max_batch_size` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `easy` | `4×4×3` | `3` | `0` | `0`（精确库存，无 `cross`） | `2`（`z=2 → 0`） | `1000–1999` | `30 / 120 / 24` |
| `medium` | `5×5×4` | `4` | `1–2` | `0–1` | `3`（`z=3 → 0`） | `2000–2999` | `50 / 220 / 36` |
| `hard` | `6×6×5` | `7` | `2–3` | `1–2`（每题至少 1 次真实 `cross` 双通道穿越） | `4`（`z=4 → 0`） | `3000–3999` | `80 / 340 / 48` |

- **`payload` 结构 [设计者提议]：**
  ```json
  {
    "rows": 4,
    "cols": 4,
    "layers": 3,
    "max_momentum": 3,
    "start": {"r": 0, "c": 0, "z": 2, "exit_face": "E"},
    "goal": {"r": 3, "c": 3, "z": 0, "entry_face": "W"},
    "obstacles": [{"r": 0, "c": 0, "z": 0}, {"r": 0, "c": 0, "z": 1}, ...],
    "checkpoints": [{"r": 1, "c": 2, "z": 1}],
    "inventory": {"straight": 2, "turn": 2, "drop": 2, "ramp": 2, "cross": 0, "spacer": 3}
  }
  ```
- **生成器（反向路径构造）：**
  - 在 `z = layers - 1` 放置 `start`（并在正下方 `z = 0..layers-2` 放置支撑 `obstacles`）。
  - 使用随机化回溯沿严格递减的 `(z, momentum)` 构造合法 3D 轨道至 `z = 0` 的 `goal`：
    - 避免把 `drop` / `ramp` / 轨道格放在彼此下方造成不可支撑或占用 `start` 支撑柱；允许 `cross` 在同层正交相交（`hard` 档要求至少 1 次真实 `cross` 双通道穿越或显著转向+多层拐折）。
    - 自动补齐所有悬空轨道格正下方的最小 `spacer` 支撑块（不覆盖路径格）。
    - 在非路径空位随机添加适量 `obstacles`（带支撑），封堵显而易见的直连近路。
    - 从玩家轨道格中抽取 `checkpoints`（中/高档）。
    - 统计精确库存（高档可追加 `1–2` 个冗余干扰块）。
    - 验证空盘 `simulate` 必败、`witness`（`place_blocks` + `simulate`）必胜、且所有固定元素落地支撑。
  - `verify_puzzle()`：校验网格范围、固定元素支撑、库存非负、`puzzle_hash`、空盘未解与 `witness` 必胜；返回 `unique=None`（多解构造题，与 `bridge_lab` / `sokoban` 一致）。
- **Tool 接口 [设计者提议]：**
  - `place_blocks(blocks: list[{r: int, c: int, z: int, kind: str, rot?: int}])`：批量放置或原位替换（替换时先退回旧块库存再扣新块库存，整批原子校验支撑/库存/不覆盖固定格/无重复坐标）；`rot` 默认 `0`，`steps_delta = len(实际变化格数)`。
  - `remove_blocks(cells: list[{r: int, c: int, z: int}])`：批量移除玩家放置的积木，整批原子校验移除后无剩余积木悬空；`steps_delta = len(实际移除格数)`。
  - `simulate()`：运行确定性滚球仿真（无参数，`steps_delta = 1`）。返回完整逐步轨迹、最终结果（成功或具体失败原因 + 停球坐标/面/剩余动量 + 检查点命中状态），并在 `StepOutcome.frames` 中生成带滚球位置的多帧快照（严格降采样至 `<= 32` 帧以对齐 `display/_state.py` 的 `_MAX_RECENT_FRAMES = 32`，始终保留起点、所有转折/落差/交叉/检查点关键节点与终态）；若成功则返回 `TerminalReason.SOLVED`。
  - `clear_board()`：局内清空所有玩家放置的积木并恢复库存（`chance_reset=False`），`steps_delta = 1`（若已空则 `0`）。
- **ASCII / 文本呈现 [设计者提议]：**
  - 按层从高到低（`z = layers-1` 至 `z = 0`）逐层打印对齐 2D 网格，使用无歧义 3 字符码：`S>E`（起点及出口）、`G<W`（终点及入口）、`OBS`（障碍）、`ST-`/`ST|`（直道）、`TNE`/`TES`/`TSW`/`TWN`（弯道）、`DWv`/`DNv`/`DEv`/`DSv`（漏斗及入口）、`RvE`/`RvS`/`RvW`/`RvN`（接球坡道及出口）、`CRS`（立交）、`SPC`（支撑）、`(*)`（未填检查点）、` . `（空）。
  - 附剩余库存汇总、检查点状态与最近一次 `simulate` 轨迹摘要。
- **Snapshot（`schema_version: 1`, `game_id: "marble_run"`）：**
  - `state`: `{rows, cols, layers, max_momentum, start, goal, obstacles, checkpoints, blocks: [{r, c, z, kind, rot}], inventory_remaining, last_sim: {ok, reason, checkpoints_hit, path: [{r, c, z, entry_face, exit_face, momentum}]} | null, ball_pos: {x, y, z, progress} | null}`
  - `meta`: `{placed_count, remaining_total, checkpoints_total, checkpoints_hit, sim_count, total_steps, solved}`
  - `anim_hint`: `{type: "idle"|"place"|"remove"|"simulate"|"clear_board"|"solved", changed?: [{r, c, z}], sim_path?: [...]}`
- **Three.js 3D 场景（`web/src/scenes/marble_run.ts`）：**
  - 浅橡木/石板网格底盘带行列坐标刻度；障碍块为哑光深灰石柱；玩家积木为半透明或温润原木色圆角块（`createRoundedBoxGeometry`），顶部与侧面清晰雕刻出凹槽通道方向（`straight` 凹槽、`turn` 90° 弧槽、`drop` 下陷漏斗孔+入口箭头、`ramp` 弧形出球坡面、`cross` 顶槽+正交内穿隧道、`spacer` 素面木块）；检查点为悬浮金色发光圆环；起点为青色发射门、终点为翠绿接球槽；`simulate` 时一枚高反光金属球（chrome sphere）沿 `sim_path` 3D 样条/折线平滑滚动、下落并在失败点轻弹高亮或入槽闪烁。
- **匿名化禁词：** 提示词称 `game19`，使用 `sphere` / `ball`、`track block`、`voxel`，**严禁**出现 `marble`、`marble run`、`cuboro`、`gravity maze`、`thinkfun`、`cube`（避免命中既有 `\bcube\b` 禁词检查）、`弹珠`。

---

## 6. 改动清单与文件影响面

### 新增文件
- `src/puregamebench/games/kakuro/{__init__,engine,generator,render,plugin}.py`
- `src/puregamebench/games/yinyang/{__init__,engine,generator,render,plugin}.py`
- `src/puregamebench/games/marble_run/{__init__,engine,generator,render,plugin}.py`
- `suites/official/{kakuro,yinyang,marble_run}.json`
- `web/src/scenes/{kakuro,yinyang,marble_run}.ts`
- `tests/games/test_{kakuro,yinyang,marble_run}.py`
- `web/src/scenes/__tests__/phase5Scenes.test.ts`

### 修改文件
- `src/puregamebench/core/protocol.py`：`OPT_IN_ONLY_GAMES`（4→7）、`GAME_PROMPT_CODES`（+`game17..19`）、`HISTORICAL_OFFICIAL_MANIFEST_GAMES`（`"v1.0"` 16 游戏映射）及 `__init__.py` 导出（如需）。
- `src/puregamebench/cli.py`：官方默认 `suite_version` 改为 `"v1.1"`；`_load_official_manifest_games()` 合并历史 `"v1.0"` 16 游戏映射。
- `suites/official/manifest.json`：升版至 `v1.1`（19 游戏 / 513 题，16 个旧条目 `file_hash` 零变化）。
- `web/src/scenes/registry.ts` + 重建 `web/dist/`。
- `pyproject.toml`：`description` 更新为 `19 games (12 core + 7 opt-in)`。
- `tests/games/contract.py`：第 260 行扩展 `assert meta.phase in (1, 2, 3, 4, 5)`。
- `tests/games/test_all_games_registry.py`：升级至 19 游戏 / 513 题 / `v1.1` / 7 可选 / 12 默认核心（324 题，满分 `810.0`），扩充匿名禁词正则，增加 16 个原始官方 JSON SHA-256 不变性校验。
- `tests/core/test_display_exporter_cli.py`：更新 `19` 断言，补充验证历史 `v1.0` 单题保持 `1/16` partial、历史 `v1.0` 16 题保持 `16/16` complete、`v1.1` `v2.0` 要求 12 核心。
- `web/src/scenes/__tests__/phase4Scenes.test.ts`（如存在精确等于 16 的场景列表断言则同步调整）。
- `README.md`、`docs/game-specs.md`、`docs/architecture.md`。

---

## 7. 验证策略

1. **游戏单元测试与暴力交叉验证：** `test_kakuro.py`、`test_yinyang.py`、`test_marble_run.py` 全部运行 `assert_plugin_contract()`；`kakuro` 与 `yinyang` 在小尺寸棋盘上与暴力枚举对比确保求解器 100% 完备；`marble_run` 覆盖全部 6 种积木×4 旋转、原子支撑回滚、动量耗尽/回满、检查点漏检、`cross` 双通道穿越与多帧仿真。
2. **官方套件校验：** `.venv/bin/pgb verify-suite --suite official` 输出 `19 game(s), 513 puzzles OK`；对比 `git diff suites/official/` 确认 16 个旧 JSON 文件零改动。
3. **跨栈与历史兼容测试：** `.venv/bin/pytest -q` 全绿（含 513 题全量提示词匿名防泄密扫描 + `v1.0` 16 题历史榜单兼容测试）；`web/` 下 `npm test` 与 `npm run build` 全绿。
4. **本地历史 DB 非破坏检查：** 对现有 `data/benchmark.db` 执行只读 `pgb leaderboard show --suite official --json`，确认既有 `v1.0` 16 游戏全量完赛记录仍位于 `leaderboard`（`16/16`）而非被降级到 `partial_leaderboard`。
5. **真实 LLM 最简关冒烟验证（用户指定）：** 在隔离的 scratch `--data-dir` 下，使用 `deepseek-flash` 模型分别对 `kakuro-easy-01`、`yinyang-easy-01`、`marble_run-easy-01` 各跑 1 局，核验工具调用解析、规则反馈、胜负判定、replay JSON 完整性及发往模型的 `messages`/`tools`/`feedback` 零泄名（不污染 `data/benchmark.db`）。
6. **安全扫描与文档核对：** 提交前运行密钥扫描确认无敏感信息；确认 `README.md` 19 游戏表与 `GAME_PROMPT_CODES` / `OPT_IN_ONLY_GAMES` 完全一致；推送前先本地展示 `git diff --stat` 与提交摘要并经用户确认。

---

## 8. 留给实现者自行决定的细节

- 三个游戏内部 `difficulty_metrics["primary"]` 在各自千位段内的具体加权系数公式（只要严格落入 `1000–1999` / `2000–2999` / `3000–3999` 且反映真实难度递增即可）。
- `kakuro` / `yinyang` 生成器中的内部重试次数、启发式挖空步长与确定性种子派生细节（只要单题远低于超时上限且严格通过 `count_solutions(limit=2) == 1`）。
- 三个游戏 `kakuro` / `yinyang` / `marble_run` 在 `hard` 档下 `marble_run` 的完整轨迹最多可达 `5 * 8 - 1 = 39` 次转移（含起点 40 节点）；`simulate()` 帧列表超过 32 帧时优先保留起点、每个 `turn`/`drop`/`ramp`/`cross`/检查点节点及终点，均匀抽稀中间 `straight` 帧至 `<= 32` 帧。
- 三个 Three.js 场景的具体色号、灯光微调、相机预设角度与材质粗糙度（复用现有 `engine3d/primitives.ts` 与 `canvasUtils.ts`）。
- 三个游戏 `render_rich()` 的 Rich 终端配色方案。

---

## 9. 参考来源

- `https://github.com/Nurgak/Endless-Marble-Run`（MIT — 3D 模块化积木滚球模拟概念参考）
- `https://github.com/jamescarruthers/marble_run`（无 License — 仅参考公开的接口匹配思路，未复用代码）
- `https://github.com/robx/pzprjs`（MIT — Yin-Yang 规则与校验参考）
- `https://github.com/DingYibin/puzzle-yin-yang`（无 License — 仅核查其为抓题求解器，未复用代码）
- `https://github.com/sen-ltd/kakuro`（MIT — Kakuro 约束传播与唯一解思路参考）
- `https://github.com/SKR-35/Kakuro-Generator`（Apache-2.0 — Kakuro 难度与确定性生成思路参考）
