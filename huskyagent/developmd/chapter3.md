# Phase 3：上下文工程

← [返回开发总指南](./DEVELOPMENT_GUIDE.md) · [Phase 2](./chapter2.md) 已完成 · 预计 **1 周**

---

## 一、本阶段要做什么

Phase 2 已经把 **Agent 公式补全**：`Agent.chat()` 的 `while` 能串行执行 `read` / `write` / `edit` / `bash`，失败会写回 `role=tool`。长任务现在会暴露三个新问题：

1. 模型**数不清**自己调了几次同一工具，容易死循环。
2. 单次 `bash` / `read` 结果已经能到数万字符，几轮就把窗口撑满。
3. 动态信息（当前时间、工作目录）如果写进 `system_prompt`，会把 **KV Cache / Prompt Cache 前缀**整段作废。

Phase 3 的目标是：**在不改 ReAct 骨架的前提下，给每次 LLM 调用装上 Harness 的「眼睛」——状态栏、截断、压缩。** 这是 ai-agent-book 第 2 章的主线，也是全书最关键的一章。

```
self.messages（权威轨迹，不含临时 hint）
  → transform_context()
        1. 若超阈值：压缩旧 tool 结果（写回轨迹）
        2. 末尾注入 <system_hint>（仅本轮请求，不入轨迹）
  → build_llm_payload / provider.stream
```

| 组件 | Phase 2 已有 | Phase 3 要实现 | Phase 3 暂不实现 |
| --- | --- | --- | --- |
| **LLM** | 流式 `text_delta` / `done` + 拼 `tool_calls` | 压缩可用同一 Provider 做一次非流式摘要（可选） | thinking/reasoning 回传策略 |
| **上下文** | 静态 `system_prompt.md` + 完整轨迹 | System Hint、统一截断、窗口化压缩 | Skills 按需加载、RAG、用户记忆（Phase 6） |
| **工具** | 4 个工具；`bash` 有 30_000 字符硬切；`read` 默认 2000 行 | 所有 tool 结果走统一 `truncate`；计数进入状态栏 | 并行、审批、沙箱（Phase 4）；Grep/Glob/TodoWrite（Phase 6） |
| **Harness** | `while` + `max_iterations=20` + CallLog | `transform_context()` 钩子 | Session 持久化、`/sessions`（Phase 5） |

### 为什么现在才做上下文工程？

1. **先有轨迹再谈管理**：没有 tool 结果，压缩和状态栏没有东西可提炼。
2. **对齐书的主线**：第 1 章证明「模型只能看见你给的」；第 2 章讲「给什么、放哪、何时做减法」。
3. **不要用滑动窗口偷懒**：丢掉旧消息会同时破坏缓存前缀和关键 tool 结果。压缩是替换内容，不是删轮次。

---

## 二、核心概念（必读）

### 2.1 上下文窗口里到底有什么

每次 `provider.stream` 发出去的，仍是第 1 章那五个部分：`system` + `tools` + `user` / `assistant` / `tool` 轨迹。Phase 3 不增加新的 API 角色，只改变**轨迹在送出前怎么被改写**。

当前代码（`agent.py`）有一处不对称，本阶段要收掉：

```python
# 现在：CallLog 走 context()（含 system），stream 走裸 messages
request_body["messages"] = self.context()
self.provider.stream(self.messages, self.system_prompt, tools=schemas)
```

Phase 3 之后，**模型实际看到的列表**必须经过 `transform_context()`。`self.messages` 仍是权威轨迹；hint 是请求视图，不是历史。

### 2.2 KV Cache：动态信息禁止进 system

第 2 章三条实践结论，本阶段必须遵守：

1. **`system_prompt.md` 和 tools schema 一旦定下来就不要改**（含不要每轮改时间戳、不要按调用频率重排工具）。
2. **动态信息追加到末尾**，不要改已有前缀。
3. **继续用标准 role 消息**，不要把轨迹拼成 `"USER: ... ASSISTANT: ..."` 纯文本。

反面教材：把 `Current time: {{now}}` 写进 system prompt → 每次请求前缀从第一行就变 → Prompt Cache 全 miss。HuskyAgent 的时间、工作目录、工具计数，全部放进**最后一条临时 user 消息**。

