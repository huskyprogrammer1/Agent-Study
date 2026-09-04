# HuskyAgent 开发学习指南

> 目标：参考 `ai-agent-book` 的理论体系，对照 `codex` 与 `pi` 的开源实现，在 `huskyagent/` 目录下**从零**构建一个可运行的 Coding Agent。

---

## 一、核心理念

### 1.1 公式

| 层次 | 公式 | 含义 |
| --- | --- | --- |
| 入门 | **Agent = LLM + 上下文 + 工具** | 大脑 + 眼睛 + 手脚 |
| 生产 | **Agent = Model + Harness** | Harness = 上下文管理 + 工具接口 + 约束 + 验证 + 纠正 |

Demo 能跑和可靠产品的差距，主要在 **Harness**，不在模型本身。

### 1.2 最小 Agent 循环（ReAct）

```
用户输入
  → 组装上下文（system + history + tools）
  → 调用 LLM（流式）
  → 若输出 tool_call → 执行工具 → 把结果写回上下文
  → 重复，直到模型不再调用工具或达到上限
  → 返回最终回复
```

三个参考实现都遵循这条主线，差异在 Harness 的深度：

| 能力 | ai-agent-book | pi | codex |
| --- | --- | --- | --- |
| 核心循环 | `chapter5/coding-agent/agent.py` | `packages/agent/src/agent-loop.ts` | `codex-rs/core/` |
| LLM 抽象 | 各实验 provider adapter | `packages/ai/` | `codex-rs/codex-client/` |
| 工具注册 | `tool_registry.py` + `tools.json` | `AgentTool` + harness tools | core tools + MCP |
| 上下文压缩 | ch2 `context-compression` | `harness/compaction/` | thread-store / memories |
| 沙箱/权限 | ch5 sandbox_evaluator | 文档建议容器化 | `linux-sandbox` / Seatbelt |
| 协议/UI | CLI 为主 | TUI + RPC + SDK | app-server JSON-RPC |

---

## 二、参考代码地图

读代码时按 **Starter → Builder → Maintainer** 三层推进（见 `ai-agent-book/docs/zh-CN/LEARNING.md`）：

| 层级 | 关注点 | 暂时跳过 |
| --- | --- | --- |
| **Starter** | README、最小命令、验收条件 | 凭据、UI、provider 兼容层 |
| **Builder** | 入口函数、核心循环、消息 schema、工具 | 部署脚本、无关兼容层 |
| **Maintainer** | 测试、失败处理、证据/日志 | 第三方源码细节 |

### 2.1 ai-agent-book — 按章节学理论 + 跑实验

| 章 | 主题 | 首选实验 | 对应 HuskyAgent 阶段 |
| --- | --- | --- | --- |
| 1 | Agent 三要素、ReAct | `chapter1/context/` | Phase 1–2 |
| 2 | 上下文工程（**最关键**） | `chapter2/context-compression/` | Phase 3 |
| 3 | 记忆与 RAG | `chapter3/user-memory/` | Phase 6 |
| 4 | 工具与 MCP | `chapter4/execution-tools/` | Phase 4 |
| 5 | Coding Agent | `chapter5/coding-agent/` | Phase 2–5 |
| 6 | 多模态/异步 | `chapter6/live-audio/` | 后期扩展 |
| 7 | 评估 | `chapter7/tau2-bench-eval/` | Phase 7 |
| 8–10 | 后训练/进化/多 Agent | 各章 README | 进阶 |

**环境准备**（在 `ai-agent-book/` 根目录）：

```bash
uv sync --locked --extra ch1   # ch2 ~ ch10 替换 ch1
```

### 2.2 pi — 最清晰的 TypeScript Agent 分层

```
pi/
├── packages/ai/           # 多 Provider LLM API、流式 tool call
├── packages/agent/        # ★ 核心：Agent 类 + agentLoop
│   └── src/
│       ├── agent-loop.ts  # 循环逻辑（先读这个）
│       ├── agent.ts       # 状态、事件、steering/followUp
│       └── harness/       # Coding 专用：tools、session、compaction
└── packages/coding-agent/ # CLI、TUI、扩展系统
```

