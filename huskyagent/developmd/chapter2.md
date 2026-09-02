# Phase 2：工具系统 + 第一个 Coding Agent

← [返回开发总指南](./DEVELOPMENT_GUIDE.md) · [Phase 1](./chapter1.md) 已完成 · 预计 **1–2 周**

---

## 一、本阶段要做什么

Phase 1 已经跑通 **Harness 的对话骨架**：多轮 `messages`、流式输出、OpenAI 兼容 Provider、mock 测试。`ChatAgent.chat()` 每轮只调一次 LLM，遇到「模型要动手」时只能用文字描述，不能真正读文件、写文件、跑命令。

Phase 2 的目标是：**接上 ReAct 的 `else` 分支，让 Agent 能用 4 个工具完成简单编码任务**。

```
用户输入
  → 追加到 messages
  → while 未结束：
        调用 LLM（带 tools schema，流式）
        若无 tool_calls → 输出最终回复，结束
        若有 tool_calls → 逐个执行 → 把 tool_result 写回 messages → 再调 LLM
```

用 ai-agent-book 的术语：Phase 1 落地了 **LLM + 上下文**；Phase 2 补上 **工具**，Agent 公式才完整。

| 组件 | Phase 1 已有 | Phase 2 要实现 | Phase 2 暂不实现 |
| --- | --- | --- | --- |
| **LLM** | 流式 `text_delta` / `done` / `error` | 流式拼出 `tool_calls`；请求里带 `tools` | thinking/reasoning、多模型策略切换 |
| **上下文** | `system_prompt` + user/assistant 轨迹 | 轨迹增加 assistant.`tool_calls` + `role=tool` | RAG、压缩、System Hint（Phase 3） |
| **工具** | — | `read` / `write` / `edit` / `bash` | grep/glob、MCP、并行、审批（Phase 4/6） |
| **Harness** | 单次 LLM 调用、CLI、CallLog | `while` 循环、`max_iterations`、错误回传 | 沙箱、`before_tool_call`、持久 session |

### 为什么现在才加工具？

1. **循环已经可测**：Phase 1 的 mock Provider 和 messages 顺序测过了；Phase 2 只在同一骨架上加分支。
2. **对齐书中 ReAct**：`if decision has no tool call: return` 的另一侧，就是本阶段。
3. **先 4 个工具，不抄 16 个**：`chapter5/coding-agent/` 有完整工具套件，本阶段只取 Coding 最小集（读、写、改、跑）。

---

## 二、核心概念（必读）

### 2.1 Phase 1 循环 vs Phase 2 循环

Phase 1（当前代码）等价于：

```python
def chat(user_input):
    messages.append(user)
    decision = Model(system + messages)   # 一次
    messages.append(assistant)
    return decision.content               # 一定没有 tool_calls
```

Phase 2 接到 `else`：

```python
def chat(user_input):
    messages.append(user)
    for _ in range(max_iterations):
        decision = Model(system + messages, tools=schemas)
        messages.append(decision)          # 可能带 tool_calls
        if not decision.tool_calls:
            return decision.content        # 最终回复
        for call in decision.tool_calls:   # Phase 2：串行
            result = execute(call)         # 失败也要变成文本回传
            messages.append(tool_result(call.id, result))
    # 超过上限：停止，不要死循环
```

pi 的 `runAgentLoop` 内层 `while`、chapter5 `CodingAgent.run()` 的 `for iteration in range(max_iterations)`，都是这条结构。Phase 4 才会把「逐个 execute」改成并行。

### 2.2 工具不是函数，是给模型看的 ACI

书第 4 章把工具设计叫 **ACI**（Agent-Computer Interface）：接口要对 **模型** 友好，不是对底层 API 一一封装。

本阶段记住三条就够：