内部字段 `timestamp`（Phase 1 已有）仍然**不发给模型**。状态栏里的「当前时间」是框架现算的一行字，不是把每条消息的 ISO 时间戳塞进 payload。

### 2.3 System Hint = Agent 状态栏

书里「Agent 状态栏」和实验目录 `chapter2/system-hint/` 是同一件事：把隐式状态**提炼成可检索的几行字**，贴在上下文末尾。

模型擅长从上下文里**查找**，不擅长在一次前向里**自己数遍**「read 调了几次」。所以：

```xml
<system_hint>
# System State
Current Time: 2026-09-01 18:32:00
Working Directory: /tmp/husky-phase3
OS: Darwin
Python: Python 3.12.x

# Tool Call Statistics
- read: 3 calls
  ⚠️  Tool 'read' has been called 3 times. Consider alternative approaches.
- bash: 1 calls
</system_hint>
```

注入方式对齐 `chapter5/coding-agent/agent.py`：

```python
view = list(self.messages)           # 不要把 hint append 进 self.messages
view.append(user_message(f"<system_hint>\n{hint}\n</system_hint>"))
```

更新策略本阶段选定 **实现一：每轮替换**（书 2.15 节）：hint **不写入** `self.messages`，每次调用前现算一条贴在视图末尾。代价只是「上一轮 hint 之后那一小段后缀」无法命中缓存；前缀（system + 真实历史）仍可复用。不要用「实现二：持久追加」——否则每轮多一条陈旧 hint，轨迹会被自己污染。

**计数必须用代码维护**。书明确写：模型几乎无条件相信状态栏；用 LLM 去「统计调用次数」会错，且错了 Agent 会当真。

TODO 列表：总指南标了可选。本阶段**不实现 TodoWrite 工具**；状态栏预留 `# Current TODO List` 段落即可（列表为空则整段省略）。

### 2.4 截断 ≠ 压缩

| | 截断 truncation | 压缩 compaction |
| --- | --- | --- |
| 何时 | **工具刚执行完**，写入 `role=tool` 之前 | **下一次 LLM 调用前**，上下文估计超阈值 |
| 对象 | 这一次的 stdout / 文件内容 | 轨迹里**较旧**的 tool 结果 |
| 实现 | 纯代码，确定性 | 先窗口化 + 标记；摘要可用 LLM |
| 缓存 | 替换字符串一旦写入就**冻结**（书 / Claude Code 做法） | 改历史中间 → 该点之后 cache miss，故要批量、少触发 |

Phase 2 已有的零散上限：

- `tools/bash.py`：`MAX_OUTPUT_CHARS = 30_000`
- `tools/read.py`：默认 2000 行、单行 2000 字符

本阶段抽成 `context/truncate.py`，**所有** tool 的 `content` 在进 `messages` 前再过一遍（含 JSON payload 本身过长）。截断后必须带原文长度，让模型知道「后面还有，请用 offset/limit 再读」，而不是以为文件只有这么长。

对齐 pi `harness/utils/truncate.ts` 的语义即可，不必抄 UTF-8 逐字节实现：字符数 + 行数双限制，先到先停。`read` 适合 **head**（留开头）；`bash` 适合 **tail**（留结尾，错误通常在最后）。

### 2.5 压缩：本阶段只实现一种

实验 2-10 对比了 6 种策略。HuskyAgent **只实现窗口化（windowed）**，原因：

- 无压缩：几次大 `read`/`bash` 就会溢出（实验里约 5 轮搜网页就爆 128K）。
- 滑动窗口：第 2 章点名有害——丢前缀 + 丢旧 tool 结果 → 模型反复读同一文件。
- 窗口化：最近的 tool 结果保持原文；更早的、未标 `[COMPRESSED]` 的 tool 内容一次性压掉；system / tools / 用户原话尽量不动。

触发：用廉价估计 `approx_tokens ≈ 字符数 // 4`（**不要**为本阶段新加 `tiktoken`）。默认预算可先设 `max_context_tokens=32_000`，阈值 `0.8`。真实窗口以你用的模型为准，预算是 Harness 的保险丝，不是模型官方上限。

