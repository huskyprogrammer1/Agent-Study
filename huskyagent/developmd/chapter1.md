# Phase 1：最小 ReAct 循环

← [返回开发总指南](./DEVELOPMENT_GUIDE.md) · 预计 **3–5 天**

---

## 一、本阶段要做什么

Phase 1 的目标是：**在 HuskyAgent 里实现一个「能对话、能记住上文、能流式输出」的最小 Agent**，但**暂不接入任何工具**。

这看起来不像一个完整的 Agent，却是后续一切的基础。ReAct 循环在 Phase 2 加入工具后才会完整；Phase 1 只实现它的「对话子集」：

```
用户输入 → 追加到 messages → 调用 LLM → 流式输出回复 → 追加到 messages → 等待下一轮
```

用 ai-agent-book 的术语说，你正在实现 **Harness 的最小骨架**：

| 组件 | Phase 1 实现什么 | Phase 1 暂不实现 |
| --- | --- | --- |
| **LLM（大脑）** | 调用一个 Provider，流式获取回复 | 多模型切换、thinking/reasoning |
| **上下文（眼睛）** | system prompt + 多轮 messages 历史 | 工具定义、RAG、压缩、System Hint |
| **工具（手脚）** | — | 全部留到 Phase 2 |
| **Harness** | 消息组装、循环控制、CLI 交互 | 沙箱、审批、并行工具 |

### 为什么从无工具开始？

1. **降低复杂度**：先搞清「messages 怎么流动、LLM 怎么调、流式怎么打」，再叠加工具执行。
2. **对齐 ReAct 骨架**：书中 ReAct 伪代码里，`if decision has no tool call: return` 这条分支，就是 Phase 1 要跑通的路径。
3. **可测试**：mock Provider 即可单测，不依赖文件系统或 shell。

---

## 二、核心概念（必读）

### 2.1 Agent = LLM + 上下文 + 工具

Phase 1 只落地前两项的前半段：

```
上下文 = system_prompt（静态） + messages[]（动态轨迹）
```

每次调用 LLM 时，发送的 payload 大致是：

```text
[
  { "role": "system",    "content": "你是 HuskyAgent..." },
  { "role": "user",      "content": "第一轮问题" },
  { "role": "assistant", "content": "第一轮回答" },
  { "role": "user",      "content": "第二轮问题" },   ← 模型能看到上文
]
```

**关键洞察**（来自 ai-agent-book 实验 1-1）：上下文决定 Agent 能看到什么；模型只能基于它看到的信息决策。Phase 1 的「多轮记忆」就是在维护这条轨迹。

### 2.2 ReAct 循环（Phase 1 子集）

完整 ReAct 是「想 → 做 → 看 → 想 → 做 → 看…」。Phase 1 只有：

```python
trajectory = []

def chat(user_input: str) -> str:
    trajectory.append({"role": "user", "content": user_input})

    context = system_prompt + trajectory
    decision = Model(context)          # 调用 LLM
    trajectory.append(decision)        # assistant 消息

    # Phase 1：decision 一定没有 tool_calls，直接返回
    return decision.content
```

完整版伪代码见 `ai-agent-book/book/chapter1.md` 的「ReAct 循环」一节；Phase 2 会在 `if decision has no tool call` 的 **else** 分支接上工具。

### 2.3 三层阅读法

读参考代码时按 ai-agent-book 的建议分层，避免陷入细节：

| 层级 | Phase 1 关注 | 暂时跳过 |
| --- | --- | --- |
| **Starter** | 项目 README、最小命令 | 凭据加载、UI 美化 |
| **Builder** | 入口函数、messages 列表、LLM 调用 | provider 兼容层、部署 |
| **Maintainer** | mock 测试、messages 顺序 | 第三方 SDK 源码 |

---

## 三、参考阅读清单

按顺序阅读，**每份不超过半天**：

| 顺序 | 资料 | 路径 | 重点看什么 |
| --- | --- | --- | --- |
| 1 | 第 1 章正文 | `ai-agent-book/book/chapter1.md` | 三要素、ReAct 伪代码、轨迹结构 |
| 2 | 学习建议 | `ai-agent-book/docs/zh-CN/LEARNING.md` | Starter/Builder 分层 |
| 3 | 上下文实验 README | `ai-agent-book/chapter1/context/README.md` | Code map、ContextMode 概念 |
| 4 | pi Agent 循环 | `pi/packages/agent/src/agent-loop.ts` | `runAgentLoop` 整体结构（先不看工具分支） |
| 5 | pi Agent 文档 | `pi/packages/agent/README.md` | `prompt()` 事件序列（无 tool 部分） |

**可选深入**（有余力再做）：

- `ai-agent-book/chapter1/context/agent.py` — 看 `messages` 如何组装、如何调用 OpenAI API
- `pi/packages/agent/src/agent.ts` — `Agent` 类如何封装 state 和 subscribe

**本阶段不要读**：

- codex 沙箱、app-server 协议（Phase 4–5 再读）
- chapter5/coding-agent 的工具实现（Phase 2 再读）

