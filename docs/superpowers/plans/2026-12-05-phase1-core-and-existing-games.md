# Phase 0 & Phase 1：核心框架、双模 3D 榜单与现有 3 款游戏迁移 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 重构仓库为干净的纯 Python `src/puregamebench/` 包，建成支持三协议推理续传、512K 完整回合截断、3-LLM 并发实时测试（`none`/`tui`/`web`/`tui,web` + 1/2/3 排名 + `--resume`）、SQLite + 静态 Leaderboard（含按 `puzzle_hash` 匹配的 3 路并行 Three.js 3D 回放）的完整底座，并迁移 `sokoban`、`cube`、`bridge_lab` 冻结 `official v0.1`（81 题）。

**Architecture:** `core/` 定义 `GamePlugin`/`GameInstance`/`StepBudget` 与 `EventBus`，完全解耦具体游戏、展示与持久化；并发采用每模型独立线程（`ThreadPoolExecutor`，同步 `LLMClient`）+ 单调时钟 `deadline` + `stop_event` 流中止；持久化由单写队列先原子落盘 `attempt_id` 回放 JSON 再提交 SQLite（WAL），展示端消费独立有界队列防背压；前端 Vite+TS+Three.js 使用单 `WebGLRenderer` + 每视口独立覆盖层 DOM `OrbitControls` 同时支撑实时观战与静态并行回放。

**Tech Stack:** Python >= 3.11（`anthropic`、`openai`、`pyyaml`、`rich`、`numpy`、`sqlite3`；可选 `[web]` `websockets`；`[dev]` `pytest`、`build`）、Node.js >= 20（Vite、TypeScript、Three.js）。

**Spec:** [docs/superpowers/specs/2026-12-04-puregamebenchmark-upgrade-design.md](../specs/2026-12-04-puregamebenchmark-upgrade-design.md)

## Global Constraints

- **Python 版本与零 C 依赖**：`>= 3.11`（本机 `3.14.4`）；严禁引入需 `gcc`/`cmake`/`rust` 编译的必需依赖。
- **工作区保护**：仓库当前含 6 个未提交修改（`README.md`、`bridge_lab/engine.py`、`bridge_lab/test_engine.py`、`cube/game.py`、`cube/test.py`、`tests/test_games.py`）与 232 条已暂存删除（`logs/`、`results/`）；迁移必须基于最新工作区内容，**严禁**执行 `git reset --hard`、`git checkout --` 或无差别 `git commit -a`。每次提交用 `git commit --only <files>` 精确提交本任务文件（除非显式清理 `logs/`/`results/` 索引）。
- **单向依赖**：`games/<id>/engine.py` 仅依赖 stdlib、`numpy`、`games/_solvers/`；`core/` 不硬编码导入具体游戏或展示后端；`display/` 与 `storage/` 仅订阅 `EventBus` 与读写标准模型。
- **英文提示词 & `bridge_lab` 边界**：统一英文 prompt 与 `tool-use`；保留 `bridge_lab/engine.py` 原文与 `test_engine.py` 中文断言不变，仅在 `games/bridge_lab/plugin.py` 做英文诊断映射。
- **无未验证豁免**：每道 `official` 题（每款严格 9 `easy` + 9 `medium` + 9 `hard` = 27 题）必须带可执行 `witness`，在未修改原题面与真实 runner 预算下通过 `verify-suite`，且满足 `easy < medium < hard` 单调分层。
- **512K 截断硬规则**：全局上限 `512_000` 十进制 tokens（模型配置更小 `max_context_tokens` 时取 `min(512_000, max_context_tokens - output_reserve)`），预留 5% 缓冲；按完整 `(assistant + user tool_result)` 回合原子裁剪；仅保留单条 `[History Truncated: ...]` 提示。
- **静态站不含原始日志**：`data/logs/<attempt_id>.jsonl` 绝不导出到 `data/site/`；wheel 打包须通过 `importlib.resources` 访问 `suites/official/` 与 `web/dist/`。

## Review Focus

1. **Anthropic `BadRequestError` 误降级与缓存漏计**：`thinking=max` 时收到上下文超限 400 不得剥离 `thinking`/`betas`，且 `input_tokens` 须累加 `cache_creation_input_tokens + cache_read_input_tokens`（固定在 **Task 3** 测试）。
2. **末步通关与单批越界**：`apply_tool_call` 提交 10 步而 `remaining_steps=3` 且第 3 步恰好通关时，不得执行第 4 步且终局必须为 `solved` 而非 `out_of_steps`（固定在 **Task 6** 与 **Task 9/10** 测试）。
3. **慢流吐字超墙钟 & 慢浏览器背压**：每 50ms 吐 1 字符的流超过 `max_duration_sec` 须立即 `close()` 记 `out_of_time`；展示消费者阻塞时 worker 与持久化队列不得卡死（固定在 **Task 5** 与 **Task 6** 测试）。
4. **`custom` 同 ID 串题与中断排名失真**：两次 `pgb generate` 复用 `sokoban-easy-01` 时 `puzzle_hash` 不同，回放页不得并排匹配；`Ctrl+C` 中断时模型 A 跑 5 题、模型 B 跑 2 题，排名必须仅在共同完成的 2 题交集上计算（固定在 **Task 6**、**Task 7**、**Task 12** 测试）。
5. **脱离仓库的 wheel 运行**：从 `/tmp` 运行已安装 wheel 的 `pgb verify-suite --suite official` 与 `pgb leaderboard build` 必须成功定位包内题库与前端静态资产（固定在 **Task 12** 验证）。

---

## File Structure Overview

- `pyproject.toml` — `hatchling` 或 `setuptools` 构建配置（将 `suites/official` 与 `web/dist` force-include 进 `puregamebench/_bundled/`），声明 `pgb = "puregamebench.cli:main"`、`[web]` 与 `[dev]` extras。
- `src/puregamebench/core/` — `paths.py`, `config.py`, `protocol.py`, `registry.py`, `llm_client.py`, `context.py`, `events.py`, `runner.py`, `orchestrator.py`。
- `src/puregamebench/storage/` — `db.py`, `trajectory.py`, `replay.py`, `exporter.py`。
- `src/puregamebench/suites/` — `loader.py`, `generator.py`。
- `src/puregamebench/display/` — `headless.py`, `tui.py`, `web_server.py`。
- `src/puregamebench/games/{sokoban,cube,bridge_lab}/` — 每款 `(__init__, engine, generator, render, plugin).py`。
- `src/puregamebench/cli.py` + `run.py`（薄兼容壳）。
- `suites/official/{manifest,sokoban,cube,bridge_lab}.json`（`v0.1`，81 题）+ `suites/custom/.gitkeep`。
- `web/` — Vite + TS + Three.js（`engine3d/`、`scenes/{registry,sokoban,cube,bridge_lab}.ts`、`pages/{Leaderboard,RunDetail,ParallelReplay,LiveArena}.ts`、`api/`、`components/`）。
- `tests/{core,storage,suites,games}/` — 全量单元测试与参数化游戏契约 `tests/games/contract.py`。