压缩对象：**旧的 `role=tool` 的 `content`**，不是删掉整轮 assistant/tool 对（删了 `tool_call_id` 对不齐会 400）。压完打上明确标记，例如 content 以 `[COMPRESSED]` 开头，避免下一轮再压。

摘要质量：有 Provider 时，用一次非流式 LLM 把多条旧 tool 收成「读过哪些路径、命令结果要点、失败原因」；单测用假压缩器（截断 + 标记），不消耗 Key。

### 2.6 `transform_context`（对齐 pi）

pi 的数据流：

```
AgentMessage[] → transformContext() → convertToLlm() → LLM
```

HuskyAgent 对应：

```
self.messages → transform_context() → build_llm_payload(system, view) → stream
```

钩子在**每一次** `provider.stream` 之前跑（含工具循环的第 2、第 3 轮），不是只在用户刚输入时跑一次。

```python
def transform_context(self, messages: list[Message]) -> list[Message]:
    compacted = self.compactor.maybe_compact(messages)  # 超阈值才改；可能写回 self.messages
    return self.hints.attach(compacted)                 # 返回新 list，self.messages 不含 hint
```

### 2.7 三层阅读法

| 层级 | Phase 3 关注 | 暂时跳过 |
| --- | --- | --- |
| **Starter** | 状态栏 preview；压缩实验 README 的 6 种策略表 | 注意力热力图前端、Prompt Cache 计费细节 |
| **Builder** | chapter5 如何 append hint；pi `transformContext` 调用点；windowed 策略 | Skills、提示注入、子 Agent 隔离 |
| **Maintainer** | mock：hint 不进 `self.messages`；压缩不拆 `tool_call_id`；截断单测 | 实验 2-10 全量跑 6 策略对比表 |

---

## 三、参考阅读清单

按顺序阅读。第 2 章正文是本阶段理论核心；**KV Cache 原理细节可跳过，三条结论必须留下。**

| 顺序 | 资料 | 路径 | 重点看什么 |
| --- | --- | --- | --- |
| 1 | 第 2 章正文 | `ai-agent-book/book/chapter2.md` | API 消息结构回顾；KV Cache 开篇三条；状态栏位置；压缩动机与窗口化 |
| 2 | 状态栏实验 README | `ai-agent-book/chapter2/system-hint/README.md` | `--mode preview`；五种技术里本阶段只要时间 / 计数 / 系统状态 |
| 3 | chapter5 注入代码 | `ai-agent-book/chapter5/coding-agent/agent.py`（约 145–153 行）+ `system_state.py` | `messages.copy()` + 末尾 user；`get_system_hint()`；3 次告警 |
| 4 | 压缩实验 README | `ai-agent-book/chapter2/context-compression/README.md` | 六种策略对比；本阶段只抄 **windowed** 的触发 + `[COMPRESSED]` |
| 5 | pi 消息流 | `pi/packages/agent/README.md` 的 Message Flow | `transformContext` 在 `convertToLlm` 之前 |
| 6 | pi 循环调用点 | `pi/packages/agent/src/agent-loop.ts`（`streamAssistantResponse`） | 每次请求前 `transformContext(messages)` |
| 7 | pi 截断 | `pi/packages/agent/src/harness/utils/truncate.ts` 文件头注释 | 行数 / 字节双限制；read=head，bash=tail |

**可选深入**：

- `chapter2/system-hint/` 跑 `python main.py --mode preview`（无 Key）
- `chapter2/context-compression/compression_strategies.py` 里 `WINDOWED_CONTEXT` 分支
- `pi/packages/agent/src/harness/compaction/compaction.ts` — 生产级摘要提示（本阶段不要整份移植）

**本阶段不要读 / 不要实现**：

- Agent Skills、提示注入（第 2 章中后段，Phase 6）
- 子 Agent 上下文隔离（压缩节末尾，Phase 6 / 多 Agent）
- `before_tool_call`、并行工具、沙箱（Phase 4）
- Session JSONL、`/sessions`（Phase 5）
- 实验 2-2 注意力可视化前端（理论够用即可）

---

## 四、HuskyAgent 要实现什么

### 4.0 从当前代码改什么

以 Phase 2 **现有文件**为起点，不要重写 `while` 循环：

