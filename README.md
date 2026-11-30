# CLI 测试跑手

通过 `cli/run.py` 统一驱动三个模块（sokoban / cube / bridge_lab）的 LLM 评测，
结果写入 JSON，可选 TUI 实时面板。

---

## 快速开始

```bash
# 1. 复制配置模板，填入真实密钥
cp cli/config.yaml.example cli/config.yaml

# 2. 安装依赖
pip install anthropic openai pyyaml rich

# 3. 跑一个模块
python3 cli/run.py --module cube --models claude-opus-5-5
```

---

## 通用参数

```
python3 cli/run.py
  --module   sokoban|cube|bridge_lab|all   # 必填，all = 依次跑三个
  --models   MODEL [MODEL ...]             # 省略 = 跑 config.yaml 里所有模型
  --module_mode  KEY:VALUE[:KEY:VALUE...]  # 模块专属参数，见下文
  --module_help                            # 打印当前模块的 --module_mode 说明后退出
  --thinking                               # 对所有模型注入最高思考（thinking=max）
  --output   DIR                           # 结果目录，默认 cli/results/
  --no-tui                                 # 关闭 TUI，改用纯 print 输出
```

---

## 模块参数：`--module_mode`

格式为冒号分隔的键值对，例如 `mode:3:level:3x01,3x03`。

### sokoban

| Key   | 值                                 | 默认     |
|-------|------------------------------------|----------|
| level | 逗号分隔的关卡 ID，或 `all`        | all      |

**可用关卡 ID**（12 道）：
`v2-s1-01`, `v2-s1-02`, `v2-s2-01`, `v2-s2-02`,
`v2-s3-01`, `v2-s3-02`, `v2-s4-01`, `v2-s4-02`,
`v2-s5-01`, `v2-s5-02`, `v2-s6-01`, `v2-s6-02`

```bash
# 跑全部关卡
python3 cli/run.py --module sokoban --models gpt-4o

# 只跑两道
python3 cli/run.py --module sokoban --module_mode level:v2-s1-01,v2-s2-01 --models gpt-4o
```

### cube

| Key   | 值                                        | 默认                   |
|-------|-------------------------------------------|------------------------|
| mode  | `2` 或 `3`（魔方尺寸）                   | 按关卡 ID 自动推断     |
| level | 逗号分隔的关卡 ID，或 `all`              | all（2×2 默认关卡）    |

**关卡命名规则**：`{尺寸}x{两位序号}`

| 前缀  | 对应题库     | 默认跑？ |
|-------|-------------|---------|
| `2x01`–`2x04` | 2/easy  前 4 题 | ✓ |
| `2x05`–`2x08` | 2/medium 前 4 题 | ✓ |
| `3x01`–`3x04` | 3/easy  前 4 题 | — |
| `3x05`–`3x08` | 3/medium 前 4 题 | — |

> 3×3 关卡不在默认列表中，需明确指定 `mode:3` 或直接写 `3x` 开头的 ID。

```bash
# 跑全部默认 2×2 关卡
python3 cli/run.py --module cube --models claude-opus-5-5

# 只跑两道 2×2
python3 cli/run.py --module cube --module_mode level:2x01,2x03 --models claude-opus-5-5

# 跑全部 3×3 默认关卡
python3 cli/run.py --module cube --module_mode mode:3:level:all --models claude-opus-5-5

# 只跑一道 3×3
python3 cli/run.py --module cube --module_mode mode:3:level:3x01 --models claude-opus-5-5

# 查看详细参数说明
python3 cli/run.py --module cube --module_help
```

### bridge_lab

| Key   | 值                                        | 默认           |
|-------|-------------------------------------------|----------------|
| level | 逗号分隔的关卡 ID，或 `all`              | all（全 6 关） |

**可用关卡 ID**（按难度）：

| ID            | 难度    |
|---------------|---------|
| `resilience`  | simple  |
| `long-span`   | simple  |
| `twin-leaf`   | medium  |
| `cargo-lift`  | medium  |
| `convoy`      | complex |
| `three-docks` | complex |

```bash
# 跑全部关卡
python3 cli/run.py --module bridge_lab --models deepseek-reasoner

# 只跑简单关
python3 cli/run.py --module bridge_lab --module_mode level:resilience,long-span --models deepseek-reasoner

# 查看详细参数说明
python3 cli/run.py --module bridge_lab --module_help
```

---

## 配置文件

复制 `cli/config.yaml.example` 为 `cli/config.yaml` 并填入密钥（`llm_auth_token` 也支持 `${ENV_VAR}` 或环境变量名，自动从环境变量读取）。
`config.yaml` 已加入 `.gitignore`，不会被提交。

```yaml
- llm_model: claude-opus-5-5
  llm_base_url: https://api.anthropic.com
  llm_auth_token: YOUR_API_KEY
  llm_type: anthropic_message        # anthropic_message | openai_completion | openai_response
  thinking: max                      # none（默认）或 max
```

`llm_type` 决定协议格式（与提供商无关）：

| llm_type            | 适用场景                          | thinking=max 注入方式          |
|---------------------|-----------------------------------|-------------------------------|
| `anthropic_message` | Claude 官方 / 兼容代理           | `thinking: {type: "adaptive"}` |
| `openai_completion` | OpenAI / DeepSeek / Kimi / GLM   | `reasoning_effort="max"`       |
| `openai_response`   | GPT-6.x Responses API            | `reasoning: {effort: "max"}`   |

---

## 结果输出

每次运行在 `cli/results/<module>/` 下写入一个 JSON 文件，
文件名格式为 `YYYYMMDD_HHMMSS_<model>.json`。

TUI 模式（默认）会在所有任务完成后打印 ASCII 汇总表；
Ctrl+C 中断时同样输出已完成部分的汇总。

轨迹日志（JSONL）写入 `cli/logs/`，每个模型 × 时间戳一个子目录。

---

## 单独运行各模块

三个模块也可以独立调用（`--module_mode` / `--module_help` 同样有效）：

```bash
python3 cli/sokoban/test.py --module_mode level:v2-s1-01 --models gpt-4o
python3 cli/cube/test.py    --module_mode mode:3:level:3x01
python3 cli/bridge_lab/test.py --module_mode level:resilience
```