---

### Task 1: Phase 0 先整理目录并提交 Git（先于一切新功能开发）

**Files:**
- Create: `pyproject.toml`
- Create: `src/puregamebench/__init__.py`
- Create: `suites/custom/.gitkeep`
- Move (保留未提交改动，**先不改业务逻辑**):
  - `bridge_lab/test_engine.py` → `tests/games/test_bridge_lab_engine.py`（补齐兼容 import；旧 `common/`、`sokoban/`、`cube/`、`bridge_lab/` 留到 Task 9–11 迁移验收通过后再移除，避免无意义的二次搬运）
- Modify: `.gitignore`（追加 `data/`、`suites/custom/*`、`!suites/custom/.gitkeep`、`web/node_modules/`、`web/dist/`）
- Test: `tests/core/test_packaging.py`

**Interfaces:**
- Produces: 干净的 Git 基线（历史 `logs/`/`results/` 追踪已清理、6 个已有未提交修改已保全提交、目录骨架就位）、可安装包 `puregamebench`（`__version__ = "0.1.0"`）与 `pgb` CLI 入口。**本任务完成并提交 Git 后，才允许进入 Task 2 及之后的新功能开发。**

- [ ] **Step 1: 独立提交已暂存的历史运行产物清理与既有 6 个代码改动基线**
  - 先核查 `git status --short -- ':!logs' ':!results'` 与 `git diff --cached --stat | tail -n 5`。
  - 仅提交 `logs/`、`results/` 的删除追踪记录：`git commit --only logs results -m "chore: untrack legacy logs and results"`（确保 `.gitignore` 已忽略二者）。
  - 展示 6 个已有未提交文件的 `git diff --stat` 并提交为干净基线：`git add README.md bridge_lab/engine.py bridge_lab/test_engine.py cube/game.py cube/test.py tests/test_games.py && git commit --only README.md bridge_lab/engine.py bridge_lab/test_engine.py cube/game.py cube/test.py tests/test_games.py -m "chore: snapshot existing engine and test edits before restructuring"`。
- [ ] **Step 2: Write failing packaging test `tests/core/test_packaging.py`**
  ```python
  def test_package_importable_and_versioned():
      import puregamebench
      assert isinstance(puregamebench.__version__, str) and puregamebench.__version__
  ```
- [ ] **Step 3: Run test to verify it fails**
  Run: `python3 -m unittest tests/core/test_packaging.py`
  Expected: FAIL (`ModuleNotFoundError: No module named 'puregamebench'`).
- [ ] **Step 4: Create `pyproject.toml`, `src/puregamebench/` 目录骨架、`suites/custom/.gitkeep`、更新 `.gitignore`，并收拢 `bridge_lab/test_engine.py` 到 `tests/games/`**
  配置 `requires-python = ">=3.11"`；核心依赖 `anthropic`, `openai`, `pyyaml`, `rich`, `numpy`；`[project.optional-dependencies]` 定义 `web = ["websockets>=12"]`、`dev = ["pytest>=8", "build>=1"]`；配置 wheel 资源映射将 `suites/official` → `puregamebench/_bundled/official`、`web/dist` → `puregamebench/_bundled/web_dist`；`git mv bridge_lab/test_engine.py tests/games/test_bridge_lab_engine.py`（保持中文子串断言不变）；安装 `pip install -e ".[web,dev]"`。
- [ ] **Step 5: Run tests to verify pass & legacy tests still green**
  Run: `pytest tests/core/test_packaging.py tests/test_common.py tests/test_games.py tests/games/test_bridge_lab_engine.py -v`
  Expected: PASS（全部通过），且 `git status` 仅显示本次目录整理改动。
- [ ] **Step 6: Commit directory restructuring（与后续新功能严格分提交）**
  Run: `git add pyproject.toml src/puregamebench/__init__.py suites/custom/.gitkeep .gitignore tests/core/test_packaging.py tests/games/test_bridge_lab_engine.py && git commit -m "chore: restructure repository layout with pyproject.toml and consolidated tests"`
  Expected: `git status` 完全干净，再开始 Task 2 新功能开发。

---

### Task 2: 核心协议、路径解析、配置与插件注册表

**Files:**
- Create: `src/puregamebench/core/__init__.py`
- Create: `src/puregamebench/core/protocol.py`
- Create: `src/puregamebench/core/paths.py`
- Create: `src/puregamebench/core/config.py`（迁自 `common/config.py`，新增 `max_context_tokens: int | None = None`）
- Create: `src/puregamebench/core/registry.py`
- Test: `tests/core/test_protocol_and_registry.py`