| 现有 | Phase 3 变更 |
| --- | --- |
| `Agent.chat()` 把 `self.messages` 直接交给 `stream` | 先 `view = transform_context(self.messages)`，再 `stream(view, ...)` |
| `Agent.context()` = `build_llm_payload(system, self.messages)` | `context()` 表示**模型将看到的**列表（含 hint）；权威历史仍是 `self.messages` |
| `system_prompt.md` 静态规则 | **禁止**写入当前时间 / cwd；规则可加一句「遵守 `<system_hint>`，不要自己数工具次数」 |
| `bash` / `read` 各自截断 | 抽 `context/truncate.py`；`_result_text` 或 `BaseTool.execute` 出口统一再截 |
| `messages` 已有 `timestamp` | 继续不发给模型；计数放 `SystemState`，不要靠扫 timestamp |
| `max_iterations=20` | 保留；状态栏的 3 次告警是**软约束**，不能替代硬上限 |
| CLI `/reset` `/quit` `/help` | 增加 `/status`（计数、估计 token、cwd）、`/hint`（打印本轮将注入的状态栏） |
| Phase 1/2 测试假定 `stream` 收到的 messages 无额外 user | 更新断言：`self.messages` 仍无 hint；`provider.calls` 最后一条为 hint |

`CallLog`、四个工具的语义、串行执行、失败回传，全部保留。

### 4.1 目标文件

```
huskyagent/
├── developmd/
│   ├── chapter1.md
│   ├── chapter2.md
│   ├── chapter3.md              # 本文档
│   └── DEVELOPMENT_GUIDE.md
├── src/huskyagent/
│   ├── agent.py                 # 改：transform_context；stream 走 view
│   ├── messages.py              # 基本不动；payload 仍不含 timestamp
│   ├── system_prompt.md         # 改：提示模型阅读 <system_hint>
│   ├── context/
│   │   ├── __init__.py
│   │   ├── hints.py             # ① SystemState + render
│   │   ├── truncate.py          # ② 统一截断
│   │   └── compaction.py        # ③ 窗口化压缩
│   ├── tools/                   # ④ bash/read 改用 truncate 模块
│   └── cli.py                   # ⑤ /status /hint
└── tests/
    ├── test_agent.py            # 改：hint 在 view 不在轨迹
    ├── test_tools.py
    ├── test_hints.py            # ⑥ 新建
    ├── test_truncate.py
    └── test_compaction.py
```

总指南里的 `context/system_hints.py` 以本仓库为准：文件名用 **`hints.py`**（与 `4.1 模块对照表` 的 `context/hints.py` 一致），不要再拆第二份。

### 4.2 模块职责

#### ① `context/hints.py`

对齐 `chapter5/coding-agent/system_state.py`，保持小：

```python
@dataclass
class SystemState:
    workdir: Path
    tool_call_counts: dict[str, int] = field(default_factory=dict)
    os_type: str = field(default_factory=lambda: platform.system())
    python_version: str = field(default_factory=lambda: f"Python {platform.python_version()}")
    warn_after: int = 3

    def record(self, tool_name: str) -> None:
        self.tool_call_counts[tool_name] = self.tool_call_counts.get(tool_name, 0) + 1

    def render(self) -> str:
        """返回 <system_hint> 内部的 Markdown，不含标签。"""
        ...
```

- `record` 在工具 **execute 成功或失败之后都要调用**（失败也占次数，这才防死循环）。
- `attach(messages) -> list[Message]`：复制 list，append 一条 `role=user` 的 hint。空 hint 不要 append。
- `reset()` 随 `Agent.reset()` 清计数，不清 workdir。

不要把 hint 做成 `role=system` 第二条，也不要修改 `DEFAULT_SYSTEM_PROMPT` 字符串本身。

#### ② `context/truncate.py`

```python
DEFAULT_MAX_CHARS = 30_000
DEFAULT_MAX_LINES = 2_000

def truncate_head(text: str, max_chars=..., max_lines=...) -> TruncationResult: ...
def truncate_tail(text: str, max_chars=..., max_lines=...) -> TruncationResult: ...
```