**必读文件（按顺序）**：

1. `packages/agent/README.md` — 事件流、工具定义
2. `packages/agent/src/agent-loop.ts` — `runAgentLoop` 主逻辑
3. `packages/agent/src/agent.ts` — `Agent` 类封装
4. `packages/agent/src/harness/tools/read.ts` — 工具实现范例
5. `packages/coding-agent/README.md` — CLI 模式、Session、Compaction

**pi 的设计要点**（值得借鉴）：

- `AgentMessage` vs `Message`：内部消息类型与 LLM 消息分离，`convertToLlm()` 在边界转换
- 事件驱动 UI：`agent_start` → `turn_start` → `message_*` → `tool_execution_*` → `agent_end`
- `beforeToolCall` / `afterToolCall` 钩子：权限门、结果改写
- `steer()` / `followUp()`：运行中打断与排队
- 包拆分：`pi-ai`（模型）+ `pi-agent-core`（循环）+ `coding-agent`（产品）

### 2.3 codex — 生产级 Harness 参考

```
codex/
├── codex-rs/
│   ├── core/              # ★ 业务逻辑：工具执行、沙箱、会话
│   ├── protocol/          # Thread / Turn / Item 类型定义
│   ├── app-server/        # JSON-RPC 协议（Thread → Turn → Item）
│   ├── codex-client/      # API 客户端
│   ├── linux-sandbox/     # Linux 沙箱
│   ├── apply-patch/       # 补丁应用
│   ├── file-search/       # 代码搜索
│   ├── thread-store/      # 会话持久化
│   └── tui/               # 终端 UI
└── sdk/typescript/        # 外部嵌入 SDK
```

**必读文件（按顺序）**：

1. `codex-rs/app-server/README.md` — Thread/Turn/Item 生命周期
2. `codex-rs/protocol/README.md` — 协议类型边界
3. `codex-rs/core/README.md` — 沙箱策略（macOS Seatbelt / Linux bubblewrap）
4. `sdk/typescript/src/codex.ts` — 外部 SDK 用法

**codex 的设计要点**（后期对标）：

- 三层原语：**Thread → Turn → Item**（比单纯 messages[] 更适合持久化与 UI）
- 审批流：危险操作需用户 approve（`Approvals` 章节）
- 沙箱策略：`SandboxPolicy` 按平台 enforcement
- MCP 集成：外部工具标准化接入
- 多 crate 拆分：协议与业务逻辑分离

---

## 三、HuskyAgent 分阶段开发路线

建议按 **8 个 Phase** 递进。每个 Phase 列出：学什么、读什么、写什么、怎么验收。

```
Phase 0  环境与工具链
Phase 1  最小 ReAct 循环（无工具）
Phase 2  工具系统 + 第一个 Coding Agent
Phase 3  上下文工程（流式、压缩、System Hint）
Phase 4  Harness 加固（权限、截断、并行工具）
Phase 5  会话持久化 + CLI/TUI
Phase 6  记忆 / RAG / MCP（可选）
Phase 7  评估与迭代
```

---

### Phase 0：环境与工具链（1–2 天）

**目标**：三套参考代码能跑起来，HuskyAgent 项目骨架就位。

**理论学习**：

- 读 `ai-agent-book/docs/zh-CN/LEARNING.md`
- 读 `ai-agent-book/book/chapter1.md` 前半（Agent 三要素、ReAct）

**动手**：

```bash
# 1. 确认 submodule 已初始化
git submodule update --init --recursive

# 2. ai-agent-book 第 1 章环境
cd ai-agent-book && uv sync --locked --extra ch1

# 3. pi 构建（可选，主要读源码）
cd pi && npm install --ignore-scripts && npm run build:offline

# 4. 创建 HuskyAgent 项目（推荐 Python 起步，与 book 实验一致）
cd huskyagent
mkdir -p src/huskyagent/{tools,providers} tests docs
```

**HuskyAgent 初始目录建议**：