1. **专用工具优于「全用 bash」**（对本阶段）：`read`/`edit` 用 Python 实现，能返回行号、精确报错；不要让模型用 `cat`/`sed` 代替它们。
2. **描述写清「何时用 / 不能做什么」**：例如 `edit` 必须先 `read`；`old_string` 不唯一就失败。
3. **失败要诚实**：`success=False` 或 `content` 里带 error 原文。不要把异常吞掉再返回「OK」。

MCP、Skill、工具分层发现——本阶段不实现，读第 4 章时跳过「工具太多怎么办」之后即可。

### 2.3 轨迹里要多两种结构

Phase 1 的 payload 只有 `system` + `user` + `assistant(content)`。模型一旦调用工具，OpenAI 兼容协议要求：

```text
assistant:
  content: "我先读文件"
  tool_calls: [
    { id: "call_1", type: "function", function: { name: "read", arguments: "{\"path\": \"hello.py\"}" } }
  ]

tool:
  tool_call_id: "call_1"
  content: "{\"content\": \"print('hi')\\n\", ...}"   ← 执行结果，模型下一轮才能「看见」
```

**关键约束**：每条 `tool` 必须对应上一条 assistant 里某个 `tool_call.id`。缺 id、顺序错乱、或只发了 tool 没发带 `tool_calls` 的 assistant，兼容 API 会直接 400。

内部轨迹（`self.messages`）可以比发给模型的 payload 多字段（Phase 1 已有 `timestamp`）；`build_llm_payload` 要扩展，能输出 `tool_calls` / `role=tool`。

### 2.4 流式 tool_call 是碎片，不是一次 JSON

Phase 1 只处理了 `delta.content`。带工具时，SDK 还会在后续 chunk 里给出：

```text
chunk:  tool_calls[0].id = "call_abc"
chunk:  tool_calls[0].function.name = "read"
chunk:  tool_calls[0].function.arguments = "{\"pa"
chunk:  tool_calls[0].function.arguments = "th\": \"a.py\"}"
```

必须按 `index` **拼完整**再 `json.loads`。拼错或过早 `loads` 是 Phase 2 最常见的坑。对照：`chapter5/coding-agent/agent.py` 的 `_run_openai_iteration`（约 340–354 行）。

流还没结束时不要执行工具；`done`（或等价的一轮 stream 结束）之后再 execute。

### 2.5 三层阅读法

| 层级 | Phase 2 关注 | 暂时跳过 |
| --- | --- | --- |
| **Starter** | `quickstart.py` 在干什么、4 个工具的 name/参数 | 16 个工具全貌、彩色 CLI |
| **Builder** | `CodingAgent.run()` 的 iteration 循环；`tools/base.py`；pi「With Tool Calls」事件序列 | 持久 shell session、图片/PDF Read |
| **Maintainer** | mock 工具与 mock Provider 单测；失败回传 | Anthropic 与 OpenAI 双格式转换细节 |

---

## 三、参考阅读清单

按顺序阅读，**每份不超过半天**。Phase 1 已读过的 chapter1 / agent-loop 前 150 行不必重读全文，只补工具分支。

| 顺序 | 资料 | 路径 | 重点看什么 |
| --- | --- | --- | --- |
| 1 | 第 4 章正文（前半） | `ai-agent-book/book/chapter4.md` | 工具分类、ACI 三条原则（约到「工具描述的艺术」） |
| 2 | 第 5 章正文（Coding 流程） | `ai-agent-book/book/chapter5.md` | 「Coding Agent 的整体流程」「Harness 工程实践」 |
| 3 | Python 参考实现 | `ai-agent-book/chapter5/coding-agent/agent.py` | `run()` + `_run_openai_iteration`（工具拼装与执行） |
| 4 | 工具基类 | `chapter5/coding-agent/tools/base.py` | `ToolResult`、异常变成 `success=False` |
| 5 | pi 事件序列 | `pi/packages/agent/README.md` | 小节 **With Tool Calls** |
| 6 | pi 循环工具分支 | `pi/packages/agent/src/agent-loop.ts` | `runLoop` 里 `toolCalls` → `executeToolCalls` → 写回 messages |