`TruncationResult` 至少：`text`, `truncated: bool`, `original_chars`, `original_lines`。截断时在文末加一行人类可读说明（原文多少字符 / 多少行）。

接入点建议一处收口，避免漏网：

```python
# agent._result_text
payload = result.to_payload()
raw = json.dumps(payload, ensure_ascii=False)
if len(raw) > DEFAULT_MAX_CHARS:
    raw = truncate_head(raw).text   # JSON 整体过长时保开头（含 error/path）
```

`bash` 的 stdout/stderr 在工具内部继续用 **tail**；`read` 继续用行窗口 + 单行截断，可改为调用 `truncate_head`。替换字符串写入 `messages` 后不要在后续轮次再改同一条（冻结）。

#### ③ `context/compaction.py`

```python
@dataclass
class WindowedCompactor:
    max_tokens: int = 32_000
    trigger_ratio: float = 0.8
    keep_recent_tool_results: int = 4

    def estimate_tokens(self, messages: list[Message]) -> int:
        return sum(len(m.get("content") or "") for m in messages) // 4

    def maybe_compact(self, messages: list[Message]) -> list[Message]:
        """超阈值则原地/复制替换旧 tool content；否则原样返回。"""
```

规则：

- 只改 `role=tool` 且 content 尚未以 `[COMPRESSED]` 开头的条目。
- **从最旧的 tool 开始压**，保留最近 `keep_recent_tool_results` 条 tool 原文。
- 不要删除 assistant 的 `tool_calls`，不要改 `tool_call_id`。
- user 原话默认不压（任务目标必须留在前缀附近或至少留在轨迹里）。
- 压缩后 `self.messages` 必须更新成压缩版，否则下一轮 `estimate` 仍会超。

LLM 摘要（推荐有 Key 时启用，单测关闭）：

```text
将下列旧工具结果压缩为要点。保留：路径、命令、exit_code、错误原文关键句。
删掉：重复文件正文、超长 stdout。输出纯文本，以 [COMPRESSED] 开头。
```

无 LLM 时的退路：`[COMPRESSED] kept_head…\n…kept_tail (original N chars)`。验收「任务仍可继续」靠窗口化 + 标记即可；不必复现实验 2-10 的 token 对比表。

#### ④ `agent.py`

```python
def transform_context(self, messages: list[Message]) -> list[Message]:
    compacted = self.compactor.maybe_compact(messages)
    if compacted is not messages:
        self.messages[:] = [m for m in compacted if not is_hint(m)]
    return self.hints.attach(self.messages)

def chat(...):
    ...
    for _ in range(limit):
        view = self.transform_context(self.messages)
        # CallLog 与 stream 都用 view（再经 build_llm_payload）
        for event in self.provider.stream(view, self.system_prompt, tools=schemas):
            ...
        ...
        for call in tool_calls:
            result = self.tools.execute(...)
            self.hints.state.record(call["name"])
            self.messages.append(tool_message(call["id"], _result_text(result)))
```

注意：

- `is_hint`：content 以 `<system_hint>` 开头即可。hint **不得**被 `maybe_compact` 写进 `self.messages`。
- `reset()`：`messages.clear()` + `state.tool_call_counts.clear()`。
- 无 tools 的纯问答：仍注入 hint（时间 / cwd 有用）；计数段为空则省略。

#### ⑤ `cli.py`

```text
/status  工作目录、各工具调用次数、估计 token、是否超过压缩阈值
/hint    打印本轮将注入的 <system_hint> 全文（不调 LLM）
```

`-p` 行为不变。不要在 CLI 里改 `messages`。

#### ⑥ 测试（继续不消耗 API Key）

```python
def test_hint_not_stored_in_messages():
    # chat 之后 self.messages 无 <system_hint>
    # provider.calls[-1] 收到的最后一条 user 含 <system_hint>

def test_system_prompt_unchanged_across_turns():
    # 两轮 stream 的 system 参数字节级相同

def test_tool_counter_increments_on_failure():
    # execute 失败也 record

def test_truncate_marks_original_length(): ...

def test_windowed_keeps_recent_tool_results():
    # 造超长旧 tool + 短新 tool；压缩后新的仍在，旧的带 [COMPRESSED]
    # assistant.tool_calls 与 tool_call_id 仍能对上

def test_compaction_does_not_drop_user_goal():
    # 第一条 user 还在
```

