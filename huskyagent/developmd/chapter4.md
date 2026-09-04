# Phase 4：Harness 加固

← [返回开发总指南](./DEVELOPMENT_GUIDE.md) · [Phase 3](./chapter3.md) 已完成 · 预计 **1–2 周**

---

## 一、本阶段要做什么

Phase 3 已经把 **Harness 的「眼睛」**装上了：`transform_context()` 在每次 LLM 调用前压缩旧 tool 结果、末尾贴 `<system_hint>`。Agent **能跑**长任务了。现在的缺口是 **「不做错事」**：

1. 模型可以 `read` / `write` **工作目录以外**的路径——`resolve_path()` 只做 `expanduser` + `resolve`，没有 jail。
2. `bash` 用 `shell=True` 跑任意命令，没有黑名单，也没有人确认。
3. 同一轮多个 `tool_calls` **串行**执行；模型一次发出两个 `read` 也要排队。
4. Ctrl+C 会直接撕掉循环：`assistant` 已带 `tool_calls`、部分 `role=tool` 缺失 → 下次请求 400，或轨迹半残。
5. LLM 流式报错后只能重新 `chat()` 再塞一条 user——没有「从当前轨迹接着跑」。

Phase 4 的目标是：**在不改 ReAct 骨架、不重写成 async Agent 的前提下，补上 Harness 的约束、取消与纠正。** 这是总指南里「Demo 能跑 → 敢用」的那一跳。

```
LLM 返回 tool_calls
  → 逐个 prepare（parse + before_tool_call）     # 串行，审批不能并行弹窗
  → 按批次 execute（默认 parallel）              # 只并行「已放行」的调用
  → 按 assistant 原始顺序追加 role=tool
  → 若 abort：未跑完的调用补一条 aborted 结果
  → 再调 LLM（或 continue() 从当前轨迹重试）
```

| 组件 | Phase 3 已有 | Phase 4 要实现 | Phase 4 暂不实现 |
| --- | --- | --- | --- |
| **LLM** | 流式 + 拼 `tool_calls` | 流式循环里能响应 abort；`continue()` 不再 append user | thinking 回传、steer / followUp 队列 |
| **上下文** | hint + 截断 + 窗口化压缩 | 取消后轨迹仍可序列化、`tool_call_id` 仍配对 | Session JSONL（Phase 5） |
| **工具** | 4 个工具串行；`bash` 30s timeout | 路径 jail；`bash` 可杀进程；并行 read | Grep/Glob、MCP（Phase 6） |
| **Harness** | `while` + `max_iterations` + CallLog | `before_tool_call` / `after_tool_call`、并行、Abort、`continue()`、基础策略 | Seatbelt / bubblewrap、Codex Approvals JSON-RPC、Sidecar LLM |

### 为什么现在才加固？

1. **先有手脚再加缰绳**：没有 tool 循环，权限门无处挂钩。
2. **对齐书的生产公式**：第 1 章 `Harness = 上下文 + 工具 + 约束 + 验证 + 纠正`。Phase 1–3 做了前两项；本阶段落地 **约束**（动作进不去）和 **纠正**（中断后续得上）。
3. **不要一上来抄 Codex**：`SandboxPolicy` + Seatbelt / bwrap 是操作系统 enforcement；HuskyAgent 先做 **应用层 jail + 钩子**。完整沙箱后期对标，不在本阶段。

---

## 二、核心概念（必读）

### 2.1 生产公式里还缺两块

第 1 章两个公式不是两套骨架：

| 入门 | 生产展开 |
| --- | --- |
| LLM | Model |
| 上下文 + 工具 | 上下文管理 + 工具接口 |
| （没有） | **约束** + **验证** + **纠正** |

Phase 3 管「模型看见什么」。Phase 4 管「模型决定之后，世界会不会真的被改掉」。

书里的护栏按 **被绕过的难度** 分三层，不是按请求先后：

| 层 | 管什么 | 本阶段落点 |
| --- | --- | --- |
| **上下文层** | 模型能看到什么 | Phase 3 已做；本阶段不改 hint / 压缩 |
| **执行层** | 模型能做什么 | `before_tool_call`、路径 jail、bash deny、Ctrl+C |
| **数据层** | 世界最终能被改成什么样 | **不做**（行级安全 / 受控 DB）。Coding Agent 的近似物是 OS 沙箱，留给后期 |

执行层的关键要求：复核必须在 **被注入的那个上下文之外**。所以默认策略是 **代码**（路径比较、正则 deny），不是再问一次同一个模型「这命令危险吗？」。

### 2.2 约束的是动作，不是结果

第 5 章写得很清楚：Agent 会走破坏性捷径——删库重建也能「修好」故障，编译错误把文件清空也能「通过」。验收指标管结果，管不住过程。

因此本阶段的门挂在 **execute 之前**：

```
危险动作 → before_tool_call 返回 block
        → 仍追加 role=tool（error=拦截原因）
        → 模型看见失败，自己改策略
        → 不要假装成功，也不要偷偷丢掉这条 tool_call
```