**可选深入**（有余力再做）：

- `chapter5/coding-agent/tools/read_tool.py`、`write_tool.py`、`edit_tool.py`、`bash_tool.py` — 实现细节，抄语义不抄 16 工具
- `pi/packages/agent/src/harness/tools/read.ts` — 截断与路径解析（完整截断留 Phase 3）
- `chapter5/coding-agent/system-prompt.md` — 语气与「先读再改」约定；**不要整份复制**，HuskyAgent 写一份短的

**本阶段不要读 / 不要实现**：

- `system_state.py` 的 System Hint、工具调用告警（Phase 3）
- `sandbox_evaluator.py`、codex 沙箱与 Approvals（Phase 4）
- Grep/Glob/TodoWrite/Task/WebFetch（Phase 6）
- 并行 `toolExecution: "parallel"`、`beforeToolCall`（Phase 4）
- 持久 bash session / 后台 job（chapter5 有，本阶段用一次性 `subprocess` 即可）

---

## 四、HuskyAgent 要实现什么

### 4.0 从当前代码改什么

以 Phase 1 现状为起点，**不要重写对话骨架**：

| 现有 | Phase 2 变更 |
| --- | --- |
| `ChatAgent.chat()` 一次 `provider.stream()` | 外包 `while`；有 `tool_calls` 则执行再调 |
| `StreamEvent.type`：`text_delta` / `done` / `error` | 增加工具事件（见 ④） |
| `LLMProvider.stream(messages, system)` | 增加 `tools: list \| None` |
| `Message` = user \| assistant | 增加 `tool`；assistant 可带 `tool_calls` |
| `build_llm_payload` 只发 role/content | 能序列化 `tool_calls` 与 `role=tool` |
| `DEFAULT_SYSTEM_PROMPT` 写死「暂不调用工具」 | 改为加载 `system_prompt.md` |
| CLI 只打印 `text_delta` | 打印工具名与简短结果；`-p` 已存在，沿用 |
| 类名 `ChatAgent` | **改名为 `Agent`**（chapter1 已预告）；保留 `ChatAgent = Agent` 别名以免旧测试一次全炸，或同步改测试 |

`CallLog`、`timestamp`、交互 `/reset` `/quit` 保留。

### 4.1 目标文件

Phase 2 结束时，在 Phase 1 结构上增加：

```
huskyagent/
├── developmd/
│   ├── chapter1.md
│   ├── chapter2.md              # 本文档
│   └── DEVELOPMENT_GUIDE.md
├── src/huskyagent/
│   ├── agent.py                 # ④ 改：while + 执行工具
│   ├── messages.py              # ① 改：tool 消息
│   ├── system_prompt.md         # ⑦ 新建：短 system prompt
│   ├── providers/
│   │   ├── base.py              # ② 改：tools + 新事件
│   │   └── openai_compat.py     # ③ 改：stream 传 tools，拼 tool_calls
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── base.py              # ⑤ BaseTool + ToolResult
│   │   ├── registry.py          # ⑤ 名字 → 实例
│   │   ├── read.py
│   │   ├── write.py
│   │   ├── edit.py
│   │   └── bash.py
│   └── cli.py                   # ⑥ 改：打印工具事件
└── tests/
    ├── test_agent.py            # 扩展：工具循环顺序
    ├── test_tools.py            # ⑧ 工具单测（临时目录，不碰真实仓库）
    └── test_provider_tools.py   # 可选：拼 tool_calls 碎片
```

### 4.2 模块职责

#### ① `messages.py`

在现有 TypedDict 上扩展，不要丢掉 `timestamp`：