```
huskyagent/
├── developmd/
│   ├── DEVELOPMENT_GUIDE.md  # 本文档
│   ├── chapter1.md
│   ├── chapter2.md
│   ├── chapter3.md
│   ├── chapter4.md
│   └── chapter5.md
├── README.md
├── pyproject.toml            # 或 package.json（若选 TypeScript）
├── .env.example
├── src/huskyagent/
│   ├── __init__.py
│   ├── agent.py              # 核心循环
│   ├── messages.py           # 消息类型
│   ├── tools/                # 工具实现
│   ├── providers/            # LLM 适配
│   └── cli.py                # 命令行入口
└── tests/
```

**验收**：

- [ ] `ai-agent-book/chapter1/context/` 能 `--list-tools` 或跑 interactive
- [ ] 读过 pi 的 `agent-loop.ts` 前 150 行
- [ ] HuskyAgent 目录结构已创建

---

### Phase 1：最小 ReAct 循环（3–5 天）

> 详细任务说明见 **[chapter1.md](./chapter1.md)**（分日计划、模块清单、验收标准）。

**目标**：实现「LLM 对话循环」，尚不接入工具。

**理论学习**：

- `ai-agent-book/book/chapter1.md` — ReAct 循环、编排模式
- `ai-agent-book/chapter1/context/` — 上下文消融实验 README

**对照阅读**：

| 概念 | ai-agent-book | pi |
| --- | --- | --- |
| 消息列表 | `agent.py` 的 `self.messages` | `AgentContext.messages` |
| 流式输出 | `CodingAgent.run()` yield events | `message_update` 事件 |
| Provider | anthropic / openai 分支 | `packages/ai` streamSimple |

**实现清单**（`huskyagent/src/huskyagent/`）：

1. `messages.py` — 定义 `UserMessage`、`AssistantMessage`（先用 dict 也可）
2. `providers/base.py` — `LLMProvider` 接口：`stream(messages) -> Iterator[Event]`
3. `providers/openai.py` — OpenAI 兼容 API（可接 OpenRouter / 百炼）
4. `agent.py` — 最简循环：

```python
while True:
    response = llm.complete(messages)
    messages.append(assistant_msg)
    if not response.has_tool_calls:
        break
```

5. `cli.py` — `python -m huskyagent.cli` 交互式对话

**参考**：先不要抄 codex 的复杂架构；pi 的 `agentLoop` 逻辑足够。

**验收**：

- [ ] 终端多轮对话，模型能记住上文
- [ ] 流式打印 assistant 回复
- [ ] 单元测试：mock provider 验证 messages 追加顺序

**实验对照**：跑 `chapter1/context/`，理解去掉 history 后 agent 行为如何退化。

---

### Phase 2：工具系统 + 第一个 Coding Agent（1–2 周）

> 详细任务说明见 **[chapter2.md](./chapter2.md)**（从 Phase 1 代码改什么、模块清单、分日计划、验收标准）。

**目标**：Agent 能读文件、写文件、执行 shell，完成简单编码任务。

**理论学习**：

- `ai-agent-book/book/chapter4.md` — 工具五类、设计原则
- `ai-agent-book/book/chapter5.md` — Coding Agent 循环

**对照阅读**：

| 模块 | ai-agent-book | pi | 你要写 |
| --- | --- | --- | --- |
| 工具 schema | `tools.json` | `AgentTool.parameters` (TypeBox) | `tools/schema.json` 或 Python dataclass |
| 工具注册 | `tool_registry.py` | `agent.state.tools` | `tools/registry.py` |
| 工具执行 | `tools/read_tool.py` 等 | `harness/tools/read.ts` | `tools/read.py`, `write.py`, `bash.py` |
| 主循环 | `CodingAgent.run()` | `agent-loop.ts` runAgentLoop | `agent.py` |

**推荐阅读顺序**：

1. `ai-agent-book/chapter5/coding-agent/agent.py` — **首选**，Python、注释全、与 HuskyAgent 同语言
2. `ai-agent-book/chapter5/coding-agent/tools/base.py` — 工具基类
3. `pi/packages/agent/src/harness/tools/read.ts` — 看 TypeScript 版如何截断输出
4. `pi/packages/agent/README.md` — 「With Tool Calls」事件序列

**实现清单**：