**Interfaces:**
- Produces:
  - `Tier = Literal["easy", "medium", "hard"]`；`TIER_WEIGHTS = {"easy": 1, "medium": 2, "hard": 3}`
  - `TerminalReason(StrEnum)`: `solved`, `out_of_calls`, `out_of_steps`, `out_of_time`, `out_of_chances`, `deadlock`, `failed_final_attempt`, `context_overflow`, `empty_response_limit`, `api_error`, `interrupted`
  - `@dataclass LevelLimits(max_duration_sec: int, max_tool_calls: int, max_steps: int, max_batch_size: int = 20, max_chances: int = 1, max_empty_retries: int = 3)`；`DEFAULT_TIER_TIMEOUTS = {"easy": 600, "medium": 900, "hard": 1800}`
  - `@dataclass StepBudget(remaining_steps: int, remaining_calls: int, max_batch_size: int)`
  - `@dataclass StepOutcome(feedback: str, steps_delta: int = 0, valid: bool = True, chance_reset: bool = False, terminal: TerminalReason | None = None, frames: list[dict] = field(default_factory=list), action_label: str = "", extra_metrics: dict = field(default_factory=dict))`
  - `@dataclass PuzzleSpec(id: str, game_id: str, tier: Tier, seed: int, payload: dict, witness: dict, puzzle_hash: str, difficulty_metrics: dict, legacy_id: str | None = None)`
  - `@dataclass VerifyResult(ok: bool, errors: list[str], unique: bool | None = None)`
  - `@dataclass GameMeta(id: str, name: str, phase: int, category: str, version: str, rules_version: str, has_hidden_state: bool, default_limits: dict[Tier, LevelLimits])`
  - `Protocol GameInstance`（`system_prompt`, `initial_message`, `fixed_initial_context`, `tools`, `apply_tool_call(name, arguments, budget)`, `render_ascii`, `render_rich`, `snapshot(reveal_secret=False)`, `public_secret_truth`）
  - `Protocol GamePlugin`（`meta`, `create_instance(puzzle)`, `generate_puzzle(tier, rng, index, deadline_mono)`, `verify_puzzle(puzzle)`）
  - `compute_puzzle_hash(game_id: str, payload: dict, rules_version: str) -> str`（canonical `json.dumps(sort_keys=True, separators=(",", ":"))` 的 SHA-256）
  - `resolve_paths(config: str | None, data_dir: str | None, custom_dir: str | None) -> RuntimePaths`（按 `--data-dir` → `PGB_DATA_DIR` → `./data`；official 与 web_dist 优先仓库路径，缺失时回退 `importlib.resources.files("puregamebench._bundled")`）
  - `GameRegistry`: `register(plugin)`, `get(game_id)`, `list_all()`, `discover_builtins()`

- [ ] **Step 1: Write failing tests in `tests/core/test_protocol_and_registry.py`**
  覆盖：`compute_puzzle_hash` 键顺序无关且 `rules_version` 变更必改哈希；`TerminalReason` 含全部 11 枚举值；`ModelConfig` 解析 `max_context_tokens` 与环境变量密钥；`resolve_paths` 优先级（CLI > `PGB_DATA_DIR` > `./data`）及脱离仓库目录时 `custom_dir` 落到 `<data_dir>/custom_suite/`；`GameRegistry` 重复注册报 `ValueError`。
- [ ] **Step 2: Run test to verify it fails**
  Run: `pytest tests/core/test_protocol_and_registry.py -v`
  Expected: FAIL (`ImportError`).
- [ ] **Step 3: Implement `protocol.py`, `paths.py`, `config.py`, `registry.py`**
  严格遵守 `core/` 不硬编码具体游戏（`discover_builtins` 动态导入已知模块名或子包）。
- [ ] **Step 4: Run tests**
  Run: `pytest tests/core/test_protocol_and_registry.py -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  Run: `git add src/puregamebench/core tests/core/test_protocol_and_registry.py && git commit --only src/puregamebench/core/__init__.py src/puregamebench/core/protocol.py src/puregamebench/core/paths.py src/puregamebench/core/config.py src/puregamebench/core/registry.py tests/core/test_protocol_and_registry.py -m "feat(core): add GamePlugin protocol, paths, config, and registry"`

---

### Task 3: 多协议 `LLMClient` 升级（原生推理块续传、缓存计数、错误分流、可取消流）

**Files:**
- Create: `src/puregamebench/core/llm_client.py`（基于 `common/llm_client.py` 迁移修复）
- Test: `tests/core/test_llm_client.py`

**Interfaces:**
- Consumes: `ModelConfig` (`core/config.py`)
- Produces:
  - `class ContextLengthError(RuntimeError)`、`class DeadlineExceededError(TimeoutError)`、`class RunCancelledError(RuntimeError)`
  - `@dataclass ChatResponse(tool_calls: list[ToolCall], stop_reason: str, input_tokens: int, output_tokens: int, text: str = "", reasoning_excerpt: str = "", cache_read_tokens: int = 0, cache_creation_tokens: int = 0, raw_assistant_message: dict | None = None)`（其中 `input_tokens` 已包含 `cache_read_tokens + cache_creation_tokens`）
  - `LLMClient.chat(messages, tools, max_tokens=None, on_token=None, on_token_counts=None, deadline_mono: float | None = None, stop_event: threading.Event | None = None) -> ChatResponse`

- [ ] **Step 1: Write failing tests in `tests/core/test_llm_client.py`（使用 stub SDK stream）**
  - **Review Focus #1**：Anthropic `message_start.usage` 含 `input_tokens=100, cache_read_input_tokens=400, cache_creation_input_tokens=50` → `resp.input_tokens == 550`, `resp.cache_read_tokens == 400`, `resp.cache_creation_tokens == 50`。
  - **Review Focus #1**：`_stream_anthropic` 开启 `thinking=max` 时收到上下文超限 `BadRequestError("prompt is too long")` → **抛出 `ContextLengthError`**，绝不去掉 `thinking`/`betas` 重试。
  - **两轮流式工具调用续传**（3 协议各 1 用例）：
    - Anthropic：保留带 `signature` 的 `thinking` content block 并在第 2 轮请求 `messages` 中原样回传。
    - OpenAI Chat（DeepSeek）：保留 `reasoning_content` 并在第 2 轮原样回传。
    - OpenAI Responses：保留 `reasoning` output item 并在第 2 轮 `input` 中原样回传。
  - **单调截止取消**：流式 mock 每块 sleep 20ms，`deadline_mono = monotonic() + 0.05` → 调用 `stream.close()` 并抛 `DeadlineExceededError`；置位 `stop_event` → 调用 `stream.close()` 并抛 `RunCancelledError`。
- [ ] **Step 2: Run test to verify it fails**
  Run: `pytest tests/core/test_llm_client.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement `src/puregamebench/core/llm_client.py`**
  基于现有 `common/llm_client.py`：
  - 将 3 协议流式/非流式响应的原生内容块存入 `raw_assistant_message`，各 `_convert_messages_*` 优先原样回传。
  - `_classify_context_error(exc)` 识别三协议常见语境超限文案/错误码转抛 `ContextLengthError`；Anthropic 仅在错误明确提示 thinking/beta 参数不支持时才降级告警。
  - SDK 请求传入 `timeout = max(1.0, deadline_mono - time.monotonic())`，流循环每收到事件先查 `stop_event.is_set()` 与 `time.monotonic() >= deadline_mono`，超限即在 `finally` 中 `raw.close()`。