---

## 四、HuskyAgent 要实现什么

### 4.1 目标文件

Phase 1 结束时，`huskyagent/` 应有如下结构（可在此阶段创建）：

```
huskyagent/
├── developmd/
│   ├── chapter1.md             # 本文档
│   └── DEVELOPMENT_GUIDE.md
├── README.md
├── pyproject.toml
├── .env.example
├── src/huskyagent/
│   ├── __init__.py
│   ├── messages.py             # ① 消息类型
│   ├── providers/
│   │   ├── __init__.py
│   │   ├── base.py             # ② LLM 抽象接口
│   │   └── openai_compat.py    # ③ OpenAI 兼容实现
│   ├── agent.py                # ④ 最小对话循环
│   └── cli.py                  # ⑤ 命令行入口
└── tests/
    ├── __init__.py
    └── test_agent.py           # ⑥ mock 测试
```

### 4.2 模块职责

#### ① `messages.py`

定义消息结构。Phase 1 用 TypedDict 或 dataclass 即可：

```python
# 最小字段
UserMessage      = {"role": "user", "content": str}
AssistantMessage = {"role": "assistant", "content": str}
Message          = UserMessage | AssistantMessage
```

可选：加 `timestamp` 字段，为 Phase 3 的 System Hint 预留。

#### ② `providers/base.py`

抽象 LLM 接口，与具体厂商解耦：

```python
class LLMProvider(Protocol):
    def stream(
        self,
        messages: list[Message],
        system: str,
    ) -> Iterator[StreamEvent]:
        """yield StreamEvent(type='text_delta', delta='...') 或 type='done', content='...'"""
        ...
```

事件类型建议：

| 事件 | 含义 |
| --- | --- |
| `text_delta` | 流式文本片段 |
| `done` | 本轮回复结束，带完整 content |
| `error` | 调用失败 |

#### ③ `providers/openai_compat.py`

用 OpenAI SDK 调用兼容 API，支持：

- DeepSeek（`DEEPSEEK_API_KEY`，`base_url=https://api.deepseek.com`，默认模型 `deepseek-v4-flash`）
- 直连 OpenAI
- OpenRouter（`base_url` + `OPENROUTER_API_KEY`）
- 百炼 DashScope（`base_url=https://dashscope.aliyuncs.com/compatible-mode/v1`）

从环境变量读取：`DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY` 或 `OPENROUTER_API_KEY` 或 `DASHSCOPE_API_KEY`。

#### ④ `agent.py`

核心类 `ChatAgent`（名字随意，Phase 2 再改名 `Agent`）：

```python
class ChatAgent:
    def __init__(self, provider: LLMProvider, system_prompt: str):
        self.provider = provider
        self.system_prompt = system_prompt
        self.messages: list[Message] = []

    def chat(self, user_input: str) -> Iterator[StreamEvent]:
        self.messages.append({"role": "user", "content": user_input})
        full_content = ""
        for event in self.provider.stream(self.messages, self.system_prompt):
            if event.type == "text_delta":
                full_content += event.delta
            yield event
        self.messages.append({"role": "assistant", "content": full_content})

    def reset(self) -> None:
        self.messages.clear()
```

**注意**：Phase 1 的 `chat()` 只做一轮 LLM 调用；没有 `while` 工具循环。

#### ⑤ `cli.py`

最小交互 CLI：

```bash
# 交互模式
python -m huskyagent.cli

# 单次问答
python -m huskyagent.cli -p "你好，介绍一下你自己"

# 指定模型（可选）
python -m huskyagent.cli --model gpt-4o-mini
```

交互模式支持：

- 输入问题 → 流式打印回复
- `/reset` — 清空 messages
- `/quit` 或 `/exit` — 退出

#### ⑥ `tests/test_agent.py`

用 mock Provider 测核心逻辑，**不消耗 API Key**：

```python
def test_messages_append_order():
    # user → assistant → user → assistant 顺序正确

def test_reset_clears_history():
    # reset 后 messages 为空

def test_second_turn_includes_first_turn():
    # 第二轮请求时 messages 含第一轮内容
```

---

## 五、分日计划

| 天 | 任务 | 产出 |
| --- | --- | --- |
| **Day 1** | 读 chapter1 正文 + pi agent-loop 前 150 行；创建项目骨架、`pyproject.toml` | 目录结构、`uv`/`pip` 可安装 |
| **Day 2** | 实现 `messages.py`、`providers/base.py`、`providers/openai_compat.py` | 能单独脚本调通一次 LLM |
| **Day 3** | 实现 `agent.py` 的 `ChatAgent` | 程序化两轮对话，第二轮能引用第一轮 |
| **Day 4** | 实现 `cli.py` 流式交互 | 终端 `/reset`、`/quit` 可用 |
| **Day 5** | 写 mock 测试；跑 `chapter1/context/` 对照实验 | 测试通过；理解 history 消融 |

若 Day 3 已跑通，Day 4–5 可合并。