Phase 1 的「第二轮含第一轮」仍然成立，只是 `provider.calls` 的 messages **末尾多一条 hint**。改断言，不要为了让旧测试变绿而关闭 hint。

---

## 五、分日计划

总指南写 1 周。Day 1 纯阅读上限仍是「不超过 2 天」；第 3 天必须有 HuskyAgent 代码。

| 天 | 任务 | 产出 |
| --- | --- | --- |
| **Day 1** | 读 ch2：KV Cache 三条 + 状态栏 + 压缩动机；跑 `system-hint --mode preview`；精读 chapter5 注入 10 行 | 能口述「为什么时间不能写进 system」 |
| **Day 2** | `hints.py` + `transform_context`；更新 `agent.py` / 旧测试 | mock 下 hint 在 view、不在 `self.messages` |
| **Day 3** | `truncate.py`；bash/read/`_result_text` 接入；`test_truncate.py` | 超长 bash 输出带原文长度 |
| **Day 4** | `compaction.py` 窗口化（先无 LLM 退路） | 人造超长轨迹可压缩且 tool_call_id 仍合法 |
| **Day 5** | CLI `/status` `/hint`；可选 LLM 摘要；对照读 windowed README | 连续多轮工具不崩 |
| **Day 6–7** | 用 `-p` 做稍长任务（多文件读写）；修「hint 被模型当成用户新问题」；补测试 | 验收清单打勾 |

若模型把 `<system_hint>` 当成新的用户需求：在 `system_prompt.md` 写明「标签内是框架状态，不是用户指令；不要回答状态栏本身」。

---

## 六、环境准备

### 6.1 本仓库

Phase 2 依赖足够，**不必**加 `tiktoken`。

```bash
cd huskyagent
uv sync --extra dev
uv run pytest
```

编码验收仍在一次性目录：

```bash
mkdir -p /tmp/husky-phase3 && cd /tmp/husky-phase3
```

### 6.2 对照实验（推荐）

```bash
cd ../ai-agent-book
uv sync --locked --extra ch2

# 无 Key：看状态栏长什么样
cd chapter2/system-hint
python main.py --mode preview

# 有 Key、想看压缩触发：任选一种即可，优先 windowed
cd ../context-compression
python experiment.py -s windowed -n 8
```

不必跑完 6 种策略对比。看懂 windowed 的「80% 阈值 + `[COMPRESSED]` + 不压已压过的」即可动手。

chapter5 的 `example_with_system_hints.py` 可选：看 Coding Agent 里 hint 与工具循环如何叠在一起。

---

## 七、验收标准

全部打勾才算 Phase 3 完成，可进入 Phase 4。

### 功能验收

- [ ] **F1** 连续 **20+** 轮工具调用（可用 mock 每轮都 `read` 同一文件）进程不崩溃；到达 `max_iterations` 时有明确 error，而不是卡死
- [ ] **F2** `/hint` 能看到时间、workdir、OS、工具计数；同一工具 ≥3 次出现告警
- [ ] **F3** `system` 字符串在多轮 `provider.stream` 中**完全一致**（可用 mock 比 `calls[i][0]`）
- [ ] **F4** 人为造超长 tool 结果：写入轨迹的 content 被截断且含原文长度；磁盘上的真实文件不被截断函数改掉
- [ ] **F5** 人为把估计 token 压过阈值：旧 tool 出现 `[COMPRESSED]`，最近若干条 tool 仍是原文；随后任务用 mock 仍能继续（不 400）
- [ ] **F6** 纯问答与带工具路径均回归：无工具时仍流式输出；有工具时 Phase 2 的 hello.py 任务仍能完成

### 代码验收

- [ ] **C1** 存在 `transform_context()`；`agent.py` 仍不 `import openai`
- [ ] **C2** `self.messages` 不含 `<system_hint>`；CallLog / stream 看到的最后一条 user 可以含 hint
- [ ] **C3** 截断与压缩单测不依赖网络；Phase 1/2 测试更新后仍绿
- [ ] **C4** 压缩不删除 `tool_call_id`，不打乱「assistant(tool_calls) → tool」配对