```python
class AssistantMessage(TypedDict, total=False):
    role: Literal["assistant"]
    content: str
    timestamp: str
    tool_calls: list[ToolCall]   # 可选；无工具时省略或 []

class ToolMessage(TypedDict):
    role: Literal["tool"]
    tool_call_id: str
    content: str                 # 给模型看的字符串（建议 JSON）
    timestamp: str

class ToolCall(TypedDict):
    id: str
    name: str
    arguments: str               # 仍是 JSON 字符串，与 OpenAI 对齐
```

`build_llm_payload(system, messages)` 发给模型时：

- user / assistant.content / tool.content 照旧
- assistant 若有 `tool_calls`，转成 OpenAI 的 `type=function` 结构
- `timestamp` 仍然不发给模型

#### ② `providers/base.py`

```python
@dataclass(frozen=True)
class StreamEvent:
    type: Literal[
        "text_delta",
        "tool_call",              # 一轮 stream 结束、参数已拼好（可每条 tool 一次）
        "done",                   # 本轮 LLM 结束；content=文本；tool_calls=list
        "error",
    ]
    delta: str = ""
    content: str = ""
    error: str = ""
    tool_calls: tuple = ()        # done 时带上；或拆到 type=tool_call 的 payload
    # 若拆事件：增加 name / arguments / tool_call_id 字段亦可
```

`LLMProvider.stream` 增加 `tools`：

```python
def stream(
    self,
    messages: list[Message],
    system: str,
    tools: list[dict] | None = None,
) -> Iterator[StreamEvent]:
    ...
```

Agent 侧再 yield `tool_execution_start` / `tool_execution_complete`（执行层事件，不必由 Provider 产生）。

#### ③ `providers/openai_compat.py`

在现有 `create(..., stream=True)` 上：

1. `tools` 非空时传入 OpenAI 格式的 function list（由 registry 提供，Provider 不要 hardcode 四个名字）。
2. 循环 chunk：继续处理 `delta.content` → `text_delta`。
3. 按 `delta.tool_calls[].index` 累加 `id` / `name` / `arguments`。
4. 流结束：`yield done`，`content` 为全文，`tool_calls` 为拼好的列表。
5. 无 tools 时行为与 Phase 1 **完全一致**（回归：旧测试仍过）。

DeepSeek / OpenRouter / 百炼只要走 chat completions + tools 即可；若某模型不支持 tools，错误经现有 `error` 事件冒泡。

#### ④ `agent.py`

`ChatAgent` 改名为 `Agent`。核心差异：`chat()` 内 `while`，且 **Phase 2 串行执行**。

```python
class Agent:
    def __init__(self, provider, tools: ToolRegistry, system_prompt: str, ...):
        ...

    def chat(self, user_input: str, max_iterations: int = 20) -> Iterator[StreamEvent]:
        self.messages.append(user_message(user_input))
        schemas = self.tools.openai_schemas()

        for _ in range(max_iterations):
            full_content = ""
            tool_calls = []
            for event in self.provider.stream(self.messages, self.system_prompt, tools=schemas):
                if event.type == "text_delta":
                    full_content += event.delta
                elif event.type == "done":
                    full_content = event.content or full_content
                    tool_calls = list(event.tool_calls)
                yield event
            self.messages.append(assistant_message(full_content, tool_calls=tool_calls))
            if not tool_calls:
                return
            for call in tool_calls:
                yield StreamEvent(type="tool_execution_start", ...)  # 或专用字段
                result = self.tools.execute(call.name, parse_json(call.arguments))
                # result 失败也 append，不要 break 掉循环（让模型自己改）
                self.messages.append(tool_message(call.id, result_text(result)))
                yield StreamEvent(type="tool_execution_complete", ...)
        yield StreamEvent(type="error", error="max_iterations exceeded")
```

规则：

- 一次用户输入 = 一次 `chat()` = 可能多轮 LLM。CLI 不用自己写 while。
- JSON 解析失败：把错误字符串当 tool 结果回传，不要抛到 CLI 崩溃。
- 未知工具名：同样回传 error。
- `reset()` 仍只 `messages.clear()`。