- [ ] **Step 4: Run tests**
  Run: `pytest tests/core/test_llm_client.py -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  Run: `git add src/puregamebench/core/llm_client.py tests/core/test_llm_client.py && git commit --only src/puregamebench/core/llm_client.py tests/core/test_llm_client.py -m "feat(llm): preserve reasoning blocks, sum cache tokens, and abort streams on deadline"`

---

### Task 4: 512K 完整多轮历史截断器（`ContextManager`）

**Files:**
- Create: `src/puregamebench/core/context.py`
- Test: `tests/core/test_context.py`

**Interfaces:**
- Consumes: `ChatResponse` (`core/llm_client.py`)
- Produces:
  - `GLOBAL_MAX_CONTEXT_TOKENS = 512_000`；`SAFETY_MARGIN = 0.05`
  - `class ContextOverflowError(RuntimeError)`
  - `@dataclass TurnRecord(turn_idx: int, assistant_msg: dict, tool_result_msg: dict, est_tokens: int)`
  - `class ContextManager`:
    - `__init__(system_prompt: str, initial_user_msg: str, tools: list[dict], fixed_initial: bool = True, model_max_context: int | None = None, output_reserve: int = 0)`
    - `effective_limit() -> int`（`min(512_000, model_max_context - output_reserve)` 若配置）
    - `append_turn(assistant_msg: dict, tool_result_msg: dict, reported_input_tokens: int | None = None) -> None`
    - `build_messages() -> tuple[list[dict], int]`（返回合法消息列表与本次新截断回合数；若 `fixed_head + latest_turn` 仍超限抛 `ContextOverflowError`）
    - `force_shrink_on_api_error() -> int`（API 报 `ContextLengthError` 后按比例裁剪最早完整回合，至少 1 轮；若无可裁抛 `ContextOverflowError`）
    - 属性 `total_truncated_turns: int`

- [ ] **Step 1: Write failing tests in `tests/core/test_context.py`**
  - 有效上限：`model_max_context=None` → `512_000`（触发阈值 `486_400`）；`model_max_context=200_000, output_reserve=32_000` → `168_000`。
  - 首轮计入 `system_prompt + tools + initial_user_msg`；首轮即超限抛 `ContextOverflowError`。
  - 连续追加 10 轮超限后：按完整 `(assistant_msg, tool_result_msg)` 对裁剪（包含原生 `thinking` 块），**无孤立 `tool_result`**；固定头部后**只出现 1 条** `[History Truncated: the earliest {N} turn(s) were omitted because total input exceeded the context token limit.]`；至少保留最近 1 轮。
  - `force_shrink_on_api_error()` 对 128K 模型可连续裁到仅剩 1 轮（不受“最多 3 次”限制），再调一次抛 `ContextOverflowError`。
  - 通过 `llm_client` 三个 `_convert_messages_*` 转换截断后消息，断言 tool call/result ID 100% 配对。
- [ ] **Step 2: Run test to verify it fails**
  Run: `pytest tests/core/test_context.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement `src/puregamebench/core/context.py`**
  保守纯 Python 估算器：`ceil(len(utf8_bytes) / 3.0)` + 每消息固定开销；记录上一轮 API 锚点 `anchor_input_tokens` 并在裁剪后同步减去被移除 `TurnRecord.est_tokens` 与重算估算值（取较保守值防止漏裁）。
- [ ] **Step 4: Run tests**
  Run: `pytest tests/core/test_context.py -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  Run: `git add src/puregamebench/core/context.py tests/core/test_context.py && git commit --only src/puregamebench/core/context.py tests/core/test_context.py -m "feat(core): add 512K turn-atomic ContextManager"`

---

### Task 5: `EventBus` 与持久化层（SQLite WAL + 原子 `attempt_id` 回放 + 原始 JSONL）

**Files:**
- Create: `src/puregamebench/core/events.py`
- Create: `src/puregamebench/storage/__init__.py`
- Create: `src/puregamebench/storage/db.py`
- Create: `src/puregamebench/storage/trajectory.py`
- Create: `src/puregamebench/storage/replay.py`
- Test: `tests/storage/test_events_and_storage.py`

**Interfaces:**
- Produces:
  - `@dataclass Event(type: str, seq: int, ts_ms: int, payload: dict)`
  - `class EventBus`: `subscribe(maxsize: int = 256, coalesce_types: frozenset[str] = frozenset({"token_delta", "token_counts"})) -> Subscription`、`publish(event_type: str, payload: dict) -> None`、`close()`
  - `class BenchmarkDB(db_path: Path)`（WAL 模式 + 单写线程队列）：`upsert_batch(...)`, `upsert_run(...)`, `record_attempt(...)`, `flush(timeout: float = 30.0)`, `get_completed_levels(batch_id: str) -> set[tuple[str, str, str, str]]`（供 `--resume` 跳过非 `api_error`/`interrupted`）, `query_official_leaderboard(suite_version, rules_version)`, `query_all_runs()`, `close()`
  - `class RawTrajectoryWriter(path: Path)`：写 `data/logs/<attempt_id>.jsonl`
  - `write_replay_atomic(replays_dir: Path, attempt_id: str, replay_data: dict) -> Path`：写同目录 `.tmp` + `fsync` + `os.replace` 生成 `data/replays/<attempt_id>.json`

- [ ] **Step 1: Write failing tests in `tests/storage/test_events_and_storage.py`**
  - **Review Focus #3**：`EventBus` 订阅者队列 `maxsize=4` 停止读取时，发布 500 条 `token_delta` + 1 条 `level_finished`，`publish()` 在 `< 0.1s` 返回不阻塞，且关键事件 `level_finished` 不被丢弃（仅丢弃/合并 `coalesce_types`）。
  - **持久化边界**：3 线程并发写入 60 条 `level_attempts`（含 `puzzle_hash`、`cache_read_tokens`、`cache_creation_tokens`、`rules_version`、`game_file_hash`），无 `database is locked`；验证 `write_replay_atomic` 失败时不留下半写 `.json` 文件，且正常提交后 `data/replays/<attempt_id>.json` 已存在。
  - `runs.is_complete` 仅当 `total_count == expected_count` 且零 `api_error`/`interrupted` 为 `True`；`query_official_leaderboard` 按 `(model, thinking, game_id)` 取**最新（`latest`）** `is_complete=1` run，支持跨 `batch` 聚合。
  - `get_completed_levels(batch_id)` 返回 `solved`/`out_of_steps` 等终态，但**不**包含 `api_error` 与 `interrupted`。
- [ ] **Step 2: Run test to verify it fails**
  Run: `pytest tests/storage/test_events_and_storage.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement `events.py`, `db.py`, `trajectory.py`, `replay.py`**
  `schema_meta` 初始版本 `1`；SQLite 4 张表字段严格对齐 Spec §10.1；`assistant_text_excerpt` 与 `reasoning_excerpt` 统一截断 `2000` 字符。