1. `tools/base.py` — `BaseTool`：`name`, `description`, `parameters`, `execute()`
2. 先实现 4 个工具：`read`, `write`, `edit`（search-replace）, `bash`
3. `agent.py` 扩展循环：

```
LLM 返回 tool_calls
  → 解析参数（JSON schema 校验）
  → 逐个/并行 execute
  → 构造 tool_result 消息追加到 messages
  → 继续下一轮 LLM
```

4. `system_prompt.md` — 参考 `chapter5/coding-agent/system-prompt.md`
5. `cli.py` 增加 `-p "任务"` 非交互模式

**验收**：

- [ ] `python -m huskyagent.cli -p "创建 hello.py 并运行"` 成功
- [ ] 工具失败时错误信息回传给模型（throw error，不要伪装成成功 content）
- [ ] 跑通 `chapter5/coding-agent/quickstart.py` 作对照

---

### Phase 3：上下文工程（1 周）

> 详细任务说明见 **[chapter3.md](./chapter3.md)**（从 Phase 2 代码改什么、KV Cache 约束、窗口化压缩、验收标准）。

**目标**：让 Agent 在长任务中保持稳定，这是**全书最关键**的一章。

**理论学习**：

- `ai-agent-book/book/chapter2.md` 全文
- 实验：`chapter2/context-compression/`

**对照阅读**：

| 技术 | ai-agent-book | pi | codex |
| --- | --- | --- | --- |
| System Hint | `system_state.py` 注入 | `harness/system-prompt.ts` | core system hints |
| 工具调用计数 | CodingAgent 3+ 告警 | — | — |
| 上下文压缩 | context-compression 实验 | `harness/compaction/` | thread-store / memories |
| KV Cache 友好 | ch2 正文 | 稳定 system prefix | — |

**实现清单**：

1. `context/system_hints.py` — 每次 LLM 调用前注入：
   - 当前时间、工作目录、OS
   - 工具调用统计（防死循环）
   - TODO 列表（可选，参考 `TodoWrite` 工具）
2. `context/compaction.py` — 简单策略：超过 N token 时摘要旧消息
3. `agent.py` 增加 `transform_context()` 钩子（命名对齐 pi）
4. 工具输出截断：单工具返回 max_chars（参考 pi `harness/utils/truncate.ts`）

**验收**：

- [ ] 连续 20+ 轮工具调用不崩溃
- [ ] 上下文超限时自动压缩，任务仍可继续
- [ ] 阅读 ch2 实验 README，任选一种压缩策略实现

---

### Phase 4：Harness 加固（1–2 周）

> 详细任务说明见 **[chapter4.md](./chapter4.md)**（从 Phase 3 代码改什么、钩子/并行/取消、验收标准）。

**目标**：从「能跑」到「敢用」——权限、并行、取消、错误恢复。

**理论学习**：

- `ai-agent-book/book/chapter5.md` — 沙箱、验证闭环
- `codex/codex-rs/core/README.md` — 沙箱策略

**对照阅读**：

| 能力 | pi | codex |
| --- | --- | --- |
| 工具前拦截 | `beforeToolCall` | Approvals API |
| 工具后处理 | `afterToolCall` | — |
| 并行执行 | `toolExecution: "parallel"` | `supports_parallel_tool_calls` |
| 取消 | `AbortSignal` + `agent.abort()` | turn cancel |
| 截断 | truncate utils | `utils/output-truncation` |

**实现清单**：

1. `agent.py` — `before_tool_call` 钩子：bash 命令黑名单/确认
2. 并行工具执行（默认 parallel，参考 pi `agent-loop.ts`）
3. `AbortSignal` / Ctrl+C 优雅取消
4. `continue()` — 错误后从当前 context 重试（pi `agent.continue()`）
5. 基础沙箱：限制 bash 工作目录、禁止 `rm -rf /` 等（完整沙箱可参考 codex，后期再做）

**验收**：

- [ ] 危险命令被 `before_tool_call` 拦截
- [ ] 同一轮多个 read 并行执行
- [ ] Ctrl+C 中断后 session 状态一致
- [ ] 读 `codex-rs/app-server/README.md` 的 Approvals 章节，理解产品设计