#### ⑤ 四个工具 + registry

`tools/base.py` 对齐 chapter5，保持小：

```python
@dataclass
class ToolResult:
    success: bool
    data: dict
    error: str | None = None

class BaseTool(ABC):
    name: str
    description: str
    parameters: dict          # JSON Schema object

    def openai_schema(self) -> dict: ...
    def execute(self, params: dict) -> ToolResult:
        try:
            return ToolResult(success=True, data=self._execute_impl(params))
        except Exception as exc:
            return ToolResult(success=False, data={}, error=str(exc))
```

| 工具 | 参数（最小集） | 行为 | 不要做 |
| --- | --- | --- | --- |
| `read` | `path`，可选 `offset`/`limit`（行） | 文本 + 行号；文件不存在返回 error | 图片/PDF/notebook |
| `write` | `path`, `content` | 覆盖写入；自动建父目录 | 写完跑全量 linter 套件（可选语法检查即可） |
| `edit` | `path`, `old_string`, `new_string`，可选 `replace_all` | 精确替换；找不到 / 不唯一则 error | 正则替换 |
| `bash` | `command`，可选 `timeout_sec` | `subprocess.run`（cwd=工作目录）；返回 stdout/stderr/exit_code | 持久 session、后台 job、管道里的交互 |

工作目录：默认 `Path.cwd()`，构造 `Agent` 时可传入 `workdir`，所有相对路径相对它解析。测试用 `tmp_path`。

`bash` 输出建议先做 **硬上限**（例如 30_000 字符），完整截断策略仍属 Phase 3。

Registry：`get(name)` + `openai_schemas()` + `execute(name, params)`。Agent 不直接 import 四个工具类。

#### ⑥ `cli.py`

- `-p "创建 hello.py 并运行"` 必须能走完工具循环后退出（Phase 1 已有 `-p`）。
- 打印：`text_delta` 照旧；工具开始/结束各打一行（名字 + 成功/失败 + 结果摘要），避免把整份文件 dump 到终端。
- `/reset` `/quit` 不变。不要在 CLI 里执行工具或改 `messages`。

#### ⑦ `system_prompt.md`

自己写 **一页以内**，不要粘贴 Claude Code 长 prompt。至少包含：

- 你是 HuskyAgent，用工具改工作目录里的代码
- 改已有文件先 `read` 再 `edit`；新建才 `write`
- 用 `bash` 跑测试/脚本验证，**以命令退出码为准**，不要声称成功却没跑
- 工具报错时根据 error 调整，不要对用户假装成功
- 不要用 bash 的 `cat`/`sed` 代替 `read`/`edit`

`agent.py` 启动时读入该文件作为 `system_prompt`。

#### ⑧ 测试

继续 **不消耗 API Key**。建议：

```python
def test_tool_loop_appends_tool_messages():
    # mock Provider：第一轮 done+tool_calls(read)，第二轮 done 无工具
    # messages 角色顺序：user, assistant, tool, assistant

def test_tool_error_is_appended_not_raised():
    # execute 失败 → 仍有 role=tool，且 content 含 error；循环继续

def test_read_write_edit_roundtrip(tmp_path):
    # 真实工具，临时目录

def test_edit_fails_if_not_unique(tmp_path): ...

def test_max_iterations_stops():
    # mock 每轮都返回同一个 tool_call
```

Phase 1 的三条 messages 测试必须仍然通过（无 tools 的 mock 路径）。

---

## 五、分日计划

总指南写 1–2 周；可按下面压缩。Day 3 若循环已通，Day 4–5 可合并。