- [ ] **Step 4: Run tests**
  Run: `pytest tests/storage/test_events_and_storage.py -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  Run: `git add src/puregamebench/core/events.py src/puregamebench/storage tests/storage/test_events_and_storage.py && git commit --only src/puregamebench/core/events.py src/puregamebench/storage/__init__.py src/puregamebench/storage/db.py src/puregamebench/storage/trajectory.py src/puregamebench/storage/replay.py tests/storage/test_events_and_storage.py -m "feat(storage): add bounded EventBus, SQLite WAL writer, and atomic replay files"`

---

### Task 6: 单局 `runner.py` 与三路并发 `orchestrator.py`（含 1/2/3 排名与 `--resume`）

**Files:**
- Create: `src/puregamebench/core/runner.py`
- Create: `src/puregamebench/core/orchestrator.py`
- Test: `tests/core/test_runner_and_orchestrator.py`

**Interfaces:**
- Consumes: `protocol`, `llm_client`, `context`, `events`, `storage/{db,trajectory,replay}`
- Produces:
  - `run_level(plugin, puzzle, client, limits, event_bus, slot, run_id, logs_dir, replays_dir, db, stop_event) -> LevelAttemptResult`
  - `compute_ranking(entries: list[ModelBatchStats], common_level_keys: set[tuple[str, str]] | None = None) -> list[RankedModel]`
  - `class Orchestrator`: `run_batch(models, games_and_puzzles, suite_meta, display_concurrency=3, resume_batch_id=None, stop_event=None) -> BatchSummary`

- [ ] **Step 1: Write failing tests in `tests/core/test_runner_and_orchestrator.py`（使用 fake `GamePlugin` + mock `LLMClient`）**
  - **Review Focus #2**：`max_steps=3` 时模型一次调用传 10 步，`apply_tool_call` 收到的 `budget.remaining_steps == 3`；若第 3 步通关则 `terminal == "solved"`（优先于 `out_of_steps` / `out_of_calls`）。
  - 终局优先级完整断言：`solved` > `deadlock`/`failed_final_attempt` > `out_of_steps` > `out_of_chances` > `out_of_calls`。
  - 重开机会：`chance_reset=True` 重置 `steps_in_chance` 但累加 `total_steps`。
  - **提交顺序**：mock `write_replay_atomic` 抛 `OSError` 时，SQLite 不得写入已完成的 `level_attempts` 行。
  - **Review Focus #3**：单调时钟 `max_duration_sec=0.05` 下慢流被中止并记 `out_of_time`（保留已统计 token）。
  - **三路并发与排队**：4 个模型、`display_concurrency=3` 时最大同时活跃数 `== 3`，每个模型独立 `LLMClient` 实例与计时器。
  - **Review Focus #4**：同分决胜按 `weighted_score` 降序 → `total_tokens`（含 cache）升序 → `total_duration_ms` 升序 → `total_steps` 升序；中断场景下模型 A 完成 5 题（1000 tok）、模型 B 完成 2 题（300 tok），`compute_ranking` **仅在共同完成的 2 题交集**上决出 #1/#2 并附带各自完成题数。
  - **`--resume`**：首跑第 2 题抛 `api_error`、第 3 题 `interrupted`；`--resume <batch_id>` 仅重跑第 2、3 题，跳过已完成的第 1 题。
- [ ] **Step 2: Run test to verify it fails**
  Run: `pytest tests/core/test_runner_and_orchestrator.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement `runner.py` and `orchestrator.py`**
  `run_level` 为每局生成不可变 UUID `attempt_id`；`ContextLengthError` 时循环调用 `ctx.force_shrink_on_api_error()` 并重试，捕获 `ContextOverflowError` 记 `context_overflow`；先 `write_replay_atomic` 再 `db.record_attempt`；`Orchestrator` 结束或中断时调用 `db.flush()` 后再发 `batch_finished` 与排名。
- [ ] **Step 4: Run tests**
  Run: `pytest tests/core/test_runner_and_orchestrator.py -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  Run: `git add src/puregamebench/core/runner.py src/puregamebench/core/orchestrator.py tests/core/test_runner_and_orchestrator.py && git commit --only src/puregamebench/core/runner.py src/puregamebench/core/orchestrator.py tests/core/test_runner_and_orchestrator.py -m "feat(core): add unified level runner and 3-LLM concurrent orchestrator"`

---

### Task 7: 题库加载器、原子并行生成器与校验器（`suites/`）

**Files:**
- Create: `src/puregamebench/suites/__init__.py`
- Create: `src/puregamebench/suites/loader.py`
- Create: `src/puregamebench/suites/generator.py`
- Test: `tests/suites/test_suites.py`

**Interfaces:**
- Consumes: `protocol`, `registry`, `paths`
- Produces:
  - `load_suite(suite_type: Literal["official", "custom"], paths: RuntimePaths, games: list[str] | None = None, verify_hash: bool = True) -> LoadedSuite`（含 `suite_id`, `suite_version`, `manifest_hash`, `game_file_hashes`, `puzzles_by_game`）
  - `generate_suite(registry, target_dir: Path, suite_type: Literal["custom", "official"], games: list[str], per_tier: int = 9, seed: int | None = None, suite_version: str = "custom", per_puzzle_timeout_sec: float = 30.0, max_workers: int | None = None, allow_official_overwrite: bool = False) -> Path`
  - `verify_suite(registry, loaded: LoadedSuite, require_27: bool = True) -> list[str]`（返回错误列表；空列表即通过）

- [ ] **Step 1: Write failing tests in `tests/suites/test_suites.py`**
  - 篡改 `official/<game>.json` 任意字节 → `load_suite(verify_hash=True)` 抛 `ValueError`（SHA-256 不匹配）。
  - 未传 `allow_official_overwrite=True` 时生成 `official` → 抛 `PermissionError`。
  - **原子保留旧 `custom`**：已有 `custom` 时，再次生成若某游戏抛异常或超 `deadline`，原 `suites/custom/` 内容与 `manifest.json` 毫发无损。
  - 局部 `--games g1` 重生成 `custom` → 同步发布新 `manifest.json`（保留 `g2` 旧 `file_hash` 并更新 `g1` `file_hash`）。
  - **Review Focus #4**：两次随机生成 `custom` 均产出 `fake-easy-01`，但 `puzzle_hash` 不同。
  - `custom` 目录不存在时 `load_suite("custom", ...)` 报清晰 `FileNotFoundError` 提示先运行 `pgb generate`。
  - `verify_suite` 在 `witness` 无法在真实 `LevelLimits` 内通关或 `official` 某档不足 9 题时返回明确错误。
- [ ] **Step 2: Run test to verify it fails**
  Run: `pytest tests/suites/test_suites.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement `loader.py` and `generator.py`**
  并行采用 `ProcessPoolExecutor`（单测/小批量支持 `max_workers=1`）；每个任务传入显式单调 `deadline_mono`；写入同父目录临时目录，全部 `verify_puzzle` 通过后用原子重命名替换文件与 `manifest.json`。