---

## 六、环境准备

### 6.1 Python 环境

```bash
cd huskyagent

# 推荐 uv
uv init  # 若尚未初始化
uv add openai python-dotenv

# 或 pip
pip install openai python-dotenv
```

### 6.2 API Key

复制并编辑 `.env.example` → `.env`：

```bash
# 任选其一
OPENAI_API_KEY=sk-...
# OPENROUTER_API_KEY=sk-or-...
# DASHSCOPE_API_KEY=sk-...

# 可选
DEFAULT_MODEL=gpt-4o-mini
# OPENAI_BASE_URL=https://openrouter.ai/api/v1
```

### 6.3 验证参考实验（可选但推荐）

```bash
cd ../ai-agent-book
uv sync --locked --extra ch1
cd chapter1/context
# 配置 .env 后
python main.py --mode interactive
```

观察：多轮对话时 agent 如何保留 history；读 README 里 `ContextMode.NO_HISTORY` 的含义，为 Phase 3 铺垫。

---

## 七、验收标准

全部打勾才算 Phase 1 完成，可进入 Phase 2：

### 功能验收

- [ ] **F1** 交互模式：终端输入多轮问题，模型能引用之前的对话内容
- [ ] **F2** 流式输出：回复逐字/逐块打印，不是等全部生成完才显示
- [ ] **F3** `/reset` 后模型不再记得之前的对话
- [ ] **F4** `-p "问题"` 非交互模式可用，适合脚本调用
- [ ] **F5** 至少支持一种 OpenAI 兼容 Provider（OpenAI / OpenRouter / 百炼 三选一即可）

### 代码验收

- [ ] **C1** `providers/base.py` 与具体 SDK 解耦，`agent.py` 不直接 import openai
- [ ] **C2** `messages` 只在 `ChatAgent` 内维护，CLI 不直接操作 messages 列表
- [ ] **C3** mock Provider 单元测试通过，不依赖网络

### 理解验收（能口头回答）

- [ ] **U1** 解释「静态前缀 vs 轨迹」；Phase 1 的 system prompt 和 messages 各属于哪一类
- [ ] **U2** 解释 Phase 1 与完整 ReAct 差在哪（缺 tool_calls 分支）
- [ ] **U3** 说明去掉 history 后 Agent 行为会如何变化（联系实验 1-1）

---

## 八、与参考实现的对应关系

| HuskyAgent 模块 | 对应 pi | 对应 ai-agent-book |
| --- | --- | --- |
| `messages.py` | `AgentMessage`（仅 user/assistant） | 轨迹中的 role/content |
| `agent.py` | `Agent.prompt()` 无 tool 路径 | ReAct 伪代码的 `return decision.answer` 分支 |
| `providers/` | `packages/ai` streamSimple | `chapter1/context/` 的 OpenAI client |
| `cli.py` | 简化版 interactive mode | — |
| 事件流 | `message_start/update/end` | `CodingAgent.run()` yield events（Phase 2 对齐） |

---

## 九、常见陷阱

| 问题 | 原因 | 解决 |
| --- | --- | --- |
| 第二轮对话模型「失忆」 | 调用 API 时只发了最新一条 user | 每次 stream 传入完整 `self.messages` |
| 流式不工作 | 用了 `client.chat.completions.create` 但未设 `stream=True` | 检查 SDK 流式 API |
| assistant 消息重复追加 | 流式过程中多次 append | 只在 `done` 时 append 一次完整 content |
| 过早引入工具 | 想一次做完 | Phase 1 严格禁止 tool_calls 处理，专注 messages 流动 |
| 直接抄 codex | 架构过重 | Phase 1 只看 pi + chapter1 |

---

## 十、Phase 1 完成后的下一步

Phase 1 完成后，进入 **[chapter2.md](./chapter2.md)**（总指南摘要见 [Phase 2](./DEVELOPMENT_GUIDE.md#phase-2工具系统--第一个-coding-agent1-2-周)）：

- 在 `agent.py` 加入 `while decision.has_tool_calls` 循环
- 实现 `tools/read.py`、`tools/write.py`、`tools/edit.py`、`tools/bash.py`
- 对照 `ai-agent-book/chapter5/coding-agent/` 的 `run()` / `_run_openai_iteration`，不要抄 16 个工具

---

## 十一、链接索引

| 资料 | 路径 |
| --- | --- |
| 开发总指南 | [DEVELOPMENT_GUIDE.md](./DEVELOPMENT_GUIDE.md) |
| Phase 2 | [chapter2.md](./chapter2.md) |
| ai-agent-book 第 1 章 | `../../ai-agent-book/book/chapter1.md` |
| 上下文消融实验 | `../../ai-agent-book/chapter1/context/` |
| pi Agent 循环 | `../../pi/packages/agent/src/agent-loop.ts` |
| pi Agent 文档 | `../../pi/packages/agent/README.md` |

---

*Phase 1 · 最小 ReAct 循环 · HuskyAgent 学习路线*