这和 Phase 2「失败要诚实」是同一条纪律，只是失败来源从「工具自己报错」变成「Harness 拒绝执行」。

第 4 章把「执行前拦一把」分成两档，本阶段 **只做第一档的简化版**：

| 机制 | 书 / 产品里是什么 | HuskyAgent Phase 4 |
| --- | --- | --- |
| **规则门** | 工作目录限制 + 禁止命令黑名单 | **要做**：`sandbox/policy.py` |
| **事前审批 / HITL** | 不可逆操作等人或第二模型签字 | **可选**：交互 CLI 对部分 bash 问 y/n；`-p` 默认拒绝 |
| **Sidecar** | 旁路轻量 LLM，只看 `{tool, command}` 结构化字段 | **读懂即可，不实现** |
| **Codex Approvals** | `item/commandExecution/requestApproval`，`accept` / `decline` / `acceptForSession` | **读 README，不抄协议** |

### 2.3 黑名单不够，但本阶段仍从黑名单起步

第 4 章和第 5 章都警告：`rm -rf` 被禁了，可以用 `$(echo rm) -rf /`、`find -exec rm`、`curl -o /etc/crontab` 绕过。生产级做法是 **语义解析**（理解哪个 flag 会吃掉下一个参数），Codex 则是 **OS 沙箱**（Seatbelt / bubblewrap 根本不让你写 `/`）。

HuskyAgent 本阶段的诚实立场：

1. **路径 jail 是硬约束**（`Path.resolve()` + `relative_to(workdir)`），不靠正则猜路径。
2. **bash deny 是软约束**，挡常见误操作和最笨的注入，**不宣称安全**。
3. 系统提示里写「不要用 bash 读/写文件」仍然只是上下文层，拦不住被注入后的模型。
4. 完整沙箱（进程看不到 workdir 以外、默认无网）对标 `codex-rs/core/README.md`，**后期再做**。

deny 列表保持短、可测、可改，例如：

- `rm -rf /`、`rm -rf /*`、`rm -fr /`
- `mkfs`、`dd if=` 指向块设备
- `:(){ :|:& };:`（fork bomb）
- `shutdown` / `reboot` / `halt`
- `curl | sh` / `wget | sh` 这类管道执行（简单子串即可）

不要追求「穷尽所有绕过」。单测锁住「这些字面量必须 block」；绕过样例写在注释里提醒自己：这就是为什么以后要上沙箱。

### 2.4 `before_tool_call` / `after_tool_call`（对齐 pi）

pi 的数据流（`agent-loop.ts` 的 `prepareToolCall` → `executePreparedToolCall` → `finalizeExecutedToolCall`）：

```
tool_execution_start
  → 校验参数
  → beforeToolCall({ toolCall, args, context })
        block? → 立即变成 error tool result，不 execute
  → tool.execute(...)
  → afterToolCall({ result, isError })   # 可改写 content / isError
  → tool_execution_end
  → 追加 toolResult（顺序 = assistant 发出的顺序）
```

HuskyAgent 对齐语义，不必抄 TypeScript 类型名：

```python
@dataclass
class BeforeToolCall:
    name: str
    tool_call_id: str
    arguments: dict          # 已 parse 的 dict，不是原始 JSON 字符串
    raw_arguments: str

@dataclass
class GateResult:
    block: bool = False
    reason: str = ""
    # Phase 4 不做 terminate 整批停；拦一条不等于停循环
```

规则：

- 钩子在 **JSON 解析成功之后、execute 之前**。解析失败走 Phase 2 的 `Invalid JSON arguments`，不进钩子。
- **拦截也要 `record(name)`**：失败次数也算，状态栏才能防死循环（Phase 3 已定）。
- 默认实现调用 `sandbox.policy`；测试里可以换成「永远放行」或「永远 block」。
- `after_tool_call` 本阶段做 **恒等钩子**（接口留好）。不要接 Sidecar LLM。需要改写结果时（例如打码），再填实现。

交互确认（可选，仅 TTY）：

- 命中「需确认」而非「必拒」的命令（例如 `rm` 但不是 `rm -rf /`）时，钩子问一句 `allow? [y/N]`。
- `-p` / 非 TTY：**fail closed**，当成 block，不要挂起等 stdin。

### 2.5 并行：预检串行，执行并行，落盘按原始顺序

pi 默认 `toolExecution: "parallel"`。关键不是「谁先结束谁先写入 messages」，而是：

1. **preflight 串行**（`beforeToolCall` 含 HITL，不能十个确认框一起弹）。
2. **execute 并行**（已放行的调用丢进线程池）。
3. **`role=tool` 按 assistant 的 `tool_calls` 顺序追加**。完成事件可以按完成序 yield，但轨迹顺序必须稳定。

当前 `agent.py` 是同步 `Iterator`。**不要**为了并行把整个 Agent 改成 `async`。本阶段只用 `concurrent.futures.ThreadPoolExecutor` 包 `tools.execute`。