---

### Phase 5：会话持久化 + CLI 打磨（1 周）

> 详细任务说明见 **[chapter5.md](./chapter5.md)**（从 Phase 4 代码改什么、JSONL 快照、Turn/Item 对照、验收标准）。

**目标**：跨会话恢复、分支、更好用的 CLI。

**对照阅读**：

| 能力 | pi | codex |
| --- | --- | --- |
| Session 存储 | `harness/session/jsonl/` | `thread-store/` |
| 分支 | Session branching | `thread/fork` |
| 事件协议 | AgentEvent 枚举 | Thread/Turn/Item |

**实现清单**：

1. `session/store.py` — JSONL 持久化 messages（参考 pi jsonl codec）
2. `session/manager.py` — 创建/恢复/列出 session
3. CLI 命令：`/reset`, `/status`, `/sessions`, `--session-id`
4. （可选）简单 TUI 或 rich 彩色输出

**HuskyAgent 协议建议**（简化版 codex）：

```
Session  → 一次完整对话
Turn     → 一轮 user 输入 + assistant 回复 + tool 执行
Item     → user_message | assistant_message | tool_call | tool_result
```

**验收**：

- [ ] 退出后 `--session-id xxx` 可恢复对话
- [ ] `/status` 显示工具调用次数、token 估算
- [ ] 对照 codex 的 Thread/Turn/Item，能口头解释各自职责

---

### Phase 6：扩展能力（可选，2+ 周）

按兴趣选做：

| 方向 | 学习来源 | HuskyAgent 模块 |
| --- | --- | --- |
| 搜索工具 | ch5 `grep_tool.py`, pi `harness/tools/`, codex `file-search/` | `tools/grep.py`, `tools/glob.py` |
| MCP | ch4 MCP 实验, codex MCP 集成 | `mcp/client.py` |
| 用户记忆 | ch3 `user-memory/` | `memory/store.py` |
| RAG | ch3 实验 | `rag/retriever.py` |
| 扩展系统 | pi Extensions/Skills | `extensions/loader.py` |

**pi 哲学**：核心保持最小，能力通过 Extension 扩展——值得 HuskyAgent 借鉴。

---

### Phase 7：评估与迭代（持续）

**目标**：用数据驱动改进，而非凭感觉调 prompt。

**理论学习**：

- `ai-agent-book/book/chapter7.md`
- 实验：`chapter7/tau2-bench-eval/`

**实现清单**：

1. 定义 5–10 个固定任务（写文件、修 bug、搜索代码）
2. 记录每次运行的：成功率、工具调用次数、总 token、耗时
3. 对比消融：去掉 system hint、去掉 compaction 后的差异
4. （进阶）LLM-as-Judge 评估回答质量

**验收**：

- [ ] 有 `benchmarks/tasks.json` 和运行脚本
- [ ] 至少完成一次前后对比实验并记录结果

---

## 四、架构演进建议

不要一开始复制 codex 的 50+ crate。推荐路径：

```
Phase 1–2   单文件 agent.py          ≈ chapter5/coding-agent
Phase 3–4   拆分 agent/tools/context  ≈ pi-agent-core
Phase 5+    加 session/protocol        ≈ codex protocol 简化版
Phase 6+    加 sandbox/mcp             ≈ codex core 子集
```

### 4.1 模块对照表（HuskyAgent 目标架构）

```
huskyagent/src/huskyagent/
├── agent.py              ← pi/agent-loop.ts + chapter5/agent.py
├── messages.py           ← pi/types.ts (AgentMessage)
├── events.py             ← pi AgentEvent 枚举
├── providers/
│   ├── base.py           ← pi/packages/ai
│   └── openai.py
├── tools/
│   ├── base.py           ← chapter5/tools/base.py
│   ├── registry.py       ← chapter5/tool_registry.py
│   ├── read.py           ← pi/harness/tools/read.ts
│   └── ...
├── context/
│   ├── hints.py          ← chapter5/system_state.py
│   └── compaction.py     ← pi/harness/compaction/
├── session/
│   └── store.py          ← pi/harness/session/ + codex/thread-store
├── sandbox/
│   └── policy.py         ← codex/core SandboxPolicy（简化）
└── cli.py                ← chapter5/main.py + pi/coding-agent CLI
```