- [ ] **Step 4: Run tests**
  Run: `pytest tests/suites/test_suites.py -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  Run: `git add src/puregamebench/suites tests/suites/test_suites.py && git commit --only src/puregamebench/suites/__init__.py src/puregamebench/suites/loader.py src/puregamebench/suites/generator.py tests/suites/test_suites.py -m "feat(suites): add official/custom loader, atomic generator, and verifier"`

---

### Task 8: 展示后端（`none` / `tui` / `web`）、静态榜单导出器与 CLI

**Files:**
- Create: `src/puregamebench/display/__init__.py`
- Create: `src/puregamebench/display/headless.py`
- Create: `src/puregamebench/display/tui.py`（支持 1~3 列并列 Rich Live + `<120`/`<80` 列降级 + ASCII `#1/#2/#3` 领奖台）
- Create: `src/puregamebench/display/web_server.py`（本地 `127.0.0.1` HTTP + WebSocket，缓存各槽位最新 snapshot 供后加入浏览器同步，`--keep-web`）
- Create: `src/puregamebench/storage/exporter.py`（导出 `data/site/` + `serve_static_site()`）
- Create: `src/puregamebench/cli.py`（`list-games` / `run` / `generate` / `verify-suite` / `leaderboard show|build|serve`）
- Modify: `run.py`（改为薄兼容壳转发 `--module` / `--module_mode` / `--no-tui` / `--thinking` / `--output` 到 `pgb run`）
- Test: `tests/core/test_display_exporter_cli.py`

**Interfaces:**
- Consumes: `events`, `orchestrator`, `storage/db`, `suites/{loader,generator}`, `paths`
- Produces:
  - `pgb` 全部子命令（Spec §11），`--display` 接受 `none | tui | web | tui,web`
  - `export_static_site(db: BenchmarkDB, replays_dir: Path, web_dist_dir: Path, out_dir: Path) -> Path`

- [ ] **Step 1: Write failing tests in `tests/core/test_display_exporter_cli.py`**
  - `export_static_site` 产出 `index.html`、`data/index.json`、`data/replays/<attempt_id>.json`；断言 `data/site/` 内**不包含** `data/logs/` 的原始 `messages` 字段；`index.json` 含 `puzzle_hash`、`(model, thinking)`、`is_complete` 与 `official`/`custom` 分组。
  - `TUI` 在模拟 `width=160`（3 列）与 `width=75`（窄屏降级）渲染 3 槽位均不抛异常；`render_podium_ascii` 正确输出 `#1 / #2 / #3`（中断时标注共同关卡数）。
  - `WebLiveServer` 启动于 `127.0.0.1:0`，推入 `slot_assigned` + `level_started` 后，新连入 WebSocket 客户端立即收到 `state_sync` 完整槽位快照。
  - `cli.py` 解析 `--display tui,web`、`--resume <id>`、`--suite custom`、`--export-json`；旧 `run.py --module sokoban --no-tui` 参数映射正确。
- [ ] **Step 2: Run test to verify it fails**
  Run: `pytest tests/core/test_display_exporter_cli.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement `headless.py`, `tui.py`, `web_server.py`, `exporter.py`, `cli.py`, and thin `run.py`**
  `--display web` 未安装 `websockets` 时给出明确安装提示 `pip install "puregamebench[web]"`；`run` 收到 `SIGINT` 时置位 `stop_event` 并优雅退出码 `130`。
- [ ] **Step 4: Run tests**
  Run: `pytest tests/core/test_display_exporter_cli.py -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  Run: `git add src/puregamebench/display src/puregamebench/storage/exporter.py src/puregamebench/cli.py run.py tests/core/test_display_exporter_cli.py && git commit --only src/puregamebench/display/__init__.py src/puregamebench/display/headless.py src/puregamebench/display/tui.py src/puregamebench/display/web_server.py src/puregamebench/storage/exporter.py src/puregamebench/cli.py run.py tests/core/test_display_exporter_cli.py -m "feat(display,cli): add multi-mode displays, static exporter, and pgb CLI"`

---

### Task 9: 公共游戏契约测试套件 + 迁移 `sokoban` 与 3 档生成器

**Files:**
- Create: `src/puregamebench/games/__init__.py`
- Create: `src/puregamebench/games/sokoban/{__init__,engine,generator,render,plugin}.py`（迁自 `sokoban/game.py` 与 `common/tui.py` 中 `sokoban_to_rich`）
- Create: `tests/games/__init__.py`
- Create: `tests/games/contract.py`（所有 16 款游戏复用的参数化契约断言）
- Create: `tests/games/test_sokoban.py`

**Interfaces:**
- Produces:
  - `assert_plugin_contract(plugin: GamePlugin)`（验证：`reset` 幂等、非法动作不破坏状态、隐藏信息不泄露、`witness` 重放通关、`snapshot()` 可 JSON 序列化且含 `schema_version`/`game_id`/`state`、3 档生成可解且 `difficulty_metrics` 严格单调）
  - `SokobanPlugin`（注册 ID `"sokoban"`，英文 prompt，`move`/`restart` 工具，每机会 `steps_in_chance` 重置，**默认限时 `600/900/1800s`**）

- [ ] **Step 1: Write `tests/games/contract.py` and failing `tests/games/test_sokoban.py`**
  断言：`assert_plugin_contract(SokobanPlugin())`；`StepBudget(remaining_steps=2, ...)` 下提交 `"RRRRR"` 最多执行 2 步，第 2 步到位时 `terminal == "solved"`；推箱子死局检测与 `restart()` 触发 `chance_reset=True`；`easy`/`medium`/`hard` 推数区间严格不重叠（`8..19` / `20..34` / `35..60`）。