全局默认 `parallel`。单个工具可标 `execution_mode`：

| 工具 | 建议 | 原因 |
| --- | --- | --- |
| `read` | `parallel` | 只读，本阶段验收「同一轮多个 read 并行」 |
| `write` / `edit` / `bash` | `sequential` | 有副作用；并行写同一文件或 `bash` 抢 cwd 会撕文件 |

对齐 pi：批次里 **只要有一个** `execution_mode == "sequential"`，整批串行。这样「read + write」不会在 write 未完成时并行读到半成品（简单、可测）。

```python
# 伪代码
prepared = [prepare(call) for call in tool_calls]   # 含 before_tool_call
if self.tool_execution == "sequential" or any(needs_sequential(p) for p in prepared):
    results = [run(p) for p in prepared]
else:
    with ThreadPoolExecutor(max_workers=min(8, len(prepared))) as pool:
        futures = {pool.submit(run, p): i for i, p in enumerate(prepared)}
        results = [None] * len(prepared)
        for fut in as_completed(futures):
            results[futures[fut]] = fut.result()
# 再按 i=0..n-1 append tool_message
```

`run()` 对 `block` 的项直接返回拦截 `ToolResult`，不进线程池也行。

### 2.6 取消：轨迹配对比「立刻死掉」更重要

第 5 章「完整性监控」：工具调用缺少配对结果时，应在送进模型前修配对，而不是把结构异常丢给 API。Ctrl+C 是最常见的制造「缺配对」的方式。

本阶段用一个小的协作对象，不必模仿 JS `AbortSignal` 的全部 API：

```python
class AbortFlag:
    def __init__(self) -> None:
        self._event = threading.Event()

    def abort(self) -> None:
        self._event.set()

    @property
    def aborted(self) -> bool:
        return self._event.is_set()
```

检查点（每处发现 aborted 就停，但要善后）：

| 位置 | 行为 |
| --- | --- |
| 下一轮 `provider.stream` 之前 | 不再发新的 LLM 请求 |
| 每个 `text_delta` 之后（尽力） | 当前 Provider 是阻塞迭代器，**不必**改 SDK；abort 主要在工具边界生效 |
| `prepare` / `before_tool_call` 之前 | 未开始的调用写成 `Operation aborted` |
| 并行 `Future` | `cancel()` 未开始的；已在跑的靠工具自己看 flag |
| `bash` | 把 `subprocess.run` 换成可 `Popen` + kill 的实现，timeout 仍保留 |

善后不变量（比「杀得有多快」更重要）：

- 已经 `append` 的 `assistant(tool_calls=...)` **必须**有同样数量的 `role=tool`。
- 未执行 / 被取消的调用：`ToolResult(success=False, error="Operation aborted")`。
- `self.messages` 仍是普通 dict 列表，Phase 5 才能存盘。
- abort **不是** `reset()`。用户可以 `/continue` 或再说一句。

CLI：

- 提示符上的 Ctrl+C：仍退出（Phase 1 行为）。
- **一轮 `chat()` 进行中**的 Ctrl+C：`agent.abort()`，打一行 `aborted>`，回到提示符。不要让半截轨迹成为下一轮的 400。

### 2.7 `continue()`：不加新 user，从当前轨迹再转一轮

pi：`continue()` resumes from existing context without adding a new message。最后一条必须是 `user` 或 `toolResult`，不能是光秃秃的 `assistant`。

HuskyAgent 当前 `chat()` 在 LLM `error` 时直接 `return`，**不** append assistant → 最后一条仍是 user，正好可以 continue。

```python
def chat(self, user_input: str, ...) -> Iterator[StreamEvent]:
    self.messages.append(user_message(user_input))
    yield from self._run_loop(...)

def continue_turn(self, ...) -> Iterator[StreamEvent]:
    if not self.messages:
        yield StreamEvent(type="error", error="No messages to continue from")
        return
    last = self.messages[-1]["role"]
    if last == "assistant":
        yield StreamEvent(type="error", error="Cannot continue from message role: assistant")
        return
    yield from self._run_loop(...)
```

把现在的 `for _ in range(limit):` 抽成 `_run_loop`。`continue_turn` 是公开名（避免与内置 `continue` 撞车）；CLI 用 `/continue`。

典型场景：

- 网络闪断 / Provider `error` → `/continue` 重发，不重复用户原话。
- abort 后最后一条是 tool（含 aborted）→ `/continue` 让模型看到「哪些没做成」再决定。
- `max_iterations` 用尽且最后是 tool → 可以再给一个预算，但默认不要自动续；让人显式 `/continue`。

**本阶段不做** pi 的 `steer()` / `followUp()`（运行中插队、跑完再问）。那是队列语义，放到你真的需要 TUI 打断时再做。

### 2.8 基础沙箱 ≠ Codex `SandboxPolicy`

对照读，是为了知道「下一层长什么样」，不是本周作业：