### 4.2 语言选择

| 语言 | 优势 | 参考 |
| --- | --- | --- |
| **Python**（推荐起步） | 与 ai-agent-book 实验一致，迭代快 | chapter5/coding-agent |
| TypeScript | 与 pi 同生态，类型安全 | pi monorepo |
| Rust | 与 codex 同生态，性能/沙箱 | codex-rs |

建议：**Phase 1–5 用 Python**，核心稳定后可考虑 Rust 重写热点路径或 TS 重写 UI 层。

---

## 五、每周学习计划（示例）

| 周 | Phase | 理论 | 代码阅读 | HuskyAgent 产出 |
| --- | --- | --- | --- | --- |
| 1 | 0–1 | ch1 | pi agent-loop, ch1/context | 最小对话循环 |
| 2 | 2 | ch4–5 | ch5/coding-agent 全文 | read/write/bash 工具 |
| 3 | 2 | ch5 续 | pi tools/, ch5 tests | 完成 hello world 任务 |
| 4 | 3 | ch2 | ch2/context-compression, pi compaction | system hint + 压缩 |
| 5 | 4 | ch5 沙箱 | codex core README, pi hooks | 权限门 + 并行 |
| 6 | 5 | — | codex app-server, pi session | 会话持久化 |
| 7+ | 6–7 | ch3–4, ch7 | 自选 | MCP/评估 |

---

## 六、里程碑总验收

完成以下全部项，即可认为 HuskyAgent v0.1 达标：

- [ ] **M1** 终端多轮对话，流式输出
- [ ] **M2** 4+ 工具，完成「创建并运行 Python 脚本」任务
- [ ] **M3** System Hint + 工具输出截断 + 基础上下文压缩
- [ ] **M4** `before_tool_call` 拦截危险操作
- [ ] **M5** Session 持久化与恢复
- [ ] **M6** 5 个 benchmark 任务可自动运行并记录指标
- [ ] **M7** 能向他人解释：你的 Agent 与 pi/codex 在架构上的异同

---

## 七、常见问题

### Q1：应该先读 codex 还是 pi？

- **先 pi**：循环、事件、工具的定义最清晰，代码量小
- **先 chapter5/coding-agent**：若你选 Python，直接能跑能改
- **后 codex**：理解生产级沙箱、协议、审批后再读

### Q2：需要读完 ai-agent-book 全书吗？

- Phase 1–5：**ch1 + ch2 + ch4 + ch5** 必读
- ch3/ch6–10：做到对应 Phase 再读

### Q3：如何避免陷入「读代码」而不「写代码」？

每个 Phase 的规则：**不超过 2 天纯阅读，第 3 天必须提交 HuskyAgent 代码**。

### Q4：API Key 用什么？

- 开发期：OpenRouter / 百炼 / DeepSeek 任一即可
- 参考 `chapter5/coding-agent/PROVIDERS.md` 的多 provider 配置

---

## 八、链接索引

| 资源 | 路径 |
| --- | --- |
| Phase 1 专项 | [chapter1.md](./chapter1.md) |
| Phase 2 专项 | [chapter2.md](./chapter2.md) |
| Phase 3 专项 | [chapter3.md](./chapter3.md) |
| Phase 4 专项 | [chapter4.md](./chapter4.md) |
| Phase 5 专项 | [chapter5.md](./chapter5.md) |
| 学习建议 | `ai-agent-book/docs/zh-CN/LEARNING.md` |
| 第 1 章实验 | `ai-agent-book/chapter1/context/` |
| Coding Agent 参考实现 | `ai-agent-book/chapter5/coding-agent/` |
| pi Agent 循环 | `pi/packages/agent/src/agent-loop.ts` |
| pi Agent 文档 | `pi/packages/agent/README.md` |
| codex 协议 | `codex/codex-rs/app-server/README.md` |
| codex 核心 | `codex/codex-rs/core/` |

---

*最后更新：2026-09-04 · 随 HuskyAgent 开发进度可回改本文档*