- [ ] **Step 2: Run test to verify it fails**
  Run: `pytest tests/games/test_sokoban.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement `games/sokoban/` 4 文件**
  生成器：随机挖空房间 + 放目标 + 逆向拉箱（验证玩家可达）+ BFS/A* 最小推数校验并记录精确 `witness` 动作串；循环内检查 `deadline_mono`。对原 `sokoban/puzzles.json` 12 题跑脚本尝试求 `witness`：仅保留验证通过且落入不重叠推数区间的旧题（标 `legacy_id`），其余由生成器补足。
- [ ] **Step 4: Run tests**
  Run: `pytest tests/games/test_sokoban.py -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  Run: `git add src/puregamebench/games/__init__.py src/puregamebench/games/sokoban tests/games/__init__.py tests/games/contract.py tests/games/test_sokoban.py && git commit --only src/puregamebench/games/__init__.py src/puregamebench/games/sokoban/__init__.py src/puregamebench/games/sokoban/engine.py src/puregamebench/games/sokoban/generator.py src/puregamebench/games/sokoban/render.py src/puregamebench/games/sokoban/plugin.py tests/games/__init__.py tests/games/contract.py tests/games/test_sokoban.py -m "feat(games): add game contract harness and migrate sokoban with generator"`

---

### Task 10: 迁移 `cube` 与打乱序列生成器

**Files:**
- Create: `src/puregamebench/games/cube/{__init__,engine,generator,render,plugin}.py`（基于工作区**最新** `cube/game.py`、`cube/test.py` 与 `common/tui.py` `cube_to_rich`）
- Create: `tests/games/test_cube.py`

**Interfaces:**
- Produces: `CubePlugin`（注册 ID `"cube"`，英文 prompt，`apply_moves` 工具，支持 `--game-opt size:2|3` 仅过滤子集；`official` 27 题：`easy`=9×2×2 深 3~6、`medium`=9×3×3 深 4~7、`hard`=9×3×3 深 8~14，逆打乱序列即精确 `witness`）。

- [ ] **Step 1: Write failing `tests/games/test_cube.py`**
  断言：`assert_plugin_contract(CubePlugin())`；保留 `tests/test_games.py` 中现有魔方回归用例（含工作区未提交的 32 行新增测试）；`StepBudget(remaining_steps=1, ...)` 末步还原返回 `solved` 且不执行后续 token；`filter_puzzles(size=2)` 仅返回 9 道 `easy` 题，`size=3` 返回 18 道 `medium+hard` 题；2×2 与浅层 3×3 验证打乱不塌缩到已还原态。