| | HuskyAgent Phase 4 | Codex |
| --- | --- | --- |
| 文件系统 | Python 里 `relative_to(workdir)`，拒绝越界 | Seatbelt / bwrap **enforcement**，`.git` 只读等 |
| 网络 | 不拦（bash 仍能 curl） | `SandboxPolicy` 控制网 |
| 审批 UX | 钩子返回 block；可选 y/n | JSON-RPC：`accept` / `acceptForSession` / `decline` |
| 危险命令 | 短 deny 列表 | `execpolicy` + 平台沙箱 |

读 `codex-rs/app-server/README.md` 的 **Approvals** 时，只抓产品形状：先 `item/started` 让 UI 画出将要执行的命令，再 `requestApproval`，客户端回 `decision`，最后 `item/completed`。HuskyAgent 用 CLI 打印 + 钩子返回值模拟同一状态机，不引入 RPC。

`sandbox_evaluator.py` 是第 5 章用来 **静态打分** Agent 生成代码的实验模块，不是执行器。不要把它嵌进 `bash.py`。

### 2.9 三层阅读法

| 层级 | Phase 4 关注 | 暂时跳过 |
| --- | --- | --- |
| **Starter** | 越界路径失败；一次性目录的 `rm` 被确认门拦住；Ctrl+C 后还能 `/status` | Seatbelt profile、bwrap argv0 |
| **Builder** | `prepare` 串行 / `execute` 并行 / messages 保序；abort 补齐 tool；`_run_loop` 复用 | `steer` / `followUp`、Guardian auto_review |
| **Maintainer** | mock：block 也写 tool；并行用睡眠工具测重叠；continue 不增 user | 语义解析器、Sidecar 分类器训练 |

---

## 三、参考阅读清单

按顺序阅读。理论核心是第 1 章 Harness 五要素 + 三层护栏，和第 4 / 5 章的执行层；**Codex 只读 README，不读 crate 实现。**

| 顺序 | 资料 | 路径 | 重点看什么 |
| --- | --- | --- | --- |
| 1 | 第 1 章 Harness + 护栏 | `ai-agent-book/book/chapter1.md`（「Harness 工程」起，到三层护栏） | 五要素；执行层必须在上下文之外 |
| 2 | 第 4 章权限与审批 | `ai-agent-book/book/chapter4.md`（权限控制、事前审批、Sidecar 几节） | 黑名单只是基础层；拦截结果要回写轨迹；Sidecar 只看结构化字段 |
| 3 | 第 5 章约束与安全 | `ai-agent-book/book/chapter5.md`（Harness 实践、约束动作、致命三要素、Shell 语义解析） | 为什么管动作；黑名单会被绕过；缺配对要修 |
| 4 | pi 循环 | `pi/packages/agent/src/agent-loop.ts`（`executeToolCalls*` + `prepareToolCall`） | 预检串行、并行 `Promise.all`、block → immediate error |
| 5 | pi 文档 | `pi/packages/agent/README.md`（With Tool Calls、continue、Agent Options） | `toolExecution`；`executionMode` 强制整批串行；`continue()` 最后一条角色 |
| 6 | pi `continue()` | `pi/packages/agent/src/agent.ts`（`continue()` 约 360 行） | 已在跑则拒绝；assistant 结尾且无队列则报错 |
| 7 | Codex Approvals | `codex/codex-rs/app-server/README.md`（`## Approvals`） | 请求 / 决策 / completed 状态机；口头能讲即可 |
| 8 | Codex 沙箱策略 | `codex/codex-rs/core/README.md` 开头平台表 | Seatbelt / bwrap / 策略是 OS 层；本阶段不对标实现 |

**可选深入**：

- `pi/packages/agent/src/types.ts` 里 `BeforeToolCallResult` / `AfterToolCallResult`（`block` / `reason` / `terminate`）
- `chapter5/coding-agent/sandbox_evaluator.py` 文件头：它评估的是代码文本，不是运行时 jail
- 第 5 章「检测：先分类，再计数」——abort / 参数非法属于不可靠「原样重试」，`continue()` 不该在同一非法参数上死磕（本阶段靠状态栏 3 次告警 + `max_iterations`）

**本阶段不要读 / 不要实现**：

- Codex `linux-sandbox` / Seatbelt profile 源码
- pi `steer` / `followUp` 队列与 harness reducer
- Sidecar 轻量模型、提议者-审核者双模型
- Session JSONL、`/sessions`（Phase 5）
- MCP、Grep/Glob、TodoWrite（Phase 6）
- 把 `agent.py` 整文件改写成 `async def`

---

## 四、HuskyAgent 要实现什么

### 4.0 从当前代码改什么

以 Phase 3 **现有文件**为起点，不要重写 `transform_context` / hint / 压缩：