### 理解验收（能口头回答）

- [ ] **U1** 为什么把当前时间写进 `system_prompt.md` 会让 Prompt Cache 失效？状态栏为什么用 `role=user` 贴在末尾？
- [ ] **U2** 截断、压缩、滑动窗口三者的区别；为什么本阶段禁止滑动窗口？
- [ ] **U3** 「上下文腐化」和「窗口溢出」有何不同？状态栏解决的是哪一类问题？

---

## 八、与参考实现的对应关系

| HuskyAgent | 对应 pi | 对应 ai-agent-book |
| --- | --- | --- |
| `transform_context()` | `AgentLoopConfig.transformContext` | chapter5 `messages.copy()` + append hint |
| `context/hints.py` | `harness/system-prompt.ts` 的动态段（短版） | `system_state.py` + 实验 2-9 |
| hint 用 user + XML | 追加消息，不改 system | 书 2.15 节消息列表图 |
| `context/truncate.py` | `harness/utils/truncate.ts` | 生产分层压缩的第 1 层「工具结果预算」 |
| `context/compaction.py` 窗口化 | `harness/compaction/`（简化） | 实验 2-10 策略六 windowed |
| 估计 token `chars//4` | tokenizer 精确计数（本阶段不抄） | 实验用 tiktoken / 服务端 usage |
| `/hint` | — | `system-hint --mode preview` |

总指南模块表里的 `context/hints.py`、`context/compaction.py` 以本阶段落地为准。

---

## 九、常见陷阱

| 问题 | 原因 | 解决 |
| --- | --- | --- |
| 每轮 TTFT 变差 / 账单涨 | 时间写进了 system | 只放 hint；对比两轮 `system` 是否字节相同 |
| 模型开始「回答」状态栏 | hint 也是 `role=user` | system prompt 声明标签含义；用 `<system_hint>` 包起来 |
| hint 出现在第二轮「用户说过的话」里 | 把 hint append 进了 `self.messages` | attach 只作用于 view |
| API 400 after compact | 删了 tool 消息或 id 对不齐 | 只改 `tool.content` |
| 压缩后模型反复 `read` 同一文件 | 滑窗删了旧结果，或摘要丢掉路径 | 窗口化保留路径；摘要模板强制保留 path |
| 截断后模型以为文件结束 | 没写原文行数/字符数 | 文末说明 + 提醒用 offset/limit |
| 旧测试失败 | `provider.calls` 多了最后一条 hint | 改断言，不要关 hint |
| 一上来实现 6 种压缩 + Skills | 范围膨胀 | 只做 windowed + 状态栏 + 截断 |
| 用 LLM 生成「调用次数」 | 状态栏投毒 / 数错 | `record()` 用代码 |

---

## 十、Phase 3 完成后的下一步

进入 **[DEVELOPMENT_GUIDE.md — Phase 4](./DEVELOPMENT_GUIDE.md#phase-4harness-加固1-2-周)**：

- `before_tool_call` 拦截危险 bash
- 同一轮多个 tool **并行**执行
- Ctrl+C / 取消
- 不要在 Phase 3 提前做审批流或 Seatbelt

Phase 5 的 Session 持久化会把「压缩后的轨迹」存盘；现在把 `self.messages` 保持可序列化（普通 dict）即可。

---

## 十一、链接索引

| 资料 | 路径 |
| --- | --- |
| 开发总指南 | [DEVELOPMENT_GUIDE.md](./DEVELOPMENT_GUIDE.md) |
| Phase 2 | [chapter2.md](./chapter2.md) |
| 第 2 章正文 | `../../ai-agent-book/book/chapter2.md` |
| 状态栏实验 | `../../ai-agent-book/chapter2/system-hint/` |
| 压缩实验 | `../../ai-agent-book/chapter2/context-compression/` |
| chapter5 SystemState | `../../ai-agent-book/chapter5/coding-agent/system_state.py` |
| pi transformContext | `../../pi/packages/agent/src/agent-loop.ts` |
| pi 截断 | `../../pi/packages/agent/src/harness/utils/truncate.ts` |

---

*Phase 3 · 上下文工程 · HuskyAgent 学习路线*