| 天 | 任务 | 产出 |
| --- | --- | --- |
| **Day 1** | 读 ch4 前半 + ch5「整体流程」；精读 `agent.py` 的 OpenAI iteration；跑 `chapter5/coding-agent/quickstart.py` 作对照（一次性 workspace） | 能口述「tool_calls 如何写回 messages」 |
| **Day 2** | 扩展 `messages.py`、`StreamEvent`、`openai_compat.py` 拼 `tool_calls` | 用真实 Key 打一次带 `tools` 的 stream，打印拼好的 name/arguments（可写临时脚本） |
| **Day 3** | `tools/base.py` + `registry.py` + `read.py` + `write.py` | `tmp_path` 单测通过 |
| **Day 4** | `edit.py` + `bash.py`；`Agent` 的 while 循环 | 程序化：mock 一轮 read + 一轮最终回复 |
| **Day 5** | `system_prompt.md` + CLI 打印工具事件 | `-p` 在空目录创建并运行脚本 |
| **Day 6–7** | 补测试；对照 quickstart 行为；修「模型不用工具 / 死循环 / 400 tool_call_id」 | 验收清单打勾 |

---

## 六、环境准备

### 6.1 本仓库

Phase 1 环境可继续用，**不必改依赖**（仍是 `openai` + `python-dotenv`）。

```bash
cd huskyagent
uv sync --extra dev
uv run pytest
```

工具会在工作目录写文件：验收和 `-p` 编码任务请在 **一次性目录** 里跑，避免改到 `huskyagent/` 源码。

```bash
mkdir -p /tmp/husky-phase2 && cd /tmp/husky-phase2
# 若用 uv run，指定项目路径，或先 cd huskyagent 再把任务路径写进 prompt
```

### 6.2 对照实验（推荐）

```bash
cd ../ai-agent-book
uv sync --locked --extra ch5
cd chapter5/coding-agent
# 配置该目录 .env 后
python quickstart.py
```

观察：模型如何 `Write` → `Bash` 验证；事件类型 `tool_call` / `tool_execution_complete` / `done`。HuskyAgent 对齐这条事件语义即可，不必对齐 16 个工具名。

---

## 七、验收标准

全部打勾才算 Phase 2 完成，可进入 Phase 3。

### 功能验收

- [ ] **F1** `uv run python -m huskyagent -p "创建 hello.py 并运行"`：工作目录出现文件，脚本被执行，终端能看到工具调用与最终说明
- [ ] **F2** 交互模式下一句任务仍会走工具循环；`/reset` 后上一轮文件操作不在模型记忆中（磁盘文件不会自动删）
- [ ] **F3** 流式文本仍逐块打印；工具调用有独立提示，不是等全部结束后才显示「调用了工具」
- [ ] **F4** 工具失败（读不存在的文件、`edit` 匹配失败、bash 非 0）时，错误进入 `role=tool`，模型有机会重试，进程不崩溃
- [ ] **F5** 无工具的纯问答与 Phase 1 行为一致（回归）

### 代码验收

- [ ] **C1** `agent.py` 仍不 `import openai`；不直接实例化四个工具类（走 registry）
- [ ] **C2** CLI 不执行工具、不改 `messages`
- [ ] **C3** 工具与循环的 mock/单测通过，不依赖网络；Phase 1 原测试仍绿
- [ ] **C4** 有 `max_iterations`，不会无限 `while`

### 理解验收（能口头回答）

- [ ] **U1** 画一条「user → assistant(tool_calls) → tool → assistant(final)」消息链，并说明 `tool_call_id` 为什么必须对上
- [ ] **U2** 为什么 `edit` 做成专用工具，而不是只留 `bash` + `sed`（ACI / 报错质量）
- [ ] **U3** Phase 2 的循环和完整 pi/codex 还差什么（并行、审批、压缩、沙箱）

---

## 八、与参考实现的对应关系