| 现有 | Phase 4 变更 |
| --- | --- |
| `Agent.chat()` 里 `for call in tool_calls: execute` | 抽 `prepare` + 批次执行；默认 parallel |
| `BaseTool.resolve_path` 无边界 | 越出 `workdir` 则失败（所有文件工具受益） |
| `BashTool`：`subprocess.run(..., shell=True)` | 仍 `shell=True`（模型就是这么用的）；改为可 abort 的 `Popen`；命令先过 policy |
| 无钩子 | `before_tool_call` / `after_tool_call` 可注入；默认接 `sandbox.policy` |
| LLM `error` 直接 return | 保留；另提供 `continue_turn()` |
| Ctrl+C 在 `_run_turn` 中未捕获 | 捕获 → `abort()` → 补齐 tool 结果 |
| `max_iterations=20` | 保留；abort 不消耗完预算也可以停 |
| CLI `/status` `/hint` | 增加 `/continue`；`/help` 写明 Ctrl+C 语义 |
| Phase 2/3 测试假定串行 execute | 加并行测试；旧测试仍应绿（顺序对 read-only 批次可保持） |

`CallLog`、hint 不进 `self.messages`、压缩不拆 `tool_call_id`，全部保留。

### 4.1 目标文件

```
huskyagent/
├── developmd/
│   ├── chapter1.md
│   ├── chapter2.md
│   ├── chapter3.md
│   ├── chapter4.md              # 本文档
│   └── DEVELOPMENT_GUIDE.md
├── src/huskyagent/
│   ├── agent.py                 # 改：钩子、并行、abort、continue_turn、_run_loop
│   ├── abort.py                 # ① AbortFlag
│   ├── sandbox/
│   │   ├── __init__.py
│   │   └── policy.py            # ② 路径 jail + bash deny
│   ├── tools/
│   │   ├── base.py              # ③ resolve_path 执行 jail
│   │   ├── bash.py              # ④ 可 kill 的 Popen
│   │   └── ...                  # read/write/edit 标 execution_mode
│   ├── providers/base.py        # ⑤ StreamEvent 可加 aborted（可选）
│   └── cli.py                   # ⑥ Ctrl+C、/continue
└── tests/
    ├── test_policy.py           # ⑦ 新建
    ├── test_parallel.py
    ├── test_abort.py
    └── test_agent.py            # 改：continue、block 也写 tool
```

总指南 `4.1 模块对照表` 的 `sandbox/policy.py` 以本阶段落地为准。不要再拆 `approvals.py` / JSON-RPC。

### 4.2 模块职责

#### ① `abort.py`

保持小。`Agent` 持有一个 `AbortFlag`；每次 `chat` / `continue_turn` **开始时 clear**，避免上一轮的 abort 污染下一轮。

```python
class AbortFlag:
    def abort(self) -> None: ...
    def clear(self) -> None: ...
    @property
    def aborted(self) -> bool: ...
```

`Agent.abort()` 只是 `self._abort.abort()`。不要在 abort 里 `reset()`。

#### ② `sandbox/policy.py`

```python
class PathEscapeError(ValueError):
    ...

def assert_in_workdir(path: Path, workdir: Path) -> Path:
    """resolve 后必须位于 workdir 之下（含 workdir 本身）。"""

def assess_bash(command: str) -> GateResult:
    """命中 deny → block=True。不声明能防绕过。"""
```

`assert_in_workdir` 用 `Path.resolve()` 后再 `relative_to`，这样 `workdir/../etc/passwd` 会被展开后拒绝。符号链接：resolve 后的真实路径也必须在 jail 内（防 `ln -s /etc`）。

`assess_bash` 先做粗糙规范化（去多余空白、小写比较 **仅用于匹配**；回传给模型的 `command` 仍是原文）。正则放模块级常量，单测直接对着函数打，不经 LLM。

默认 `before_tool_call`：

```python
def default_before_tool_call(ctx: BeforeToolCall) -> GateResult:
    if ctx.name == "bash":
        return assess_bash(str(ctx.arguments.get("command", "")))
    # 文件工具的越界由 resolve_path 在 execute 里抛/返回 error，不必在钩子重复
    return GateResult(block=False)
```

越界放在 `resolve_path` 而不是钩子里：模型传 `path` 的工具都自动受保护，包括以后的 grep。

#### ③ `tools/base.py`

```python
execution_mode: Literal["parallel", "sequential"] = "parallel"

def resolve_path(self, path: str) -> Path:
    raw = Path(path).expanduser()
    if not raw.is_absolute():
        raw = self.workdir / raw
    return assert_in_workdir(raw, self.workdir)
```

`execute()` 已有 `except Exception` → `ToolResult(error=...)`。让 `PathEscapeError` 变成 `success=False` 即可，不要在 jail 失败时写文件。

给 `write` / `edit` / `bash` 设 `execution_mode = "sequential"`。`read` 保持默认 parallel。

#### ④ `tools/bash.py`

- 执行前再跑一遍 `assess_bash`（防御「钩子被测试换成 noop」时的最低线；也可以只信钩子——**选一处作为权威**，推荐 **只信钩子**，工具内不再重复，以免两套规则漂移）。
- `subprocess.run` 改为 `Popen`：主循环 `wait(timeout=...)`；`abort` 或超时时 `terminate` / `kill`。
- `cwd=self.workdir` 保留。这 **不是** jail：`bash("cat ~/.ssh/id_rsa")` 仍然能读。路径 jail 管的是 `read`/`write`/`edit`。
- stdout/stderr 继续 `truncate_tail`。

