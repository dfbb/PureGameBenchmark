# PureGameBenchmark 全面升级与架构重构设计文档

- **日期**：2026-12-04
- **状态**：已批准（Approved — 2026-12-05）
- **规模评级**：大型多阶段项目（Project，4 个交付阶段 + Phase 0 仓库整理）
- **参考来源**：[Simon Tatham's Portable Puzzle Collection](https://www.chiark.greenend.org.uk/~sgtatham/puzzles/)

> 标记说明：文中凡标注 **`[默认建议]`** 的条目，均由设计阶段暂定并附理由，审阅时可直接修改；未标注的核心需求均来自需求对齐确认。

---

## 1. 背景与意图（Intent & Why）

`PureGameBenchmark` 的目标是构建一个面向外部用户的**开源纯智力与效率 LLM Benchmark**，并由维护者基于本地历史测试库产出官方 **Leaderboard**。

与依赖视觉截图、代码沙箱或联网工具的评测不同，本基准要求模型仅凭**纯文本游戏状态描述**完成单人、无操作技巧门槛、规则清晰、难度分明的智力游戏，既衡量**纯推理能力（解题率与难度加权得分）**，也衡量**推理效率（Token 消耗、真实耗时、步数与预算利用率）**。

**成功标准**：让外部用户与研究者拥有一个**直观可视化、观感有趣、结果公平可复现、代码结构干净易读**的开源评测基准——既能在本地同时让 3 个 LLM 同屏竞技（终端 ASCII 与浏览器 Three.js 3D），也能在静态 Leaderboard 网页中查看全部历史测试结果并任意挑选 3 个 LLM 并行 3D 回放。

---

## 2. 目标、非目标与反目标

### 2.1 目标（Goals）

1. **统一架构与干净目录**：消除 `sokoban` / `cube` / `bridge_lab` 各自约 600 行重复 runner 代码，采用标准 `src/puregamebench/` 包布局与统一 `GamePlugin` 接口，零 C 编译依赖，便于阅读与社区贡献。
2. **16 款纯 Python 智力游戏**：保留现有 3 款、新增经典 5 款、精选 Simon Tatham 谜题集 8 款（P0 5 款 + P1 3 款），全部以纯 Python 实现引擎、ASCII 渲染、3D 状态快照与难度分级关卡生成器。
3. **双题库体系（`official` / `custom`）**：
   - `official`：预先生成、固定不变、公开提交到 Git 的标准题库，每款游戏 `easy / medium / hard` 各 **9 题**（共 **27 题/款**，16 款合计 **432 题**）。
   - `custom`：独立关卡生成器命令，每次运行随机生成一份新的 `custom` 题库；评测时可自由选择 `--suite official` 或 `--suite custom`。
4. **纯文本多轮交互 + 512K 自动截断**：仅向 LLM 提供纯文本局面与 `tool-use` 动作工具；保留完整多轮对话历史，当输入总长度超过 **512K tokens** 时自动按完整回合截断最早记录，只保留一条“前面共有 N 回合被截断”的摘要记录。
5. **三路并行实时测试与三种展示模式**：支持最多 **3 个 LLM 同时评测**，支持 **后台静默（`none`）**、**终端 ASCII 前台（`tui`）**、**浏览器 URL 实时 Three.js 3D（`web`）** 以及 **`tui,web` 同时展示**；全部测试结束（或 `Ctrl+C` 中断）时给出 **1 / 2 / 3 排名**。
6. **本地历史数据库与静态 Leaderboard 网页**：本地维护 SQLite 历史测试数据库，一键生成纯静态 Leaderboard 网页，**包含所有历史测试结果的回放**，并支持在网页端选择 **最多 3 个 LLM 并行 3D 回放**。

### 2.2 非目标（Non-Goals）

- **线上部署与发布托管**：静态网页的域名、CI 自动部署、CDN、GitHub Pages 发布均不在本设计范围内。
- **外部在线提交服务**：不包含用户账号、鉴权、云端 API 评测或 PR 自动验榜系统。
- **全量 40 款 Simon Tatham 谜题**：明确只收录精选的 8 款（见第 9 节），其余 32 款暂不纳入。
- **多模态输入与外部工具**：不向被测 LLM 提供图片/截图、代码执行器、文件系统或联网搜索。
- **终端/实时模式下的历史并行回放**：并行回放**仅**在静态 Leaderboard 网页中提供。
- **动作/反应类或多人博弈游戏**：仅覆盖单人纯智力题。

### 2.3 反目标（Anti-Goals — 即使“能跑”也算失败的情况）

- **静态站体积爆炸**：把含 512K 完整多轮 prompt 的原始 JSONL 直接打包进网页，导致首页加载卡死或单局回放动辄数十 MB。
- **榜单数据污染**：`custom` 题库、残缺测试或改过题面的 run 未经隔离直接混入 `official` 主榜排名。
- **截断破坏协议**：512K 截断时把 `assistant(tool_use)` 和 `user(tool_result)` 拆散，导致 Anthropic / OpenAI API 报 400 错误中断评测。
- **不可解或歧义关卡**：生成器产出无解关卡、应唯一解却有多解的逻辑题，或因浮点误差导致合法几何动作被误判（如七巧板）。
- **隐性原生编译门槛**：引入需要 `gcc`/`cmake`/`rust` 编译的必需依赖，违背选定纯 Python 路线的初衷。

---

## 3. 约束与当前仓库基线

### 3.1 现有代码基线（已核查）

| 路径 | 现状摘要 | 关键问题 |
|---|---|---|
| `run.py`（187 行） | 硬编码调度 3 个模块 | 无插件注册机制，无法扩展到 16 款 |
| `common/llm_client.py`（741 行） | 同步客户端，支持 `anthropic_message`、`openai_completion`、`openai_response`，支持流式回调与 `thinking=max` | 已有扎实基础，但三协议均未保存/回传原生 `thinking`/`reasoning` 块；`_stream_anthropic` 捕获任意 `BadRequestError` 时会静默移除 `thinking`/`betas`；Anthropic 仅读 `usage.input_tokens` 漏计缓存 token |
| `common/tui.py`（588 行） | Rich Live 单模型面板 + 帧队列播放线程 | 硬编码 `sokoban_to_rich` / `cube_to_rich`，不支持 3 模型并列 |
| `common/trajectory.py`（50 行） | 每关写完整 JSONL 回合日志 | 缺少精简 3D 回放帧格式 |
| `common/history.py`（27 行） | 追加 Markdown 摘要到 `historyrecord.md` | 无法做多维筛选、去重与榜单聚合 |
| `sokoban/`（`game.py` 281 行、`test.py` 584 行） | 12 题（全为 10×10、4 箱，易/中/难各 4 题，`pushes` 20–41 跨档重叠，无参考解），中文 prompt | 无 `MAX_DURATION_SEC` 限时，runner 与另两款高度重复 |
| `cube/`（`game.py` 306 行、`test.py` 618 行） | `puzzles.json` 含 `2/easy..hard` 与 `3/easy..hard` 6 个桶（仅存 `state` 串无还原序列，`2/easy` 含 2 步题，`3/hard` `distance` 为 `null`），英文 prompt，限时 600s | 默认只跑 2×2，与 `sokoban`/`bridge_lab` 语言不统一 |
| `bridge_lab/`（`engine.py` 1822 行、`anim.py` 288 行、`test.py` 645 行） | 6 个手写物理桁架关卡（simple/medium/complex 各 2 关，无原题面参考解；`test_engine.py:84` 通过样例修改了 `resilience` 条件），2 次提交机会，中文 prompt 与中文诊断 | `test_engine.py` 散落在业务目录内且断言中文子串（如 `L123` `"重合"`）；缺少关卡生成器 |
| `tests/` | `test_common.py`、`test_games.py` | 未收拢 `bridge_lab/test_engine.py` |
| 根目录 | 缺少 `pyproject.toml`；`.gitignore` 已忽略 `logs/`、`results/` | 历史 `logs/`、`results/` 曾被追踪，当前工作区含 232 条删除记录及 **6 个未提交的代码/文档修改**（`README.md`、`bridge_lab/engine.py`、`bridge_lab/test_engine.py`、`cube/game.py`、`cube/test.py`、`tests/test_games.py`） |

**工作区保护约束**：重构实施时**严禁**覆盖或丢弃上述 6 个文件中的未提交改动，须在其最新内容之上做迁移；`logs/` 与 `results/` 的 Git 索引清理仅做 `git rm --cached` / 提交已删除记录，不误删用户未追踪的本地新数据。

### 3.2 运行环境与依赖约束

- **Python**：`>= 3.11`（本机已验证 `Python 3.14.4`）。核心运行依赖保持轻量：`anthropic`、`openai`、`pyyaml`、`rich`、`numpy`（现有依赖，均为成熟 wheel），外加 Web 实时模式可选纯 Python/轻量 WebSocket 依赖（`[web]` extra）。
- **前端构建与打包资源定位**：Node.js `>= 20`（本机已验证 `v24.22.3` + `npm`），使用 Vite + TypeScript + Three.js。构建 wheel 时将只读资产（`suites/official/` 与 `web/dist/`）纳入 `puregamebench` 包内资源，运行时统一通过 `importlib.resources` 读取（源码目录 editable 运行同样命中），避免脱离仓库目录后找不到官方题库或前端产物。
- **可写路径解析**：配置文件按 `--config` → `./config.yaml` 解析；本地可写数据目录按 `--data-dir` → 环境变量 `PGB_DATA_DIR` → `./data` 解析；`custom` 题库在仓库内默认写 `./suites/custom/`，脱离仓库运行时默认写 `<data_dir>/custom_suite/`（可用 `--custom-dir` 显式覆盖）。
- **开源协议与洁净实现**：仓库遵循现有 `LICENSE`；8 款精选谜题参考 Simon Tatham 谜题集（MIT）公开规则以**纯 Python 洁净实现**，不复制 C 源码，并在 `README.md` 与文档中致谢来源。

---

## 4. 备选方案与选型（Approaches）

| 方案 | 核心做法 | 优点 | 缺点 / 风险 | 结论 |
|---|---|---|---|---|
| **路线 1：混合引擎（Python + SGT C 桥接）** | 8 款精选 + `Solo`/`Mines` 编译为轻量无头 `libsgp`，Python 通过 `ctypes` 调用 `new_desc` 与 `execute_move` | 唯一解与逻辑难度分级生成器久经验证，开发快 | 外部用户源码安装需本机 C 编译器（`gcc`/`clang`），仓库混杂 C/Python 两种语言 | 弃用 |
| **路线 2：全 16 款纯 Python 实现** | 全部 16 款游戏引擎、求解器、生成器均以纯 Python 实现；前端用共享单 WebGL 底座 + 16 款专属 Three.js 3D 场景 | 零 C 编译依赖，`pip install` 即用；代码统一干净、极利阅读与开源贡献；缩减到 16 款后工作量可控 | `loopy`、`bridges`、`pattern`、`dominosa`、`sudoku` 需自写高质量 CSP/回溯求解器以保证唯一解与难度区分 | **已选定** |
| **路线 3：Emscripten WASM + 2D 贴图 3D 展板** | 编译 SGT 为 WASM，其余谜题把 2D Canvas 贴到 3D 桌面 | 跨平台免 `gcc`，前期出图快 | 本机无 `emcc`，引入 WASM 工具链与运行时；2D 贴图明显削弱 3D 视觉趣味性 | 淘汰 |

**选定理由**：当 SGT 收录范围从 40 款聚焦到 8 款后，总规模为 **16 款游戏 / 432 道 `official` 题**。全纯 Python 实现彻底消除了外部用户的编译门槛，并最大化契合“结构清晰干净、便于阅读”的开源项目诉求。

---

## 5. 项目目录与结构优化方案

### 5.1 目标目录树

```text
PureGameBenchmark/
├── pyproject.toml                   # 统一项目元数据、依赖、可选 extras 与 `pgb` CLI 入口
├── README.md                        # 项目总览、快速开始、16 款游戏一览、CLI 用法
├── LICENSE
├── .gitignore                       # 忽略 config.yaml、data/、suites/custom/、web/node_modules/
├── config.yaml.example              # 模型配置模板
├── run.py                           # [默认建议] 薄兼容入口，转发旧参数到 `pgb run`
├── src/
│   └── puregamebench/
│       ├── __init__.py
│       ├── cli.py                   # 统一 CLI：run / generate / verify-suite / leaderboard / list-games
│       ├── core/                    # 零游戏耦合的核心层
│       │   ├── __init__.py
│       │   ├── config.py            # config.yaml 加载、环境变量解析、ModelConfig
│       │   ├── llm_client.py        # 多协议同步客户端（Anthropic / OpenAI Chat / Responses）
│       │   ├── context.py           # 512K 完整回合截断器 + token 估算/锚定
│       │   ├── protocol.py          # GamePlugin / GameInstance / StepOutcome / PuzzleSpec / TerminalReason
│       │   ├── events.py            # EventBus 与标准事件/帧数据类
│       │   ├── runner.py            # 单局评测循环（预算、超时、重试、截断、帧发射）
│       │   ├── orchestrator.py      # 最多 3 模型并发调度器 + 1/2/3 排名计算
│       │   └── registry.py          # 游戏插件注册表（自动发现与元数据查询）
│       ├── display/                 # 仅订阅 EventBus 的展示后端
│       │   ├── __init__.py
│       │   ├── headless.py          # 静默/后台模式（零刷屏，仅错误或收尾摘要）
│       │   ├── tui.py               # Rich Live 1~3 列并行 ASCII 面板 + 窄屏自适应 + 1/2/3 领奖台
│       │   └── web_server.py        # 本地 HTTP + WebSocket 实时观战服务（支持断线/后加入快照同步）
│       ├── storage/                 # 持久化与静态站导出
│       │   ├── __init__.py
│       │   ├── db.py                # SQLite（WAL 模式）batches / runs / level_attempts 读写
│       │   ├── trajectory.py        # 原始完整 JSONL 日志写入（仅留本地 data/logs/）
│       │   ├── replay.py            # 精简 3D 回放文件写入与读取（data/replays/）
│       │   └── exporter.py          # 静态 Leaderboard 网页与数据导出（data/site/）
│       ├── suites/                  # 题库加载、生成调度与校验
│       │   ├── __init__.py
│       │   ├── loader.py            # official / custom 读取与 SHA-256 校验
│       │   └── generator.py         # 批量并行生成器（默认生成 custom，保护 official 不被误覆盖）
│       └── games/                   # 16 款游戏插件（每款一个自包含子包）
│           ├── __init__.py
│           ├── _solvers/            # 公共纯 Python 求解工具（如 exact cover / union-find / exact sqrt2）
│           ├── sokoban/             # 每个游戏子包统一结构：
│           │   ├── __init__.py      #   导出 Plugin 类并注册元数据
│           │   ├── engine.py        #   纯规则状态机（无 I/O、无 LLM 依赖）
│           │   ├── generator.py     #   3 档关卡生成器 + 可解/唯一解校验器
│           │   ├── render.py        #   ASCII 文本渲染 + Rich 配色 + 3D snapshot 序列化
│           │   └── plugin.py        #   Prompt、tool schema、动作解析、预算与 GamePlugin 适配
│           ├── cube/
│           ├── bridge_lab/          #   含 anim.py 迁移出的物理帧生成逻辑
│           ├── sudoku/
│           ├── minesweeper/
│           ├── freecell/
│           ├── klotski/
│           ├── tangram/
│           ├── blackbox/
│           ├── bridges/
│           ├── loopy/
│           ├── dominosa/
│           ├── guess/
│           ├── pattern/
│           ├── flip/
│           └── pegs/
├── suites/
│   ├── official/                    # 固定公开题库（每款 27 题，共 432 题，进 Git）
│   │   ├── manifest.json            # 版本号、生成规范、各文件 SHA-256
│   │   ├── sokoban.json
│   │   └── ... (16 files)
│   └── custom/                      # 本地随机生成的自定义题库（.gitignore，仅保留 .gitkeep）
├── web/                             # Vite + TypeScript + Three.js 前端（实时观战 + 静态榜单/回放共用）
│   ├── package.json
│   ├── tsconfig.json
│   ├── vite.config.ts
│   ├── index.html
│   └── src/
│       ├── main.ts                  # 路由：Leaderboard / Run 详情 / 3路并行回放 / Live 实时观战
│       ├── api/                     # 静态 JSON 加载器 + WebSocket 实时客户端
│       ├── engine3d/                # 单 WebGLRenderer 三分屏 scissor 管理器、公共灯光/相机/动画插值
│       ├── scenes/                  # 16 款游戏的专属 Three.js 场景渲染器（共享 primitives）
│       ├── pages/                   # LeaderboardPage / ParallelReplayPage / LiveArenaPage
│       └── components/              # 排名表、效率散点图、同步播放条、HUD 卡片、思考摘要抽屉
├── tests/                           # 全部测试统一收拢
│   ├── core/                        # config / llm_client / context 512K 截断 / runner / orchestrator
│   ├── storage/                     # SQLite / replay / exporter
│   ├── suites/                      # official manifest 校验 / custom 生成
│   └── games/                       # 16 款游戏的规则/生成器/快照契约测试（含原 bridge_lab/test_engine.py）
├── docs/
│   ├── architecture.md              # 架构与新增游戏插件贡献指南
│   ├── game-specs.md                # 16 款游戏文本协议速查
│   └── superpowers/specs/           # 设计规范文档
└── data/                            # 全部本地运行产物（.gitignore；wheel 场景由 --data-dir 指定）
    ├── benchmark.db                 # SQLite 历史测试数据库
    ├── logs/                        # 原始完整多轮 JSONL（按 attempt_id 命名，仅本地审计）
    ├── replays/                     # 精简回放 JSON（按 attempt_id 命名）
    └── site/                        # `pgb leaderboard build` 产出的纯静态网页目录
```

### 5.2 模块依赖边界规则

为防止代码随游戏增加重新腐化，严格执行单向依赖：

- `games/<id>/engine.py` **只能**依赖 Python 标准库、`numpy` 与 `games/_solvers/`；禁止引入 `llm_client`、`rich`、`sqlite3` 或任何网络库。
- `core/` **不得**硬编码导入任何具体游戏实现或展示后端，只依赖 `protocol.py` 和 `registry.py`。
- `display/` 与 `storage/` **只**通过订阅 `EventBus` 事件与读写标准数据模型工作，彼此解耦。
- 所有 16 款游戏子包遵循**完全一致的 4 文件结构**（`engine.py`、`generator.py`、`render.py`、`plugin.py`），阅读任意一款即可举一反三。

### 5.3 旧路径迁移映射

| 旧路径 | 新路径 | 处理说明 |
|---|---|---|
| `common/config.py` | `src/puregamebench/core/config.py` | 保留环境变量解析与 `ModelConfig` |
| `common/llm_client.py` | `src/puregamebench/core/llm_client.py` | 保留三协议与流式回调；补齐原生 `thinking`/`reasoning` 块保留回传、Anthropic 缓存 token 计入、context-length 错误分流（不误降级 `thinking`） |
| `common/trajectory.py` | `src/puregamebench/storage/trajectory.py` | 写入 `data/logs/`，补充截断元信息 |
| `common/tui.py` | `src/puregamebench/display/tui.py` | 抽离游戏专属渲染到各 `games/<id>/render.py`，改造为 1~3 列并列面板 |
| `common/history.py` | 废弃（由 `storage/db.py` 替代） | 历史查询改走 `pgb leaderboard show` 与静态网页 |
| `sokoban/game.py` | `src/puregamebench/games/sokoban/engine.py` | 拆分 `render.py`、`plugin.py`、`generator.py` |
| `sokoban/test.py` | 废弃（逻辑合并入 `core/runner.py`） | 消除约 580 行重复代码 |
| `cube/game.py` / `cube/test.py` | `src/puregamebench/games/cube/*` | 保留未提交改动后拆分迁移 |
| `bridge_lab/engine.py` / `anim.py` | `src/puregamebench/games/bridge_lab/*` | 保留未提交改动后拆分迁移 |
| `bridge_lab/test_engine.py` | `tests/games/test_bridge_lab_engine.py` | 统一归入 `tests/` |
| `sokoban/puzzles.json` 等 | `suites/official/<game>.json` | 保留既有题面作为基线并补齐至每款 27 题 |
| 根目录 `logs/`、`results/` | 移至 `data/` 并清理 Git 索引 | 提交已有删除记录，确保仓库体积干净 |

---

## 6. 核心架构与数据流

```mermaid
flowchart LR
    CLI["CLI (pgb run)"] --> ORCH["Orchestrator (<=3 Worker Threads)"]
    ORCH --> W1["Worker 1: Model A"]
    ORCH --> W2["Worker 2: Model B"]
    ORCH --> W3["Worker 3: Model C"]
    W1 -->|"GamePlugin + ContextTruncator(512K) + LLMClient"| BUS["Thread-Safe EventBus"]
    W2 --> BUS
    W3 --> BUS
    BUS --> H["Headless Display"]
    BUS --> TUI["Rich ASCII TUI (1-3 cols)"]
    BUS --> WS["Local WebSocket Server (1-3 cols)"]
    BUS --> DB["SQLite Writer (data/benchmark.db)"]
    BUS --> RAW["Raw JSONL Writer (data/logs/)"]
    BUS --> REP["Compact Replay Writer (data/replays/)"]
    DB --> EXP["Static Site Exporter"]
    REP --> EXP
    EXP --> SITE["data/site/ (Leaderboard + 3-Way Replay)"]
    WS --> BROWSER["Browser Live 3D View"]
```

### 6.1 统一 `GamePlugin` / `GameInstance` 协议

- **`GameMeta`**：`id`、`name`、`phase`（`1..4`）、`category`（如空间规划/拓扑推理/逆向因果）、`version`、`has_hidden_state: bool`、`default_limits: LevelLimits`。
- **`GamePlugin`**：
  - `meta: GameMeta`
  - `create_instance(puzzle: PuzzleSpec) -> GameInstance`
  - `generate_puzzle(tier: Tier, rng: random.Random, index: int) -> PuzzleSpec`
  - `verify_puzzle(puzzle: PuzzleSpec) -> VerifyResult`（校验合法性、可解性、以及需要时的唯一解）
- **`GameInstance`**：
  - `system_prompt() -> str`
  - `initial_message() -> str`
  - `tools() -> list[dict]`
  - `apply_tool_call(name: str, arguments: dict, budget: StepBudget) -> StepOutcome`：执行前传入剩余预算 `StepBudget(remaining_steps, remaining_calls, max_batch_size)`，防止单次批量调用越过步数上限后才通关（对齐现有 `sokoban/test.py:250` 与 `cube/test.py:322`）。`StepOutcome` 返回纯文本 `feedback`、`steps_delta`、`chance_reset: bool`、`valid: bool`、`terminal: TerminalReason | None`、子动画 `frames: list[dict]`、`action_label: str`、`extra_metrics: dict`。明确区分**单次机会内步数**（如 `sokoban` `restart`/死局重置 `steps_in_chance`）与**累计总步数**（用于效率统计与决胜）。
  - `render_ascii() -> str`（供 LLM 纯文本与降级输出）
  - `render_rich() -> RenderableType`（供 Rich TUI 上色展示，默认回退到 `render_ascii()`）
  - `snapshot(reveal_secret: bool = False) -> dict`（供 Three.js 实时渲染与精简回放；含 `schema_version`、`game_id`、`state`、`meta`、`anim_hint`）
  - `public_secret_truth() -> dict | None`（仅隐藏信息游戏在终局/回放中提供真值，**绝不**传给 LLM）

### 6.2 标准事件流（`EventBus`）

线程安全的发布/订阅总线，携带单调递增 `seq` 与毫秒级时间戳 `ts_ms`。**持久化与展示隔离**：数据库/轨迹写入不与慢前端共享阻塞队列；`TUI` 与 `WebServer` 各自消费**独立的有界队列**，高频 `token_delta` 在队列繁忙时自动合并/丢弃旧预览，确保慢浏览器绝不拖慢评测或阻塞落盘。

- 批次级：`batch_started`、`batch_finished`（附最终排名列表）
- 模型槽位级：`slot_assigned`（slot `0 | 1 | 2`）、`model_started`、`model_finished`
- 关卡级：`level_started`（含初始 `snapshot` 与 ASCII/Rich 帧）、`level_finished`（含 `passed`、`score`、`terminal`、`duration_ms`、token 与真值）
- 回合级：`turn_started`、`token_delta`（流式文本）、`token_counts`（流式 token 增量）、`frame_emitted`（含多步批量动作的子帧，如推箱子逐步推进、造桥车辆过桥采样、激光路径动画）、`turn_truncated`（记录本次截断了多少早期回合）、`turn_completed`

### 6.3 统一预算与终局状态

为每款游戏建立统一的 `LevelLimits`（按 `easy / medium / hard` 可分档覆写）：

- `max_duration_sec`：单关真实墙钟超时（补齐原 `sokoban` 缺失限时的问题）。**`[默认建议]`** 鉴于推理模型在难题（如 `bridge_lab`、`sokoban`）上常需 600–1500s，默认按档位放宽为 `easy: 600s`、`medium: 900s`、`hard: 1800s`，并授权实现者为 16 款游戏拟定初版 `LevelLimits`（含 `blackbox` `hard` 最大射线预算），在冻结 `official v1.0` 前按试跑结果校准并锁定进 `rules_version`。
- `max_tool_calls`：最大工具调用次数
- `max_steps`：最大有效步数/动作数（如 `bridge_lab` 对应 `max_attempts = 2`），配合 `max_batch_size` 限制单次批量动作上限
- `max_chances`：最大重开机会数（如 `sokoban = 3`，无重开游戏为 `1`）
- `max_empty_retries`：连续未调用工具的重试上限（默认 `3`）
- **`[默认建议]`** 提示词语言与交互：面向国际开源社区统一采用**英文提示词**（解决目前 `sokoban`/`bridge_lab` 中文与 `cube` 英文混用问题），统一采用 **`tool-use` 结构化 JSON 动作调用**。**`bridge_lab` 最小改动边界**：保持 `bridge_lab/engine.py` 数值逻辑与中文诊断原文不变（不破坏现有 `test_engine.py` 中文子串断言），仅在 `games/bridge_lab/plugin.py` 做英文诊断映射，并在 `suites/official/bridge_lab.json` 提供英文 `title`。

标准 `TerminalReason` 枚举：
`solved` | `out_of_calls` | `out_of_steps` | `out_of_time` | `out_of_chances` | `deadlock` | `failed_final_attempt` | `context_overflow` | `empty_response_limit` | `api_error` | `interrupted`。

**终局判定优先级**（如恰好在最后 1 步/最后 1 次调用通关）：
`solved` > `deadlock` / `failed_final_attempt` > `out_of_steps` > `out_of_chances` > `out_of_calls`。

**单调时钟截止时间（替代单纯 chunk read timeout）**：HTTPX 流式读取超时仅按数据块间隔计算，持续慢速吐字的流会越过单关限时。runner 为每关记录唯一 `deadline = time.monotonic() + max_duration_sec`，贯穿整个请求、重试与流式读取循环：每次请求以剩余时间设超时、**每收到一个流式事件均检查 `deadline` 与全局 `stop_event`**，超时立即 `close()` 中止在途流并标记 `out_of_time`（保留已统计 token）。

### 6.4 512K Token 完整多轮历史截断与推理块续传

每次调用 `LLMClient.chat()` 前，`ContextManager` 对当前对话历史执行检查：

1. **有效输入上限**：**`[默认建议]`** 全局硬上限 `MAX_CONTEXT_TOKENS = 512_000`（十进制 512K）。若模型在 `config.yaml` 中配置了更小的原生窗口 `max_context_tokens`，则有效输入上限为 `min(512_000, max_context_tokens - output_reserve)`；预留 **5% 安全余量** 提前触发截断，且**从第 1 轮起**即计入 `system_prompt`、`tools` schema 与固定初始题面。
2. **Token 估算与缓存计入**：
   - 以上一轮 API 返回的总输入 token 为精确锚点，对新增回合做保守本地估算（纯 Python 字符/字节启发式，裁剪后同步扣减并重算）。
   - **Anthropic 计数修正**：总输入 token 统一计为 `input_tokens + cache_creation_input_tokens + cache_read_input_tokens`（同时单独记录缓存明细供效率分析），修正原代码仅读 `usage.input_tokens` 导致的漏计。
3. **三协议原生推理块续传（防 400 与失忆）**：
   - `ChatResponse` 保留协议要求的原生输出块（如 Anthropic 带 `signature` 的 `thinking` 块、OpenAI Responses `reasoning` item、DeepSeek `reasoning_content`），多轮续传时**原样回传**，并在精简回放中另存可读的推理摘要片段。
   - **修复 `_stream_anthropic` 误降级**：不再对任意 `BadRequestError` 静默剥离 `thinking` / `betas`；语境超限错误直接交回 `ContextManager` 截断并**保留本次评测的 `thinking` 设置**。
4. **按完整回合原子截断**：
   - 将消息划分为：固定头部（`system_prompt` + 标记为固定静态题面的首帧说明）与顺序回合列表 `Turn_1..Turn_k`。
   - 每个 `Turn_i` 必须包含**完整的 `assistant`（含原生推理块与全部 `tool_use`）及紧随其后的 `user`（含全部对应 `tool_result`）**，严禁拆散配对（确保 Anthropic Messages、OpenAI Chat、OpenAI Responses 三协议均合法）。
   - 超限时从最早的 `Turn_1` 起逐个整回合移除，累加 `truncated_turn_count` 并重算长度，**始终至少保留最近 1 个完整回合**（第 1 轮则保留初始消息）。
5. **单条截断摘要记录**：在固定头部之后、保留的最早回合之前，插入（或原地更新为）**唯一一条**提示记录（不堆叠多条）：
   ```text
   [History Truncated: the earliest {N} turn(s) were omitted because total input exceeded the context token limit.]
   ```
6. **兜底重试与溢出终局**：若上游 API 仍返回 `context_length_exceeded` 类错误，持续裁剪最早保留回合（每次至少 1 轮、按比例加速压低以适配 128K/200K 模型）后重试；**若仅剩固定头部 + 最近 1 个回合（或首轮）仍超限，则立即终止并记为 `context_overflow`**，绝不死循环重试同一请求。真实截断数写入 `level_attempts.truncated_turns` 与 `data/logs/`。

---

## 7. 三路并行实时测试、展示模式与 1/2/3 排名

### 7.1 并发调度模型

- `LLMClient` 为同步 SDK 客户端，采用 `ThreadPoolExecutor(max_workers=slot_count)` 并发，**每个模型独立线程、独立 `LLMClient`、独立 `GameInstance`、独立计时器**，互不阻塞、不共享可变状态。
- 实时展示槽位固定最多 **3 路**（`slot 0, 1, 2`）。
- **`[默认建议]`** 若 `--models` 传入 **1~3 个模型**，全部同时开跑；若传入 **超过 3 个模型**，在 `tui`/`web` 模式下按最大并发 3 路排队补位（一个模型跑完所有关后下一模型接管空槽位），在 `none` 静默模式下允许通过 `--concurrency N` 显式调高。
- 3 个模型按相同关卡顺序执行（如先易后难），方便观众实时对比同关表现；但快模型**无需等待**慢模型即可进入下一关，保证各模型耗时与效率统计真实准确。
- **`Ctrl+C` 优雅中断与 `--resume`**：收到中断信号时立即停止排队补位，置位共享 `stop_event` 并关闭所有在途 HTTP 流，将中止中的关卡记为 `interrupted`，等待已完成关卡的回放与 SQLite 写入确认后再打印汇总排名。提供轻量 `pgb run --resume <batch_id>`：查询 SQLite 跳过该批次中已完成且非 `api_error` / `interrupted` 的关卡，仅补跑缺失或失败项（不引入重型工作流框架）。

### 7.2 四种可组合展示模式（`--display`）

- **`--display none`（后台静默）**：不启动 Rich Live 或 Web 服务，仅落盘 SQLite / JSONL / 精简回放；支持 `--quiet` 抑制过程输出，适合 `nohup` / `tmux` / 后台批跑。
- **`--display tui`（终端 ASCII 前台）**：
  - 1 模型时为全宽单列布局（沿用现有清晰分区）。
  - 2~3 模型时为 **2 列 / 3 列并列实时 ASCII 面板**，每列独立显示：模型名、当前游戏/关卡/难度、实时着色 ASCII 局面、最近动作与反馈、步数/调用次数/计时/流式 Token、已通关数。
  - **窄终端降级**：当终端宽度 `< 120` 列（3 路）或 `< 80` 列（2 路）时，自动切换为紧凑纵向堆叠卡片或单主视图 + 另两路摘要条，避免 Rich 布局撕裂。
- **`--display web`（浏览器 URL 实时 3D）**：
  - 启动本地 HTTP + WebSocket 服务（默认绑定 `127.0.0.1:0` 自动选空闲端口或 `--port 8765`），终端打印可点击 URL（如 `http://127.0.0.1:8765/#/live`），可选 `--open` 自动打开系统浏览器。
  - 复用 `web/` 的 **单 `WebGLRenderer` 三分屏组件**（每路 `OrbitControls` 绑定各自覆盖层 DOM `<div>` 隔离拖动输入，详见 §10.3），同时展示最多 3 个模型的实时 Three.js 3D 局面与动画、HUD 指标、实时流式输出预览。
  - 服务端在内存中缓存每个槽位的**最新完整 snapshot + 进度元数据**，浏览器中途打开或刷新页面可立即同步当前局面，无需从头重连。
  - 测试结束后默认打印结果并退出（或提供 `--keep-web` 保持页面可继续查看最终 1/2/3 领奖台直到 `Ctrl+C`）。
- **`--display tui,web`（同时展示）**：`EventBus` 同时扇出到 `TUI` 与 `WebServer`，终端和浏览器同步刷新。

### 7.3 结束时的 1 / 2 / 3 排名与入榜规则

全部测试结束（或 `Ctrl+C` 优雅中断）时，CLI/TUI 与 Web 实时页均展示清晰的 **#1 / #2 / #3 排名**（若超过 3 个模型则完整列出全部名次并高亮前三）。

- **`[默认建议]` 主排序指标**：**难度加权总分**
  - `easy` 通过 = **1 分**，`medium` 通过 = **2 分**，`hard` 通过 = **3 分**。
  - 单款游戏满分 = `9×1 + 9×2 + 9×3 = 54` 分；16 款全套 `official` 满分 = **864 分**。
- **`[默认建议]` 同分决胜顺序（越低越优，体现效率）**：
  1. 总 Token 消耗（`total_input_tokens + total_output_tokens`，其中 `total_input_tokens` 含缓存 token `cache_read` + `cache_creation`）更少者胜
  2. 总真实耗时（`total_duration_ms`）更短者胜
  3. 总执行步数（`total_steps`）更少者胜
  4. 仍完全相同则并列。
- **官方主榜入榜与去重口径**：
  - **模型身份键**：**`[默认建议]`** `(model, thinking)` 视为独立实体（同一模型的 `thinking=none` 与 `thinking=max` 各自独立上榜，互不覆盖）。
  - **严格分组与完整性**：主榜按 `(suite_version, rules_version)` 与各游戏 `file_hash` 分组；单游戏 `run` 必须**覆盖该游戏全部 27 题且零 `api_error` / `interrupted`** 才标记 `is_complete = true` 并具备入榜资格。全量总榜允许**跨 `batch` 聚合**同一模型在各款游戏上的完整 `run`（因全套 432 题耗时较长）；未凑齐全部游戏的模型仅在“部分覆盖”视图展示，不混入完整总榜。
  - **默认去重**：**`[默认建议]`** 每个 `(model, thinking, game_id)` 取**最新（latest）**一条 `is_complete = true` 的 run，避免取最高分引入 `pass@k` 刷榜偏差（网页端可切换查看全部历史 run）。
- **中断批次排名公平性**：`Ctrl+C` 提前结束时，实时 **#1 / #2 / #3 排名仅在各模型共同完成的关卡交集上计算**（同时明确标出各模型各自完成题数），防止早停/慢速模型因少跑题而用更低累计 Token 赢下同分决胜。
- **同步展示的效率辅助指标**：总通过题数与通过率（%）、易/中/难分档通过数、平均每通关题 Token（含缓存占比）、平均每通关题耗时、触发截断次数、`bridge_lab` 通过时的平均材料成本（附加指标）。

---

## 8. 题库体系与关卡生成器

### 8.1 `official` 与 `custom` 题库约定

| 维度 | `official` 题库 | `custom` 题库 |
|---|---|---|
| 路径 | `suites/official/<game>.json` + `manifest.json` | `suites/custom/<game>.json` + `manifest.json` |
| Git 状态 | **进 Git，公开固定不变** | **`.gitignore` 忽略**（本地按需生成） |
| 题目规模 | 每款严格 **9 易 + 9 中 + 9 难 = 27 题**（16 款共 **432 题**） | 默认每款 9+9+9 = 27 题（支持 `--per-tier K` 自定义） |
| 生成方式 | 预先生成、全量校验、带 SHA-256 冻结 | 独立命令 `pgb generate`，**每次运行随机生成新题库**（可选 `--seed` 复现） |
| 覆盖保护 | 默认禁止覆盖；仅维护者传 `--freeze-official --force` 可重建；分阶段使用独立版本号（`v0.1`/`v0.2`/`v0.3`/`v1.0`） | 写入临时目录校验通过后原子替换，失败时保留上一份 `custom`；局部 `--games` 重生成时同步发布含逐游戏 `file_hash` 的新 `manifest.json` |
| 评测选择 | `--suite official`（默认） | `--suite custom`（若不存在则报错提示先运行 `pgb generate`） |
| 榜单归属 | 计入官方主榜 | 单独标记 `suite_type='custom'` + `suite_id`，**不混入主榜**，但保留完整历史记录与 3D 回放 |

### 8.2 统一题库 JSON 封装格式

每个 `<game>.json` 包含：
- 顶层：`game_id`、`schema_version`、`suite_type`、`suite_id`（`official` 为 `v1.0`，`custom` 为 `custom-YYYYMMDD_HHMMSS-<rand8>`）、`generated_at`、`puzzles: [...]`。
- 每道 `puzzle`：
  - `id`：统一命名 `<game>-<tier>-<01..09>`（例：`sokoban-easy-01`，用于展示）
  - `puzzle_hash`：规范化 `(game_id, payload, rules_version)` 的 SHA-256（用于回放精准匹配，防止不同批次 `custom` 复用同一 `id` 导致张冠李戴）
  - `tier`：`easy` | `medium` | `hard`
  - `seed`：生成该题所用随机种子（可复现）
  - `legacy_id`：可选，用于追溯从现有题库迁入的题目（如 `v2-s1-01`、`resilience`）
  - `difficulty_metrics`：游戏专属难度量化值（如最优推箱次数、打乱步数、求解器最高推理级别）
  - `payload`：公开初始局面数据（供引擎初始化）
  - `witness`：参考解/真值/隐藏状态（用于 `verify-suite` 验题与隐藏信息游戏判分/回放揭晓，**绝不透传给 LLM**）

### 8.3 生成器性能与并发

- 所有生成器以独立 `random.Random(seed)` 驱动，**搜索循环内部直接检查单调时钟 `deadline` 与 `max_attempts`**（不单纯依赖进程池 `future.result(timeout)`，避免超时后后台 worker 仍在空转）。
- 生成过程先写入临时目录，全部校验通过后再原子替换目标目录与 `manifest.json`；任何失败或中断均完整保留上一份 `custom` 题库。
- `pgb generate` 默认通过 `ProcessPoolExecutor` 按游戏/难度并行生成；全套 16 款（432 题）以 **1~2 分钟内** 为优化目标，并在 Phase 4 以固定种子和明确硬件实测记录真实耗时。
- 配套 `pgb verify-suite --suite official|custom`：独立校验题数（`official` 必须严格 9+9+9）、`manifest.json` SHA-256 完整性、格式合法性、参考解 `witness` 在**真实 runner 预算内**可执行通关、以及逻辑题的**唯一解性**。

### 8.4 现有 3 款题库迁移至 27 题策略

**统一铁律**：迁入 `official` 的每一道题（含旧题）**都必须**在原题面与实际 runner 预算下通过 `witness` 重放验证，且满足 `easy < medium < hard` 单调分层——**不设未验证豁免**。

- **`sokoban`**：现有 12 题全为 `10×10`、4 箱、`pushes` 20–41 且跨档重叠、无参考解。用求解器对旧 12 题求参考解，仅保留能验证通过且落入对应不重叠 `pushes` 区间（重分档，标 `legacy_id`）的题目，其余由逆向拉箱 + BFS 最小推数生成器补齐 9+9+9 = 27 题（超界或无参考解旧题直接替换）。
- **`cube`**：**`[默认建议]`** 旧 `cube/puzzles.json` 仅存 `state` 串无还原序列（`2/easy` 含 2 步题，`3/hard` `distance` 为 `null`）。为避免在 Phase 1 额外编写通用 3×3 Kociemba 求解器，**`official` 全部 27 题直接由打乱序列生成器产出**（逆序列即精确 `witness`）：`easy` = 9 道 2×2（深 3~6）、`medium` = 9 道 3×3 浅（深 4~7）、`hard` = 9 道 3×3 中深（深 8~14）。在 `official` 下传 `--game-opt size:2|3` **仅过滤子集**（9 题或 18 题，不动态换题）；需专属尺寸 27 题时走 `--suite custom`。
- **`bridge_lab`**：现有 6 个手写关（`resilience`、`long-span`、`twin-leaf`、`cargo-lift`、`convoy`、`three-docks`）仅在**补齐能通过未修改原题面 `analyze_bridge()` 验算的参考解 `witness`** 后才迁入 `official`（注意原 `test_engine.py:84` 修改了 `resilience` 条件，不可直接充当 `witness`）；若 Phase 1 内个别极限旧关尚未构造出过关设计，暂留为测试 fixture，先由参数化生成器（构造参考基准桁架并用 `analyze_bridge()` 实测验算通过）填满 9+9+9 = 27 题。

---

## 9. 16 款游戏规格总览（纯 Python 引擎 + 专属 3D）

> 公共约定：所有网格游戏统一左上角 `(0, 0)`，坐标 `(row, col)`（0-indexed），并在 `system_prompt()` 中显式写明行列范围与示例。所有支持多步独立填入的游戏均支持单次 `tool-use` 批量提交动作（如一次填多格/连走多步），以降低无效 API 往返并准确衡量效率。

### 9.1 总表（4 个阶段，共 16 款）

| 阶段 | ID | 名称 | 核心考察维度 | 隐藏信息 | 唯一解要求 | 专属 3D 视觉主题 |
|---|---|---|---|---|---|---|
| **P1 现有** | `sokoban` | Sokoban（推箱子） | 空间规划、死局规避 | 否 | 否（验证可解与最短推数） | 仓库石砖地板、木箱、发光目标垫、角色滑行推箱动画 |
| **P1 现有** | `cube` | Rubik's Cube（魔方） | 三维群论、空间变换 | 否 | 否（群还原） | 倒角立体 2×2 / 3×3 魔方，逐层四元数旋转动画 |
| **P1 现有** | `bridge_lab` | Bridge Lab（物理造桥） | 连续结构力学、约束优化 | 否 | 否（验证参考解通过） | 峡谷水面、3D 桁架杆件（按应力比绿→黄→红着色）、活动桥叶铰接与车辆驶过动画 |
| **P2 经典** | `sudoku` | Sudoku（数独） | 约束传播、精确覆盖 | 否 | **是** | 浮雕大理石 9×9 棋盘、3×3 金属宫框、固定/填入数字高度与材质区分 |
| **P2 经典** | `minesweeper` | Minesweeper（扫雷） | 概率/集合逻辑、安全推理 | **是** | **是（无猜测开局）** | 立体草坪/石板方块、翻开下沉波纹、红旗插旗、地雷揭晓与爆炸光效 |
| **P2 经典** | `freecell` | FreeCell（空当接龙） | 确定性长视野规划、资源调度 | 否 | 否（验证可解发牌） | 绿绒牌桌、4 空当 + 4 回收槽 + 8 牌列立体扑克牌、弧线飞牌动画 |
| **P2 经典** | `klotski` | Klotski（华容道） | 滑块组合搜索、瓶颈调度 | 否 | 否（验证 BFS 最短步） | 红木边框、雕纹木块（曹操 2×2 主块高亮）、底部出口槽、平滑滑块动画 |
| **P2 经典** | `tangram` | Tangram（七巧板） | 二维离散几何、旋转拼接 | 否 | 否（验证拼合全覆盖） | 彩色亚克力/木质 7 块多边形、半透明目标剪影凹槽、平移/45°旋转/翻转落位动画 |
| **P3 SGT-P0** | `blackbox` | Black Box（黑盒激光） | 主动实验、逆向因果推理 | **是** | 观测等价判定 | 深色半透明玻璃黑盒、四周发射口、发光激光束（反射/折射/吸收路径）、终局原子显形 |
| **P3 SGT-P0** | `bridges` | Bridges（数桥 / Hashi） | 图论、全局连通性 | 否 | **是** | 海面立体圆柱孤岛（顶面数字）、单/双木桥或钢梁搭建动画、连通岛群高光 |
| **P3 SGT-P0** | `loopy` | Loopy（数回 / Slitherlink） | 拓扑推理、单闭合回路 | 否 | **是** | 编号立柱网格、发光霓虹边线（ON/OFF/标叉）、成环瞬间脉冲点亮 |
| **P3 SGT-P0** | `dominosa` | Dominosa（多米诺配对） | 离散几何、精确覆盖 | 否 | **是** | 数字基座网格、象牙白立体多米诺骨牌扣合动画、冲突/重复牌对警示光 |
| **P3 SGT-P0** | `guess` | Guess（Mastermind 猜色） | 信息增益策略、假设排除 | **是** | 唯一目标码 | 经典立体密码架、亮面彩色棋子逐行插入、黑白反馈钉弹出动画 |
| **P4 SGT-P1** | `pattern` | Pattern（数织 / Nonogram） | 行列约束交叉、图案重建 | 否 | **是** | 3D 体素画板、行列线索碑、填充格子升起成彩色/黑白浮雕模型 |
| **P4 SGT-P1** | `flip` | Flip（翻转点灯 / Lights Out） | GF(2) 代数推理、规则泛化 | 否 | 否（矩阵可解） | 悬浮双面斜角磁砖、点击触发自身及邻格 180° 同步翻转与波纹发光 |
| **P4 SGT-P1** | `pegs` | Pegs（独立钻石跳棋） | 不可逆规划、奇偶不变量 | 否 | 否（验证可解） | 实木凹槽棋盘、光泽弹珠抛物线跳过并收走被吃弹珠到侧边托盘 |

### 9.2 关键游戏技术细节与三档参数

- **`sokoban`**：`move(moves: "UUDL...")`、`restart()`。生成器采用随机挖空房间 + 放目标 + 逆向拉箱（保证玩家可达）+ BFS 最小推数过滤：`easy`（7×7~8×8，2~3 箱，推数 8~20）、`medium`（8×8~10×10，3~4 箱，推数 20~35）、`hard`（9×9~11×11，4~5 箱，推数 35~60）。
- **`cube`**：`apply_moves(moves: "R U R' U'")`。生成器随机生成无冗余反向/同面连续的打乱序列，必要时用 BFS（2×2 与浅层 3×3）确认最短距离不塌缩。
- **`bridge_lab`**：`submit(design: ...)`（最多 2 次机会）。保留既有 1822 行准静态线弹性引擎与双叶/液压/多工况验算能力；三档按跨度与机制复杂度递进（`easy` 单跨/缺杆，`medium` 活动单叶/双叶或升降货台，`hard` 车队/三泊位复合工况）。
- **`sudoku`**：`set_cells(moves: [{r, c, v}, ...])`、`clear_cells(...)`。公共 `games/_solvers/exact_cover.py`（DLX / 位运算 MRV）生成终盘并挖洞校验**严格唯一解**，按人类逻辑求解器所需技巧分级：`easy`（仅 Naked/Hidden Singles）、`medium`（含 Pointing/Pairs/Triples）、`hard`（含 X-Wing/XY-Wing 或受控回溯深度）。
- **`minesweeper`**：`reveal(cells: [[r,c], ...])`、`flag(cells: [[r,c], ...])`、`unflag(...)`。首格已预先安全翻开（保证 0 邻雷连通区展开），生成器用集合差分逻辑求解器验证**全程无需纯猜**：`easy`（8×8，10 雷）、`medium`（12×12，24 雷）、`hard`（16×16，45 雷）。触雷即终局（`deadlock`/`failed_final_attempt`，统一记录 `hit_mine` 详情）。
- **`freecell`**：`move(src, dst, count?)`（支持单次批量 `moves: [...]`，列/空当/回收槽用清晰短码 `C0..C7`、`F0..F3`、`H0..H3`；自动安全回收可显式关闭或明确写进规则——**`[默认建议]`** 关闭隐式自动回收、允许调用 `auto_move_foundations` 工具或手动移入，避免状态跳变困惑模型）。三档通过**牌堆规模或逆向/启发式求解深度**分级：`easy`（6 牌/花色 = 24 张迷你局，4 空当）、`medium`（9 牌/花色 = 36 张，4 空当）、`hard`（标准 52 张，4 空当），全部经启发式求解器验出参考解。
- **`klotski`**：`move(moves: [{piece, dir, steps?}, ...])`。生成器从 4×5 棋盘经典变体与随机合法块组合出发，用状态去重 BFS 计算精确最短步数：`easy`（12~25 步）、`medium`（30~55 步）、`hard`（65~120 步，含经典横刀立马类结构）。
- **`tangram`**：**`[默认建议]` 精确代数坐标消除浮点误差**——所有顶点坐标落在 `Q(√2)` 的半整数格上（`a/2 + (b/2)*√2`，工具输入用紧凑规范字符串如 `"2+s2"`、`"1.5"`，详见 `games/_solvers/exact_sqrt2.py`），角度 `angle` 为 `45` 的整数倍（`0..315`），仅平行四边形允许 `flipped: bool`。工具：`place(pieces: [{id, x, y, angle, flipped?}])`、`remove(ids)`、`submit()`。**草稿与提交语义**：**`[默认建议]`** `place()`/`remove()` 允许临时重叠或越界作为摆盘草稿；`submit()` 执行精确无重叠全覆盖校验，最多允许 **3 次提交**（答错返回重叠/未覆盖诊断，第 3 次仍错记 `failed_final_attempt`）。三档固定：`easy` 为 **4~5 块子集**、`medium` 为完整 7 块多角凹凸轮廓、`hard` 为完整 7 块紧凑/近凸轮廓。
- **`blackbox`**：`fire(port)`（支持批量 `ports: [...]`，返回 `HIT` / `REFLECT` / `EXIT:<port>`）、`toggle_guess(r, c)`、`submit(atoms: [[r,c], ...])`。**`submit()` 为单次终局**（对齐 Simon Tatham 原版：答错立即记 `failed_final_attempt` 结束本关，避免退化成 Mastermind 猜位）。判胜规则：所提交原子集合在全部边界端口上的激光行为与真实隐藏原子完全一致即判定 `solved`。三档：`easy`（5×5，3 原子）、`medium`（7×7，4~5 原子）、`hard`（8×8，5~6 原子，限制最大射线预算）。
- **`bridges`**：`set_bridge(r1, c1, r2, c2, count: 0|1|2)`（支持批量）。生成器先构随机无交叉连通生成树+双桥，再用逻辑传播+回溯求解器验**唯一解与全局单连通**：`easy`（7×7，8~12 岛）、`medium`（9×9，14~20 岛）、`hard`（11×11，22~30 岛）。
- **`loopy`**：采用**矩形方格网**保证纯文本清晰度；边标识 `h(r,c)`（水平边）与 `v(r,c)`（垂直边），工具 `set_edges(edges: [{type: "h"|"v", r, c, state: "on"|"off"|"clear"}])`。生成器先生成随机简单闭合回路（如随机扩展单连通格块取边界），再按数字提示删减并用约束传播+回溯验证**唯一单环解**：`easy`（5×5 格）、`medium`（7×7 格）、`hard`（8×8~9×9 格）。
- **`dominosa`**：`place_domino(r1, c1, r2, c2)`、`remove_domino(...)`（支持批量）。生成器随机用完备多米诺集合 `0..N` 铺满 `(N+1)×(N+2)` 棋盘，再用 MRV + 唯一配对传播验证**严格唯一解**：`easy`（`N=3`，4×5 格，10 牌）、`medium`（`N=4`，5×6 格，15 牌）、`hard`（`N=6`，7×8 格，28 牌）。
- **`guess`**：`guess(code: [c1, c2, ...])`，返回 `(exact_black, color_only_white)`。三档：`easy`（4 位 6 色，允许/禁止重复明确写明，最多 10 次）、`medium`（5 位 7 色，允许重复，最多 10 次）、`hard`（6 位 8 色，允许重复，最多 10 次）。
- **`pattern`**：`set_cells(cells: [{r, c, state: "fill"|"empty"|"clear"}])`。生成器构造连通性/图案感良好的目标二值图（含对称/几何/程序化像素图案，3D 浮雕效果更佳），用逐行/逐列 DP 线求解器 + 回溯验证**严格唯一解**：`easy`（5×5~7×7，纯线求解）、`medium`（10×10，纯线求解）、`hard`（12×12~15×15，深层线求解/轻度分支）。
- **`flip`**：`press(cells: [[r, c], ...])`。三档同时考察标准十字邻域与**随机/非标准翻转模板（规则泛化）**：`easy`（4×4 标准十字）、`medium`（5×5 标准十字或 4×4 自定义邻域矩阵）、`hard`（5×5~6×6 每格/全局非标准翻转规则，随题面明示）。因 GF(2) 高斯消元在奇异矩阵下无法直接给出最少按键数，生成器优先采用**满秩（可逆）翻转矩阵**，或限制零空间维度 `<= 12` 后精确枚举全部陪集求最小按键数。
- **`pegs`**：`jump(moves: [{r, c, dir: "U"|"D"|"L"|"R"}, ...])`。生成器从目标残子（1 颗中心/指定子）出发逆向执行 `K` 步合法逆跳保证 100% 可解：`easy`（5×5 十字/小盘，8~10 步逆跳）、`medium`（7×7 盘，14~18 步逆跳）、`hard`（经典 7×7 英式 32 子 / 欧式残局，22~31 步逆跳）。

---

## 10. 本地数据库、回放存储与静态 Leaderboard 网页

### 10.1 SQLite 历史数据库（`data/benchmark.db`，WAL 模式）

使用 Python 标准库 `sqlite3`，通过单写线程/队列避免 3 路并发写锁冲突。核心 4 张表：

1. **`batches`**：`batch_id (PK)`、`started_at`、`finished_at`、`status`（`running|complete|interrupted`）、`suite_type`、`suite_id`、`games_json`、`models_json`、`ranking_json`、`cli_args_json`。
2. **`runs`**：`run_id (PK)`、`batch_id (FK)`、`game_id`、`model`、`llm_type`、`thinking`、`suite_type`（`official|custom`）、`suite_id`、`suite_version`、`rules_version`、`game_file_hash`、`suite_manifest_hash`、`is_complete (bool)`（覆盖全 27 题且零 `api_error`/`interrupted`）、`started_at`、`finished_at`、`status`、`passed_count`、`total_count`、`weighted_score`、`max_weighted_score`、`total_input_tokens`（含缓存）、`cache_read_tokens`、`cache_creation_tokens`、`total_output_tokens`、`total_duration_ms`、`total_steps`、`truncated_levels`。
3. **`level_attempts`**：`attempt_id (PK)`、`run_id (FK)`、`game_id`、`level_id`、`puzzle_hash`、`tier`、`passed (bool)`、`score`、`terminal`、`steps`、`tool_calls`、`chances_used`、`input_tokens`（含缓存）、`cache_read_tokens`、`cache_creation_tokens`、`output_tokens`、`duration_ms`、`truncated_turns`、`replay_relpath`、`raw_log_relpath`、`extra_metrics_json`、`started_at`、`finished_at`。
4. **`schema_meta`**：`version`、`created_at`，方便后续无痛增量迁移。

**关卡完成持久化边界**：WAL 不能保证 SQLite 行与外部回放文件原子同步。因此所有轨迹均以不可变 `attempt_id` 命名（避免重试/续跑撞名）；每关结束时必须**先将精简回放 JSON 写入临时文件并 `os.replace` 原子落盘，再向 SQLite 提交 `level_attempts` 终态行**；批次收尾与 `Ctrl+C` 退出前必须等待单写队列全部刷盘确认。

- `pgb db import-legacy` 作为可选 Phase 4 辅助工具，不阻塞 Phase 1 交付。

### 10.2 双轨轨迹存储（解决 512K 体积问题）

| 文件类型 | 路径 | 内容 | 是否导出到静态站 |
|---|---|---|---|
| 原始审计日志 | `data/logs/<attempt_id>.jsonl` | 完整请求 `messages`、原生推理块、原始 `tools`、完整响应与截断记录 | **否**（避免数十 MB/局撑爆网页） |
| 精简 3D 回放 | `data/replays/<attempt_id>.json` | 初始 `snapshot`、`puzzle_hash`、隐藏真值 `secret_truth`、逐回合 `turns[]`（`turn_idx`、`t_start_ms`、`t_end_ms`、`action_label`、`tool_calls`、`result_summary`、`assistant_text_excerpt`、`reasoning_excerpt`（默认各截断 2000 字符）、`input_tokens`、`output_tokens`、`truncated_before_turn`、子帧 `frames[]`）与终局汇总 | **是**（按局惰性加载，通常 5~80 KB/局） |

### 10.3 静态 Leaderboard 网页（`data/site/`）

运行 `pgb leaderboard build --out data/site` 产出纯静态目录（无需后端数据库即可托管）：

```text
data/site/
├── index.html
├── assets/                   # Vite 构建的 JS / CSS（含 Three.js）
└── data/
    ├── index.json            # 汇总榜单、游戏元数据、全部批次与 run 索引（轻量秒开）
    └── replays/
        └── <attempt_id>.json # 按需 fetch 的全部历史测试回放
```

> **`[默认建议]` 本地打开说明**：现代浏览器会阻止 `file://` 协议直接 `fetch()` 本地 JSON 文件。提供零依赖 `pgb leaderboard serve`（封装 Python `http.server`）一键本地预览；上线时直接把 `data/site/` 扔给任意静态 HTTP 服务器即可。

**网页核心页面与功能**：

1. **总榜页（Leaderboard）**：
   - 默认按 `(suite_version, rules_version)` 展示 **`official` 完整测试（`is_complete = true`）** 的主排名，模型身份为 `(model, thinking)`，默认每模型每游戏取**最新（latest）**完整 run；支持切换 `custom` 题库、“显示全部历史 run”、“包含部分覆盖/未完成测试”、`thinking` 模式筛选。
   - **效率可视化**：得分 vs. 总 Token、得分 vs. 总耗时的二维散点/Pareto 前沿图，以及 `模型 × 16 游戏` 通过率热力矩阵。
2. **游戏/Run 详情页**：
   - 展示单款游戏 27 道题（`easy / medium / hard` 各 9 题）的逐题结果网格、终局原因分布（超时/超步/死局/超调用/溢出）、截断标记；**每一条历史测试结果都可直接点击进入单人或并行 3D 回放**。
3. **三路并行 3D 回放页（Parallel Replay — 仅静态网页支持）**：
   - **按 `puzzle_hash` 精准匹配**：选定 `suite` → `game` → 题目后，**仅列出具有相同 `puzzle_hash` 的历史测试结果**供勾选 **1~3 个 run**（`level_id` + `suite_id` 仅作人类可读展示，彻底防止不同随机 `custom` 题面被误并排回放）。支持不同 LLM 或同一 LLM 不同历史版本/`thinking` 对比。
   - **单 WebGL 上下文三分屏与输入隔离**：复用 `engine3d/` 的单 `WebGLRenderer` + `setViewport` / `setScissor` 渲染 3 个独立 `THREE.Scene`。因 `setScissor` 只裁切绘制不隔离鼠标事件，**每个视口的 `OrbitControls` 必须绑定到各自的覆盖层 DOM `<div>`**，并由该 DOM 元素的 `getBoundingClientRect()` 统一计算 `viewport`/`scissor` 与相机宽高比；额外提供“同步视角旋转”开关。
   - **双同步播放轴（统一时间语义）**：
     - **按步数/回合同步（Step Sync）**：严格对齐 **API 回合索引**（`turn 0, 1, 2...`），单回合内的多步批量子动作在该回合区间内平滑播放。
     - **按真实耗时同步（Time Sync）**：各局 `elapsed_ms` 均以自身 `level_started` 归零对齐，提供 `1x / 2x / 5x / 10x / 30x` 倍速。开启**“压缩长思考等待”**时，对三路应用**同一条共享分段压缩时间映射**（仅压缩所有活跃模型**同时**处于等待 LLM 响应的空白区间），绝不改变画面上的相对冲线顺序。
   - **每路 HUD**：模型标签、`#1/#2/#3` 本关冲线名次（**始终读取原始未压缩 `duration_ms` 与胜负状态**）、步数/调用次数、实时累计耗时与 Token、当前动作与引擎反馈、可展开的回复/思考摘要抽屉、隐藏信息游戏“显示真值”开关。

---

## 11. CLI 接口设计

安装后统一通过 `pgb`（`python -m puregamebench` 等价）调用：

```bash
# 列出 16 款游戏及其阶段、状态、默认预算
pgb list-games

# 运行评测（支持 1~3 模型同时开跑；默认 official 题库）
pgb run --games sokoban,cube \
        --models claude-opus-5-5 gpt-6.2-sol deepseek-reasoner \
        --suite official \
        --tier all \
        --display tui,web --port 8765

# 后台静默跑全量 official（可指定 --data-dir 与可选 --export-json）
pgb run --games all --models all --suite official --display none --quiet

# 断点续跑中断或含 api_error 的批次
pgb run --resume <batch_id> --display tui

# 独立关卡生成器：每次随机生成一份新的 custom 题库
pgb generate                          # 默认全部 16 款，每档 9 题（共 432 题）
pgb generate --games loopy,bridges --per-tier 9 --seed 42

# 校验题库完整性、可解性与唯一解
pgb verify-suite --suite official
pgb verify-suite --suite custom

# 榜单查询、静态网页生成与本地预览
pgb leaderboard show --suite official
pgb leaderboard build --out data/site
pgb leaderboard serve --dir data/site --port 8080

# （可选）导入旧版 results/ JSON 历史
pgb db import-legacy --dir results/
```

**`[默认建议]` 向后兼容**：根目录保留薄壳 `run.py`，将旧参数（`--module`、`--module_mode`、`--no-tui`、`--thinking`、`--output`）映射到 `pgb run` 并打印温和的迁移提示。

---

## 12. 分阶段交付路线图与验收标准

| 阶段 | 包含内容 | 新增 `official` 题数（累计） | 阶段验收标准 |
|---|---|---|---|
| **Phase 0：仓库整理** | 清理 `logs/`、`results/` 历史追踪（保留 6 个未提交代码改动）；建 `pyproject.toml`、`src/puregamebench/` 与 `tests/` 骨架 | 0（0） | `pip install -e .` 成功；现有单测全过；`git status` 干净无运行产物追踪 |
| **Phase 1：核心底座 + 双模 3D + 现有 3 款** | `protocol` / `EventBus` / `context(512K 截断)` / `runner` / 3 模型并发 `orchestrator` + 1/2/3 排名 + `--resume`；`none`/`tui`/`web`/`tui,web`；SQLite + 原子精简回放 + 静态站导出（含 3 路并行回放）；Vite+TS+Three.js 单 WebGL 三分屏底座；迁移 `sokoban`、`cube`、`bridge_lab` 并补齐 3 档生成器与专属 3D 场景（冻结 `official v0.1`） | 81（**81**） | 3 个 mock/真实 LLM 同时跑通 4 种 `--display` 模式并输出 1/2/3 排名；512K 截断与两轮流式工具续传在 3 种 API 协议下均通过；静态站支持按 `puzzle_hash` 3 路并行双轴同步回放与独立拖动；81 道 `official v0.1` 题通过 `verify-suite`；在仓库外用已安装 wheel 验证 `verify-suite` 与网页导出 |
| **Phase 2：经典 5 款** | `sudoku`、`minesweeper`、`freecell`、`klotski`、`tangram`（引擎 + 公共求解器 `_solvers/` + 3 档生成器 + ASCII/Rich + 专属 3D 场景 + 单测；冻结 `official v0.2`） | 135（**216**） | 5 款游戏 100% 通过契约测试；`sudoku` 唯一解、`minesweeper` 无猜测、`tangram` 精确代数零浮点误差；216 题通过 `verify-suite` |
| **Phase 3：SGT P0（5 款）** | `blackbox`、`bridges`、`loopy`、`dominosa`、`guess`（冻结 `official v0.3`） | 135（**351**） | `bridges`/`loopy`/`dominosa` 严格唯一解；`blackbox` 单次提交/观测等价判定与激光 3D 动画正确；351 题通过 `verify-suite` |
| **Phase 4：SGT P1（3 款）+ 开源收口** | `pattern`、`flip`、`pegs`；校准 `LevelLimits` 并冻结 `official v1.0` SHA-256 `manifest.json`；完善中/英 README、游戏协议文档与贡献指南 | 81（**432**） | 全套 432 题通过 `verify-suite`；在明确硬件与固定种子下实测 `pgb generate` 全量耗时并记录基准；静态站导出与 16 款 3D 场景冒烟全过 |

---

## 13. 验证与质量保障策略

1. **统一游戏插件契约测试（参数化覆盖全部 16 款）**：
   - `reset` 幂等与确定性；合法动作推进状态、非法动作不破坏状态且给出清晰反馈。
   - 参考解 `witness` 重放 100% 触发 `terminal == "solved"`；失败/死局路径正确触发终局。
   - 隐藏信息游戏（`minesweeper`、`blackbox`、`guess`）的 `initial_message()`、`feedback`、`render_ascii()` 与 `snapshot(reveal_secret=False)` **绝不泄露**隐藏真值。
   - `snapshot()` 通过标准 JSON schema 校验，可被 `json.dumps` 无损序列化。
2. **生成器与题库校验**：
   - 每款游戏 3 档生成器在多组随机种子下产出合法、可解（及要求唯一解时严格唯一解）的题目，且 `difficulty_metrics` 满足 `easy < medium < hard` 单调分层。
   - `official` 题库校验 SHA-256 防篡改，数量严格为 `16 × 27 = 432`。
3. **核心系统测试**：
   - **512K 截断与三协议续传**：验证两轮以上流式工具调用中原生 `thinking`/`reasoning` 块原样回传、Anthropic `BadRequestError` 上下文超限不剥离 `thinking`、缓存 token 计入、`assistant` + `user(tool_result)` 成对裁剪、仅保留单条截断摘要、固定头部+最近 1 回合仍超限时以 `context_overflow` 退出。
   - **三路并发、预算与中断**：使用 mock LLM 验证 `StepBudget` 防止单批越界、末步通关优先级、单调时钟流式超时取消、`Ctrl+C` 停止补位并按共同完成关卡交集排名、原子回放先于 SQLite 提交、慢展示队列不阻塞评测。
   - **打包与静态站 / 3D 冒烟**：前端 TypeScript 类型检查 + `vite build` 成功；从仓库外目录运行已安装 wheel 的 `pgb verify-suite --suite official` 与 `pgb leaderboard build`；验证 `index.json` 与惰性 `replays/<attempt_id>.json` 不含原始 `messages`；浏览器检查三分屏独立拖动、同步视角开关、窗口缩放与共享压缩时间轴不翻转冲线顺序。

---

## 14. 明确交由实现者决定的事项（Left to the Builder）

以下内部细节在不违背上述契约的前提下由实现阶段自主决定，无需再回溯确认：

- 16 款游戏的初版三档 `LevelLimits` 具体数值（含 `blackbox` `hard` 最大射线预算），在冻结 `official v1.0` 前试跑校准。

- 各纯 Python 求解器内部算法与剪枝细节（如 `sudoku` 用 DLX 还是位掩码 MRV、`loopy` 局部模式库规则集）。
- 本地 WebSocket 服务端库选型（如 `websockets`、`aiohttp` 或 `fastapi` + `uvicorn`，前提为轻量、无 C 编译硬依赖）。
- `web/` 内 UI 组件组织方式（纯 TypeScript 模块或轻量 Preact/React）及 CSS 样式体系。
- 各 3D 场景的具体材质色值、HDR/三点布光参数、相机默认俯仰角与缓动曲线。
- SQLite `schema_meta` 迁移脚本的具体组织方式与索引命名。
- 瞬态 LLM 网络错误（429/5xx）的指数退避重试参数。
- 精简回放中 `frames[]` 采用全量小快照还是关键帧+增量 diff（只要单局体积保持轻量且支持任意进度条 seek）。

---

## 15. Agent 默认建议汇总（供审阅核对）

| 编号 | 议题 | 默认建议 | 理由 |
|---|---|---|---|
| D1 | LLM 提示词语言 | 统一为**英文** | 解决现有中英混用，方便全球开源用户公平对比 |
| D2 | 动作交互协议 | 统一使用 `tool-use` 结构化 JSON | 延续现有三款机制，避免纯文本正则解析误判 |
| D3 | 512K 上限口径 | `512_000` 十进制 tokens，预留 5% 触发余量 | 对齐主流 LLM 上下文窗口标称值并留出估算缓冲 |
| D4 | 1/2/3 排名公式 | 难度加权分（`easy=1, medium=2, hard=3`），同分依次比 Token → 耗时 → 步数（越少越优） | 兼顾纯智力（高难题权重大）与效率 |
| D5 | 超过 3 个模型运行 | `tui`/`web` 固定最多 3 路并发展示、其余排队；`none` 允许 `--concurrency` 调高 | 贴合三分屏展示上限，同时不限制静默批跑 |
| D6 | `cube` 27 题难度映射 | `easy`=2×2（深 3~6），`medium`=3×3 浅（深 4~7），`hard`=3×3 中深（深 8~14） | 单一游戏内形成清晰三档阶梯，同时保留 2×2 与 3×3 覆盖 |
| D7 | `freecell` 自动回收 | 关闭隐式自动回收，提供显式动作 | 防止状态静默跳变干扰模型规划 |
| D8 | `tangram` 坐标体系 | 精确代数半整数 `Q(√2)` + `45°` 倍数角度 | 彻底消除纯文本坐标与多边形判定的浮点误差 |
| D9 | 静态站本地预览 | 提供 `pgb leaderboard serve` 轻量 HTTP 服务 | 规避浏览器对 `file://` `fetch()` 的 CORS 限制 |
| D10 | 旧 `run.py` 兼容 | 保留薄兼容壳转发到 `pgb run` | 过渡期不破坏已有命令行习惯 |
| D11 | 主榜身份与去重 | `(model, thinking)` 独立上榜；默认取最新（`latest`）完整 run，允许跨 batch 拼接 16 款游戏 | 避免 `thinking` 互相覆盖与 `pass@k` 刷榜偏差，适配 432 题长跑 |
| D12 | 默认单关超时 | `easy: 600s` / `medium: 900s` / `hard: 1800s`（v1.0 冻结前校准） | 避免 600s 误杀 `bridge_lab` 等长思考推理模型 |
| D13 | `bridge_lab` 英文边界 | 保留 `engine.py` 原文，仅在 `plugin.py` 映射英文诊断 | 零风险改动既有 1822 行物理引擎与中文回归测试 |
| D14 | `cube` 旧题迁移 | `official` 27 题直接由打乱序列生成（逆序列即 `witness`） | 避免为无距旧状态串额外开发 3×3 通用魔方求解器 |
| D15 | `blackbox` 提交语义 | `submit()` 单次终局，答错即判失败 | 保持主动实验推理本质，不退化为 Mastermind 猜位 |
| D16 | `tangram` 草稿与易档 | `place()` 允许临时重叠；`submit()` 最多 3 次；`easy` 固定 4~5 块子集 | 降低微操误判并拉开与 7 块中高档的清晰梯度 |