- [ ] **Step 2: Run test to verify it fails**
  Run: `pytest tests/games/test_cube.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement `games/cube/` 4 文件**
  生成器生成无连续同面/对立面冗余的随机打乱并计算逆序列作为 `witness`；2×2 用 BFS 核验精确距离落入 `3..6`。
- [ ] **Step 4: Run tests**
  Run: `pytest tests/games/test_cube.py -v`
  Expected: PASS.
- [ ] **Step 5: Commit**
  Run: `git add src/puregamebench/games/cube tests/games/test_cube.py && git commit --only src/puregamebench/games/cube/__init__.py src/puregamebench/games/cube/engine.py src/puregamebench/games/cube/generator.py src/puregamebench/games/cube/render.py src/puregamebench/games/cube/plugin.py tests/games/test_cube.py -m "feat(games): migrate cube with scramble-sequence generator"`

---

### Task 11: 迁移 `bridge_lab`、英文诊断映射、参数化生成器并冻结 `official v0.1`（81 题）

**Files:**
- Create: `src/puregamebench/games/bridge_lab/{__init__,engine,anim,generator,render,plugin}.py`（`engine.py` 原样迁自工作区**最新** `bridge_lab/engine.py`，**不改中文诊断原文与数值逻辑**）
- Modify: `tests/games/test_bridge_lab_engine.py`（Task 1 已迁入，此处仅更新 import 到 `puregamebench.games.bridge_lab.engine`，保持中文子串断言通过）
- Create: `tests/games/test_bridge_lab.py`
- Create: `suites/official/{manifest,sokoban,cube,bridge_lab}.json`（`v0.1`，共 81 题）

**Interfaces:**
- Produces: `BridgeLabPlugin`（注册 ID `"bridge_lab"`，英文 prompt + `plugin.py` 英文诊断映射，`submit` 最多 2 次机会，返回车辆过桥物理应力子帧 `frames[]`）。

- [ ] **Step 1: Write failing `tests/games/test_bridge_lab.py`**
  断言：`assert_plugin_contract(BridgeLabPlugin())`；中文诊断字符串（如 `"重合"`、`"禁建区"`、`buckling`）经 `plugin.format_feedback_en()` 后返回纯英文可读诊断；2 次失败提交后 `terminal == "failed_final_attempt"`；3 档生成题各自 `witness` 通过**未修改原题面** `analyze_bridge()` 验算（`res.valid and res.passed`）。
- [ ] **Step 2: Run test to verify it fails**
  Run: `pytest tests/games/test_bridge_lab.py -v`
  Expected: FAIL.
- [ ] **Step 3: Implement `games/bridge_lab/` 与参数化生成器**
  - 原样迁入 `bridge_lab/engine.py` 与 `anim.py`；仅在 `plugin.py` 编写轻量错误码/正则到英文的反馈映射，保留 `engine.py` 零风险。
  - 参数化生成器：`easy`（单跨/缺杆容错 Pratt/Warren 桁架 + 基准桁架 `witness`）、`medium`（单叶/双叶活动桥或升降货台 + 基准 `witness`）、`hard`（多车队/三泊位复合工况 + 基准 `witness`），每道题必经 `analyze_bridge()` 实测通过并记录 `cost` 到 `difficulty_metrics`。
  - 原 6 个手写关（`bridge_lab/problems/*.json`）：仅在为其构造出通过**未修改原题面** `analyze_bridge()` 的 `witness` 后迁入 `official`；尚未有 `witness` 的暂留作 `tests/fixtures/bridge_lab/` 回归夹具，由生成器补齐至 9+9+9 = 27 题。
- [ ] **Step 4: Generate & freeze `official v0.1` (81 puzzles) and verify**
  Run: `pgb generate --games sokoban,cube,bridge_lab --freeze-official --force --suite-version v0.1 --seed 20261205 && pgb verify-suite --suite official`
  Expected: Exit 0，`sokoban: 27/27`, `cube: 27/27`, `bridge_lab: 27/27`, SHA-256 manifest verified。
- [ ] **Step 5: Run tests & remove obsolete top-level module duplicates（仅当全部测试改走新包后）**
  Run: `pytest tests/games/test_bridge_lab.py tests/games/test_bridge_lab_engine.py -v`
  Expected: PASS（随后按 Spec §5.3 清理旧 `common/`、`sokoban/`、`cube/`、`bridge_lab/` 重复文件，保留薄壳 `run.py`）。
- [ ] **Step 6: Commit**
  Run: `git add src/puregamebench/games/bridge_lab suites/official tests/games/test_bridge_lab.py tests/games/test_bridge_lab_engine.py && git commit --only src/puregamebench/games/bridge_lab suites/official tests/games/test_bridge_lab.py tests/games/test_bridge_lab_engine.py -m "feat(games): migrate bridge_lab and freeze official suite v0.1 (81 puzzles)"`

---

### Task 12: Vite + Three.js 双模前端、3 款专属 3D 场景与仓库外 Wheel 验收

**Files:**
- Create: `web/{package.json,tsconfig.json,vite.config.ts,index.html}`
- Create: `web/src/{main.ts,types.ts,styles.css}`
- Create: `web/src/api/{staticClient.ts,liveSocket.ts}`
- Create: `web/src/engine3d/{scissorManager.ts,timeSync.ts,primitives.ts}`
- Create: `web/src/scenes/{registry.ts,sokoban.ts,cube.ts,bridge_lab.ts}`
- Create: `web/src/pages/{LeaderboardPage.ts,RunDetailPage.ts,ParallelReplayPage.ts,LiveArenaPage.ts}`
- Create: `web/src/components/{rankingTable.ts,efficiencyChart.ts,replayControls.ts,paneHud.ts}`
- Create: `web/src/engine3d/__tests__/timeSync.test.ts`

**Interfaces:**
- Produces:
  - `interface GameSceneRenderer { init(scene: THREE.Scene, snapshot: Snapshot): void; applySnapshot(snapshot: Snapshot, animateMs: number): void; update(dt: number): void; dispose(): void; }`
  - `registerScene(gameId: string, factory: () => GameSceneRenderer)`
  - `ScissorManager`: 单 `THREE.WebGLRenderer` + 1~3 个独立覆盖层 DOM `<div>`（每个 `OrbitControls` 绑定各自 `<div>`，从 `getBoundingClientRect()` 计算 `viewport`/`scissor` 与 `camera.aspect`），支持 `syncCamera: boolean` 开关与 `ResizeObserver`。
  - `buildSharedCompressedTimeline(runs: ReplayTurn[][], maxIdleMs?: number)`: **三路共享分段压缩时间映射**（仅压缩所有活跃路同时等待 LLM 响应的空白区间），绝不翻转冲线顺序。

- [ ] **Step 1: Initialize `web/` project & write failing `timeSync.test.ts`（Node 内置 `node --test` 或 `vitest`）**
  - **Review Focus #4**：`filterComparableAttempts(attempts, targetPuzzleHash)` 严格按 `puzzle_hash` 匹配，即使 `level_id` 同为 `sokoban-easy-01` 也排除不同 `puzzle_hash`。
  - **共享时间压缩不变式**：A 原始耗时 12s、B 原始耗时 18s、C 原始耗时 15s；经 `buildSharedCompressedTimeline` 映射后 `t'(A) < t'(C) < t'(B)` 严格保序，且 `computeFinishMedals` 始终读取原始未压缩 `duration_ms` 与 `passed`。
  - **Step Sync**：严格按 API `turn_idx` 索引，单回合内多步子帧映射到 `[turn_idx, turn_idx + 1)`。
- [ ] **Step 2: Run frontend unit test to verify it fails**
  Run: `cd web && npm test`
  Expected: FAIL.
- [ ] **Step 3: Implement `engine3d/`, `scenes/{sokoban,cube,bridge_lab}.ts`, `api/`, `pages/`, `components/`**
  - `sokoban.ts`：石砖地板、木箱、发光目标垫、角色滑行推箱插值。
  - `cube.ts`：倒角 2×2/3×3 立体魔方，逐层四元数旋转动画。
  - `bridge_lab.ts`：峡谷水面、3D 桁架杆件（按应力比绿→黄→红着色）、双叶铰接旋转与车辆过桥动画。
  - 4 个 Hash 路由页：`#/`（总榜：默认 `(suite_version, rules_version)` `official` `is_complete=true`、`(model, thinking)` 最新 run、效率散点/Pareto 图与热力矩阵、支持切 `custom`/历史全部 run）、`#/runs/:id`、`#/replay`（仅静态站：按 `puzzle_hash` 选 1~3 路并行回放 + 双轴同步 + 思考摘要抽屉 + 隐藏真值开关）、`#/live`（连本地 WS 实时 1~3 路 3D 对战 + 终局 #1/#2/#3 领奖台）。
- [ ] **Step 4: Type-check, test, and build `web/dist`**
  Run: `cd web && npx tsc --noEmit && npm test && npm run build`
  Expected: Exit 0，`web/dist/index.html` 与 hashed assets 生成。
- [ ] **Step 5: Review Focus #5 — Out-of-repo wheel & end-to-end smoke verification**
  Run:
  ```bash
  python3 -m build --wheel
  python3 -m venv /tmp/pgb-smoke-venv
  /tmp/pgb-smoke-venv/bin/pip install dist/puregamebench-0.1.0-py3-none-any.whl
  (cd /tmp && /tmp/pgb-smoke-venv/bin/pgb verify-suite --suite official && /tmp/pgb-smoke-venv/bin/pgb leaderboard build --data-dir /tmp/pgb-smoke-data --out /tmp/pgb-smoke-site)
  rm -rf /tmp/pgb-smoke-venv /tmp/pgb-smoke-data /tmp/pgb-smoke-site
  ```
  Expected: 脱离仓库目录执行全部 Exit 0，`/tmp/pgb-smoke-site/index.html` 与 `data/index.json` 生成成功；并手动/Playwright 验证三分屏独立拖动、同步视角开关与窗口缩放。
- [ ] **Step 6: Run full Phase 1 test suite & commit**
  Run: `pytest tests/ -v`
  Expected: All PASS.
  Run: `git add web && git commit --only web -m "feat(web): add Vite+Three.js dual-mode live arena, leaderboard, and 3-way parallel replay"`