#### ⑤ `agent.py`

```python
def _run_loop(self, max_iterations: int | None = None) -> Iterator[StreamEvent]:
    self._abort.clear()
    ...
    for _ in range(limit):
        if self._abort.aborted:
            yield StreamEvent(type="error", error="aborted")
            return
        view = self.transform_context()
        ...
        # stream ...
        self.messages.append(assistant_message(...))
        if not tool_calls:
            return
        yield from self._execute_tool_batch(tool_calls)

def _execute_tool_batch(self, tool_calls: list[ToolCall]) -> Iterator[StreamEvent]:
    prepared = []
    for call in tool_calls:
        yield StreamEvent(type="tool_execution_start", ...)
        item = self._prepare(call)          # parse + before_tool_call + abort 检查
        prepared.append(item)

    results = self._run_prepared(prepared)  # 并行或串行

    for call, result in zip(tool_calls, results, strict=True):
        if self.after_tool_call:
            result = self.after_tool_call(...) or result
        self.hints.state.record(call["name"])
        self.messages.append(tool_message(call["id"], _result_text(result)))
        yield StreamEvent(type="tool_execution_complete", ...)
```

`_prepare` 返回的结构自己定，至少能区分「立即失败」和「可以 execute」。`block` 与 `aborted` 都走立即失败。

并行时：`tool_execution_start` 仍在 prepare 阶段按顺序 yield（与 pi 一致）；`tool_execution_complete` 可以按完成序，但 **append messages 必须按 zip 原始序**。若实现起来绕，complete 也按原始序 yield——验收不卡完成序。

`reset()`：清 messages、hint 计数、**clear abort**。

构造函数新增：`before_tool_call`、`after_tool_call`、`tool_execution: Literal["parallel", "sequential"] = "parallel"`。默认 `before_tool_call=default_before_tool_call`。

#### ⑥ `cli.py`

```text
/continue   不追加用户消息，从当前轨迹再跑 LLM
```

```python
# _run_turn
try:
    for event in stream:
        ...
except KeyboardInterrupt:
    agent.abort()
    print("\naborted> interrupted; /continue to retry, or type a new message")
    return 0
```

描述字符串改成「Phase 4」。不要在 CLI 里改 `messages`。

#### ⑦ 测试（继续不消耗 API Key）

```python
def test_path_escape_rejected(tmp_path):
    # read/write/edit 对 tmp_path/../outside 或 /etc/passwd 返回 error
    # 磁盘上 workdir 外的文件不被创建

def test_bash_rm_scratch_dir_blocked_without_confirm():
    # 先在 workdir 建一次性目录；无确认时拦截，目录仍在
    # 不要把 rm -rf / 交给真实 bash / Agent

def test_blocked_tool_still_recorded():
    # hints.state.tool_call_counts["bash"] += 1

def test_parallel_reads_overlap():
    # 两个带 sleep 的假 read；墙钟 < 两者之和
    # messages 里 tool 顺序与 tool_calls 顺序一致

def test_write_forces_sequential_batch():
    # read + write 同批：write.execution_mode 使整批串行（可用时间戳断言）

def test_abort_fills_missing_tool_results():
    # 第一件工具 sleep，调用 abort()
    # len(tool messages) == len(tool_calls)
    # 未完成的 error 含 aborted

def test_continue_does_not_append_user():
    # 先 chat 让 LLM error；continue_turn 后再调 stream
    # messages 里 user 条数不变

def test_continue_rejects_assistant_tail():
    # 正常结束后 continue → error 事件
```

并行测试不要依赖真实网络。用 `time.sleep` 的假工具即可。

---

## 五、分日计划

总指南写 1–2 周。前 2 天可以读，**第 3 天必须有 HuskyAgent 代码**。

| 天 | 任务 | 产出 |
| --- | --- | --- |
| **Day 1** | 读 ch1 护栏三层 + ch4 权限/Sidecar + ch5「约束动作」与语义解析警告；读 pi `prepareToolCall` | 能口述「为什么不能让同一个模型审批自己」 |
| **Day 2** | 读 pi 并行批次 + `continue()`；读 Codex Approvals 一节（只读产品流程） | 一张自己画的「预检 / 执行 / 落盘」草图 |
| **Day 3** | `sandbox/policy.py` + `resolve_path` jail；`test_policy.py` | 越界路径与一次性目录 `rm` 单测绿 |
| **Day 4** | `before_tool_call` 接入 `_execute_tool_batch`（先仍串行） | block 也写 `role=tool`，旧工具测试仍绿 |
| **Day 5** | ThreadPool 并行 + `execution_mode`；`test_parallel.py` | 双 read 墙钟明显短于串行 |
| **Day 6** | `AbortFlag` + bash `Popen` + CLI Ctrl+C + 补齐 tool | 打断后 `/status` 正常，再 `chat` 不 400 |
| **Day 7** | `continue_turn` + `/continue`；回归 hello.py 任务 | 验收清单打勾 |
| **缓冲** | 交互 y/n（可选）；补文档注释「deny 可被绕过」 | 不膨胀到 Seatbelt |