| HuskyAgent | 对应 pi | 对应 ai-agent-book |
| --- | --- | --- |
| `Agent.chat()` 的 while | `runLoop` 内层：stream → executeToolCalls → 写回 | `CodingAgent.run()` + `_run_openai_iteration` |
| `tools/base.py` | `AgentTool` + `execute()` | `tools/base.py` `BaseTool` / `ToolResult` |
| `tools/registry.py` | `context.tools` | `tool_registry.py`（本阶段只有 4 个） |
| `tools/read.py` 等 | `harness/tools/read.ts` 等 | `tools/read_tool.py` 等（精简参数） |
| `providers/` 拼 arguments | `packages/ai` 流式 tool call | `_run_openai_iteration` 的 `tool_calls_data[idx]` |
| 事件 `tool_execution_*` | README「With Tool Calls」 | `tool_call` / `tool_execution_complete` |
| `system_prompt.md` | `harness/system-prompt.ts`（短版） | `system-prompt.md`（短版） |

总指南里的 `providers/openai.py` 以当前仓库为准：继续用 **`openai_compat.py`**，不要新建第二套 Provider。

---

## 九、常见陷阱

| 问题 | 原因 | 解决 |
| --- | --- | --- |
| API 400：`tool` 消息 | 缺 `tool_call_id`，或 assistant 没带 `tool_calls` | payload 用同一套结构；`build_llm_payload` 写单测 |
| `json.loads` 失败 | 流式 arguments 没拼完就解析 | 仅在 stream 结束后解析 |
| 模型「说已经写了文件」但磁盘没有 | 没走 tool 循环 / 把计划当结果 | system prompt 强调必须调 `write`/`bash`；CLI 打印实际 tool 事件 |
| 第二轮 LLM 看不到工具结果 | 只 append 了 assistant，忘了 tool | 对照 2.1 伪代码：execute 后必须 `messages.append(tool)` |
| 无限调用同一工具 | 没有上限 / 错误被吞成成功 | `max_iterations`；`ToolResult.success=False` 带原文 |
| bash 当 read 用 | prompt 没禁止 | 在 `bash` description 和 system prompt 里写清 |
| 测试毁掉仓库 | 工具写了真实 cwd | 单测一律 `tmp_path`；手工验收用 `/tmp/...` |
| 一次做完沙箱和并行 | 范围膨胀 | 串行 + 无审批；Phase 4 再做 |
| 整份复制 chapter5 的 16 工具 | 读代码变成抄仓库 | 只实现表中 4 个；Grep/Glob 留 Phase 6 |

---

## 十、Phase 2 完成后的下一步

进入 **[chapter3.md](./chapter3.md)**（总指南摘要见 [Phase 3](./DEVELOPMENT_GUIDE.md#phase-3上下文工程1-周)）：

- `context/hints.py`：时间、工作目录、工具调用计数（注入末尾，不改 system）
- `context/compaction.py`：窗口化压缩旧 tool 结果
- `context/truncate.py`：统一工具输出截断（对齐 pi `truncate.ts`）
- **不要**在 Phase 2 提前做这些；先让 4 个工具 + while 稳定

---

## 十一、链接索引

| 资料 | 路径 |
| --- | --- |
| 开发总指南 | [DEVELOPMENT_GUIDE.md](./DEVELOPMENT_GUIDE.md) |
| Phase 1 | [chapter1.md](./chapter1.md) |
| Phase 3 | [chapter3.md](./chapter3.md) |
| 第 4 章 工具 | `../../ai-agent-book/book/chapter4.md` |
| 第 5 章 Coding Agent | `../../ai-agent-book/book/chapter5.md` |
| chapter5 实现 | `../../ai-agent-book/chapter5/coding-agent/` |
| quickstart | `../../ai-agent-book/chapter5/coding-agent/quickstart.py` |
| pi Agent 循环 | `../../pi/packages/agent/src/agent-loop.ts` |
| pi 工具事件 | `../../pi/packages/agent/README.md`（With Tool Calls） |

---

*Phase 2 · 工具系统 + 第一个 Coding Agent · HuskyAgent 学习路线*