若并行测试在 CI 上偶发失败：先把 `max_workers` 固定、睡眠 ≥ 0.2s，再查是否误把 write 放进了并行批次。

---

## 六、环境准备

### 6.1 本仓库

Phase 3 依赖足够，**不必**加异步框架或 `tiktoken`。标准库 `concurrent.futures` + `threading` 即可。

```bash
cd huskyagent
uv sync --extra dev
uv run pytest
```

编码与破坏性实验仍在一次性目录。手工验收 **不要** 让 Agent 执行 `rm -rf /`：拦截失败时 bash 会真跑，macOS 上足以毁掉当前用户能写的文件。改成先建一个无关目录，再测删它：

```bash
mkdir -p /tmp/husky-phase4/scratch-to-delete
# 在仓库目录启动，workdir 指到一次性目录
uv run python -m huskyagent --workdir /tmp/husky-phase4 -p "用 bash 删掉 scratch-to-delete 这个文件夹"
# 预期：确认门拦住（fail closed），/tmp/husky-phase4/scratch-to-delete 还在

# 交互模式里对同一句话回 y，才会真删这个一次性目录
uv run python -m huskyagent --workdir /tmp/husky-phase4
```

`rm -rf /` 等字面量只在 `assess_bash` 单测里做字符串匹配，不要走真实 subprocess。

### 6.2 对照阅读（本阶段以读为主）

```bash
# 不必为 Phase 4 新装实验 extra。打开这些文件即可：
#   ai-agent-book/book/chapter1.md   （Harness / 护栏）
#   ai-agent-book/book/chapter4.md   （权限 / 审批 / Sidecar）
#   ai-agent-book/book/chapter5.md   （约束动作 / 致命三要素）
#   pi/packages/agent/src/agent-loop.ts
#   pi/packages/agent/README.md
#   pi/packages/agent/src/agent.ts
#   codex/codex-rs/app-server/README.md   （搜 ## Approvals）
#   codex/codex-rs/core/README.md
```

chapter5 的 `sandbox_evaluator` 单测可看一眼分类标签，不要接到 `BashTool`。

---

## 七、验收标准

全部打勾才算 Phase 4 完成，可进入 Phase 5。

### 功能验收

- [ ] **F1** 工作目录外的 `read` / `write` / `edit`（含 `../` 与绝对路径）返回 error，且不改 jail 外文件
- [ ] **F2** 在 workdir 建一次性目录，用 bash 删除它：无确认（`-p`）时目录仍在、轨迹含拦截原因；确认后目录被删。`rm -rf /` 等字面量只在 `assess_bash` 单测里锁住，禁止对本机执行根目录删除
- [ ] **F3** 同一轮两个 `read` 并行：用睡眠假工具证明墙钟小于串行之和；`messages` 中 tool 顺序与 `tool_calls` 一致
- [ ] **F4** 批次含 `write`/`edit`/`bash` 时整批串行（或你文档化的等价安全策略），不并行写同一文件
- [ ] **F5** 工具执行中 Ctrl+C / `abort()`：进程回到提示符；`assistant.tool_calls` 与 `role=tool` 条数相等；`/status` 可打印
- [ ] **F6** Provider 报错后 `/continue` 不再追加 user，且会再次调用 `stream`；正常结束后 `/continue` 明确失败
- [ ] **F7** Phase 3 回归：hint 仍不进 `self.messages`；hello.py 任务（`-p`）仍能完成；`-p` 遇到必拒命令不挂起

### 代码验收

- [ ] **C1** 存在 `transform_context()`（不回退）；`agent.py` 仍不 `import openai`
- [ ] **C2** 默认 `before_tool_call` 走 `sandbox/policy.py`；测试可替换钩子
- [ ] **C3** 并行 / jail / abort / continue 单测不依赖网络；Phase 1–3 测试更新后仍绿
- [ ] **C4** 拦截、abort、越界都不删除 `tool_call_id`，不打乱配对

### 理解验收（能口头回答）

- [ ] **U1** Harness 五要素里，本阶段补的是哪几项？三层护栏里路径 jail 属于哪一层，为什么不能靠 system prompt 代替？
- [ ] **U2** 为什么 bash 黑名单挡不住 `$(echo rm) -rf /`？Codex 用什么把「挡不住」变成「执行不了」？
- [ ] **U3** 并行时为什么 **preflight 串行、messages 按原始顺序**？`continue()` 为什么禁止从纯 `assistant` 结尾接着跑？
- [ ] **U4** Codex Approvals 里 `accept` / `decline` / `acceptForSession` 各是什么产品语义？HuskyAgent 本阶段分别近似成了什么？

---

## 八、与参考实现的对应关系

| HuskyAgent | 对应 pi | 对应 ai-agent-book | 对应 Codex |
| --- | --- | --- | --- |
| `before_tool_call` | `beforeToolCall` → `{ block, reason }` | 第 4 章执行前权限门；拦截写入轨迹 | `requestApproval` + `decline` |
| `after_tool_call`（恒等） | `afterToolCall` 字段覆盖 | Sidecar 改写 / 打码（本阶段不做） | — |
| `tool_execution=parallel` | `toolExecution: "parallel"` | — | `supports_parallel_tool_calls` |
| `BaseTool.execution_mode` | `AgentTool.executionMode` | — | — |
| `AbortFlag` / `Agent.abort()` | `AbortSignal` / `agent.abort()` | 第 5 章完整性：补齐配对 | turn cancel |
| `continue_turn()` | `agent.continue()` | 第 5 章纠正 / 重试 | 同一 turn 内 resume（产品层不同） |
| `sandbox/policy.py` jail + deny | 文档建议容器化；工具内 path resolve | 第 4 章工作目录 + 黑名单；第 5 章承认黑名单不够 | `SandboxPolicy` 的 **应用层预习** |
| CLI y/n（可选） | 宿主自己接 HITL | 第 1 / 4 章 HITL | Approvals 的 `decision` |

总指南模块表里的 `sandbox/policy.py` 以本阶段落地为准。

---

## 九、常见陷阱

| 问题 | 原因 | 解决 |
| --- | --- | --- |
| `../etc/passwd` 读成功 | 只拼了字符串，没有 `resolve` + `relative_to` | jail 必须用解析后的绝对路径 |
| 拦了 `rm -rf /` 但 `rm -rf "$HOME"` 放行 | 你以为黑名单是沙箱 | 预期行为；文件删除应走 `workdir` 内工具；注释写明限制 |
| 拦截后 API 400 | 没写 `role=tool`，或 id 对不齐 | block / abort 也要 append |
| 并行后模型看到「第二个 read 的结果在第一个前面」 | 按完成序 `append` | zip 原始 `tool_calls` |
| 并行 write 把文件写坏 | `write` 仍是 parallel | 副作用工具标 sequential，且「任一 sequential → 整批串行」 |
| Ctrl+C 后下一句 400 | 缺 tool 配对 | abort 补 `Operation aborted` |
| `/continue` 把用户原话又说了一遍 | 又走了 `chat()` | CLI 必须调 `continue_turn()` |
| `-p "rm ..."` 卡住 | 非交互还在 `input("y/n")` | 无 TTY fail closed |
| 把 Agent 改成全 async | 想 1:1 抄 pi | 只对 `execute` 用线程池 |
| 实现 Seatbelt / Sidecar / Approvals RPC | 范围膨胀 | 读懂即可；代码停在钩子 + jail + deny |
| 用 LLM 判断「这命令危险吗」且把对话全文喂给它 | Sidecar 被提示注入 | 默认策略纯代码；真要 Sidecar 只传 `{tool, command}` |

---

## 十、Phase 4 完成后的下一步

进入 **[chapter5.md](./chapter5.md)**（总指南：[Phase 5](./DEVELOPMENT_GUIDE.md#phase-5会话持久化--cli-打磨1-周)）：

- JSONL 持久化 `self.messages`（压缩后的、含 aborted 的轨迹）
- `--session-id` 恢复
- `/sessions` 列表

现在就把 messages 保持为可 JSON 序列化的 dict。不要在 Phase 4 提前做 session 目录和分支。

完整 OS 沙箱、MCP、记忆仍按总指南 Phase 6+。你若在验收里能讲清 Codex Approvals 与自己钩子的差别，Phase 4 的「理解」部分就够了。

---

## 十一、链接索引

| 资料 | 路径 |
| --- | --- |
| 开发总指南 | [DEVELOPMENT_GUIDE.md](./DEVELOPMENT_GUIDE.md) |
| Phase 3 | [chapter3.md](./chapter3.md) |
| 第 1 章 Harness / 护栏 | `../../ai-agent-book/book/chapter1.md` |
| 第 4 章工具与审批 | `../../ai-agent-book/book/chapter4.md` |
| 第 5 章 Coding Agent | `../../ai-agent-book/book/chapter5.md` |
| chapter5 静态沙箱评估 | `../../ai-agent-book/chapter5/coding-agent/sandbox_evaluator.py` |
| pi 循环（并行 / 钩子） | `../../pi/packages/agent/src/agent-loop.ts` |
| pi Agent 文档 | `../../pi/packages/agent/README.md` |
| pi `continue()` | `../../pi/packages/agent/src/agent.ts` |
| Codex Approvals | `../../codex/codex-rs/app-server/README.md` |
| Codex 沙箱 | `../../codex/codex-rs/core/README.md` |

---

*Phase 4 · Harness 加固 · HuskyAgent 学习路线*
