# Phase 5：会话持久化 + CLI 打磨

← [返回开发总指南](./DEVELOPMENT_GUIDE.md) · [Phase 4](./chapter4.md) 已完成 · 预计 **1 周**

---

## 一、本阶段要做什么

Phase 4 已经把 **Harness 的约束与纠正**装上了：路径 jail、bash deny、并行批次、Ctrl+C 补齐 `role=tool`、`continue_turn()`。轨迹在内存里是完整、可 JSON 序列化的 `list[dict]`。现在的缺口是 **「关了终端就丢」**：

1. `self.messages` 只活在进程里。退出后再开 CLI，模型不记得上次做到哪。
2. `CallLog`（`calls/*.json`）记的是 **每次 LLM 的请求/响应快照**，不是可恢复的对话。用它 resume 会把 hint、tools schema 整包塞回去，而且和轨迹不同步。
3. `/reset` 清空内存，旧对话没有落盘副本。
4. 崩溃或 abort 之后，Phase 4 保证了 **内存里** `tool_call_id` 配对；磁盘上还没有这份轨迹，`continue_turn()` 无从谈起。

Phase 5 的目标是：**在不改 ReAct 骨架、不引入 JSON-RPC / SQLite / 会话树的前提下，把当前轨迹存成可恢复的 Session。** 这是总指南里「加 session/protocol ≈ Codex 简化版」的那一跳。

```
self.messages（权威轨迹，不含 <system_hint>）
  → 每次追加 / 压缩写回之后 Session.sync()
  → sessions/<id>.jsonl（header + 每条 message 一行）
  → 下次 --session-id <id> 读回 messages
  → 从轨迹重算 tool_call_counts
  → 该 continue_turn 的还能 /continue
```

| 组件 | Phase 4 已有 | Phase 5 要实现 | Phase 5 暂不实现 |
| --- | --- | --- | --- |
| **LLM** | 流式 + abort + `continue_turn` | 恢复后用同一套 Provider 接着跑 | 按 session 锁死模型、thinking 回传 |
| **上下文** | hint + 截断 + 窗口化压缩 | 落盘的是 **压缩后的** 轨迹；hint 仍不进文件 | 跨会话用户记忆 / RAG（Phase 6） |
| **工具** | 4 个工具 + jail + 并行 | 恢复后工作目录与 header 一致 | Grep/Glob、MCP、持久 bash session |
| **Harness** | 钩子、Abort、`continue_turn` | JSONL Session、`--session-id`、`/sessions` | pi 的 lane/树、`/tree`、Codex app-server |

### 为什么现在才做持久化？

1. **先有可序列化的轨迹**：Phase 1–4 把 messages 保持为普通 dict；abort / block 也写 `role=tool`。现在存盘才不会存出 400。
2. **对齐书的层次**：第 3 章把 **轨迹**（当前会话的流水账）和 **用户长期记忆**（跨会话提炼的档案）分开。本阶段只做前者。
3. **不要一上来抄 pi / Codex**：pi 的 JSONL 是带 `parentId` 的树 + lane；Codex 是 Thread/Turn/Item + SQLite 元数据 + JSON-RPC。HuskyAgent 先做 **线性 JSONL + 创建/恢复/列出**。分支只读懂，代码最多做到「复制一份新 id」（可选）。

---

## 二、核心概念（必读）

### 2.1 轨迹 ≠ CallLog ≠ 用户记忆

第 2 章伪代码里已经写了 `trajectory = load_message_history(session)`。第 3 章把它放到记忆层次里讲清楚：

| | **轨迹（本阶段）** | **CallLog（已有）** | **用户长期记忆（Phase 6）** |
| --- | --- | --- | --- |
| 存什么 | `user` / `assistant` / `tool` 消息 | 每次 `provider.stream` 的请求体/响应体 | 跨会话提炼的偏好、事实 |
| 给谁看 | 下次 `transform_context()` → 模型 | 人（调试） | 模型，经记忆工具显式读取 |
| 生命周期 | 一个 Session 文件 | 一个进程一次运行一个 json | 跨 Session 改写、合并 |
| 变不变 | 运行时会被压缩 **改写 content**；文件保存的是当前视图 | 只增记录 | 会修订 |

书里说审计用的原始事件可以 append-only；**发给模型的运行时 Context 可以压缩替换**。HuskyAgent Phase 3 已经选择了后者：`WindowedCompactor` 把旧 `role=tool` 的 content 换成 `[COMPRESSED]...` 并 **写回 `self.messages`**。因此：

- 磁盘上保存的是 **压缩后的权威轨迹**，不是未压缩原文。
- 不要指望从 Session 文件还原被压掉的 bash 输出。那不是 bug。
- CallLog 继续单独写 `calls/`。**不要**用 CallLog 做 resume，也 **不要** 把两次存储合成一个文件。

```
Session  = 可恢复的对话（给下一轮 Agent）
CallLog  = 这次进程里 LLM 的飞行记录（给人看）
Hint     = 请求视图，永远不进 Session 文件
```

### 2.2 Session / Turn / Item（对齐 Codex，落地从简）

Codex app-server 的三层原语（`codex-rs/app-server/README.md` **Core Primitives**）：

| 原语 | 产品含义 | HuskyAgent Phase 5 |
| --- | --- | --- |
| **Thread** | 一次完整对话，可 `start` / `resume` / `fork` / `list` | **Session** 文件。一个 id 一份 JSONL |
| **Turn** | 一次用户输入 + 随后的模型回复与工具，直到本轮结束 | **派生概念**：从一条 `role=user`（非 hint）切到下一条 user 之前。不必先写成表 |
| **Item** | Turn 里的一条可展示、可持久化记录 | **就是一条 Message**：`user` / `assistant` / `tool`。Codex 把 `commandExecution` 拆成独立 Item；我们把 tool_call 留在 `assistant.tool_calls` 里 |

对照读是为了能口头讲清职责，不是为了实现 JSON-RPC。

生命周期（产品形状，CLI 模拟）：

```
thread/start     →  启动时 create Session，打印 session id
thread/resume    →  --session-id / -c
turn/start       →  用户回车，Agent.chat()
item/*           →  已有 StreamEvent（text_delta / tool_execution_*）
turn/interrupt   →  Phase 4 的 abort
thread/fork      →  本阶段可选：复制 JSONL 成新 id
```

不要新增 `events.py` 去模拟整份协议。`StreamEvent` 够 UI 用。Turn 若要在 `/status` 里显示「第几轮」，用函数从 `messages` 数 user 条即可。

### 2.3 pi 的 JSONL：学格式，不学树

pi 的会话文件（`packages/coding-agent/docs/session-format.md` + `harness/session/jsonl/`）：

```
~/.pi/agent/sessions/--<cwd编码>--/<timestamp>_<uuid>.jsonl
第一行 header（id / createdAt / cwd / parentSessionId）
之后每行一条 entry 或 record；用 id / parentId 成树
```

值得抄的：

1. **JSONL**：一行一个 JSON 对象，`head -1` 就能读 header，`jq` 能扫。
2. **header 与 message 分行**：列表会话时只读第一行，不必加载全文。
3. **按工作目录组织或至少记下 cwd**：恢复时不要默默换盘。
4. **损坏的最后一行可以跳过**：写到一半进程被杀是常态。
5. **Repo 接口**：`create` / `open` / `list` / `delete`（fork 可选）。

明确 **不要抄** 的：

| pi | 为什么本阶段不做 |
| --- | --- |
| `parentId` 树 + lane + `/tree` | 原地分支；HuskyAgent 轨迹是线性 list |
| `operation_started` / `tool_started` 等 record | 恢复执行器内部状态；我们恢复的是 messages |
| writer claim / 多进程抢同一个文件 | 单 CLI 进程 |
| v3→v4 迁移、cwd 目录名编码 | 没有历史包袱 |
| `/fork` 选中途某条 user 再改 prompt | 需要树或至少切前缀；可作可选「整文件复制」 |

HuskyAgent 的线性模型对应 pi 文档里的 **Version 1：Linear entry sequence**。pi 自己已经从线性升到树；你从线性起步是对的，不要假装已经在 Version 2。

### 2.4 压缩改写 vs append-only：选原子重写

矛盾点（必须在动手前想清楚）：

- 书 / pi 的 **审计日志** 倾向 append-only：旧行永不改。
- Phase 3 的 **权威轨迹** 会改旧 tool 的 content。

若只往 JSONL 末尾 `append` 新消息，压缩发生后文件里仍是未压缩版本，resume 会把窗口重新撑爆——等于压缩白做。

本阶段的诚实做法：**每次 `sync` 把当前 `self.messages` 整份写成 JSONL，用临时文件 + `os.replace` 原子替换。**

```
header
message 0
message 1
...
```

这仍是 JSONL（可 grep、可 diff），但 **不是事件源**。与 pi 的差别写进注释，不要对外宣称 append-only。

以后若要审计原文：另写 `events.jsonl` 只增不改，运行时轨迹继续快照。本阶段 **不做** 双文件。

### 2.5 恢复什么、不恢复什么

从文件重建内存时：

| 恢复 | 来源 |
| --- | --- |
| `self.messages` | JSONL 里所有 `kind=message` |
| `hints.state.tool_call_counts` | **从 messages 重算**（扫 `assistant.tool_calls[].name`），不另存一份以免漂移 |
| `workdir` | header；用来建 `ToolRegistry` |

| 不恢复 | 原因 |
| --- | --- |
| `<system_hint>` | 请求视图；`_canonical_messages` 加载时再滤一遍 |
| `AbortFlag` | 新进程从 clear 开始 |
| CallLog 序号 | 新进程新 `calls/*.json` |
| 未完成的 `subprocess` | 杀进程后 OS 已回收；轨迹里应已有 aborted / 完整 tool 结果 |

加载后的不变式与 Phase 4 相同：每个带 `tool_calls` 的 assistant，后面必须有同样数量的 `role=tool`。若文件坏了（缺配对），**加载时补 `Operation aborted`** 再 sync 一次，不要把坏轨迹送给 API。

`tool_call_counts` 必须从 **assistant 发出的调用** 计，不能只数 `role=tool`：拦截 / abort 也 `record` 过（Phase 4）。assistant 上的 `tool_calls` 正好是「发出过」的集合。

### 2.6 `/reset` 与 Session 的关系

内存 `/reset` 现在只 `messages.clear()`。有持久化之后，产品语义要对齐 pi 的 `/new`，而不是「把当前文件清空」：

```
/reset
  → 当前 JSONL 原样留在磁盘（已 sync）
  → create 一个新 Session 文件
  → Agent.reset()，绑到新文件
  → 打印新 session id
```

这样误按 `/reset` 不会毁掉可恢复的旧对话。若用户就是想删文件，以后再加 `/session delete`；本阶段不必做。

`-p` 一次性任务 **默认也建 Session**（跑完打印 id）。`--no-session` 才是 ephemeral。这和 pi `--no-session` 一致。

### 2.7 工作目录是 Session 的一部分

header 里写 `workdir`。恢复规则 **fail closed**：

| 启动参数 | 行为 |
| --- | --- |
| `--session-id X` 且未传 `--workdir` | 用 header 里的 workdir |
| 两者都传且 resolve 后相同 | 正常 |
| 两者都传且不同 | **报错退出**，不要混用另一份轨迹去改当前盘 |
| `-c`（最近一次） | 默认只考虑 **当前 cwd** 下创建的 session，避免把别的项目的对话续到这里 |

列表 `/sessions` 默认过滤 `header.workdir == 当前 workdir`；可加 `--all` 看全部（可选）。

### 2.8 三层阅读法

| 层级 | Phase 5 关注 | 暂时跳过 |
| --- | --- | --- |
| **Starter** | 退出后再 `--session-id` 能接着聊；`/sessions` 能列出 | SQLite、分页 `thread/turns/list` |
| **Builder** | JSONL header+message；原子 `replace`；从轨迹重算计数；加载补配对 | lane、`parentId`、`LiveThread` 元数据同步 |
| **Maintainer** | 截断尾行、压缩后文件含 `[COMPRESSED]`、workdir 冲突拒绝 | 多写者锁、rollout 迁移、fork 切 Turn 边界 |

---

## 三、参考阅读清单

按顺序阅读。理论核心是第 2 章「轨迹从 session 加载」和第 3 章「轨迹 vs 长期记忆」；**pi 只读 JSONL 格式与 Repo 接口，Codex 只读 Core Primitives + start/resume/fork 产品形状。**

| 顺序 | 资料 | 路径 | 重点看什么 |
| --- | --- | --- | --- |
| 1 | 第 2 章上下文构成 | `ai-agent-book/book/chapter2.md`（「从 API 视角看上下文」到 `load_message_history(session)` 伪代码） | 轨迹是动态下半截；session 是它的载体 |
| 2 | 第 3 章记忆层次 | `ai-agent-book/book/chapter3.md`（「记忆的层次结构」：轨迹 / 用户长期记忆 / 业务状态） | 本阶段只持久化轨迹；记忆是另一回事 |
| 3 | pi Session 格式 | `pi/packages/coding-agent/docs/session-format.md`（文件位置、header、线性 vs 树） | JSONL；Version 1 线性；树是后来才加的 |
| 4 | pi JSONL 类型 | `pi/packages/agent/src/harness/session/jsonl/types.ts` | `JsonlV4Header`：id / cwd / parentSessionId |
| 5 | pi Repo | `pi/packages/agent/src/harness/session/jsonl/repo.ts`（`create` / `open` / `list` / `fork` 签名） | 列表只读 header；id 字符集校验 |
| 6 | pi CLI 会话 | `pi/packages/coding-agent/README.md`（`## Sessions`：`-c` / `--session` / `/new` / `/resume`） | 命令形状；`/tree` `/fork` 只看一眼 |
| 7 | Codex 原语 | `codex/codex-rs/app-server/README.md`（`## Core Primitives` + `## Lifecycle Overview`） | Thread / Turn / Item；start / resume / fork |
| 8 | Codex 存储边界 | `codex/codex-rs/thread-store/README.md`（全文很短） | `append_items` 只管历史；元数据另一条 API。HuskyAgent 元数据就是 header |

**可选深入**：

- `pi/packages/agent/src/harness/session/types.ts` 的 `SessionRepo` / `SessionMetadata`（接口比存储实现更值得看）
- Codex `thread/fork` 那一段：新 id、可切 `lastTurnId`、源 turn 进行中则先当成 interrupt。口头能讲即可
- 第 3 章「工作记忆是轨迹的动态子集」——resume 之后仍然走 `transform_context()`，不要以为落盘了就可以跳过压缩和 hint

**本阶段不要读 / 不要实现**：

- pi `jsonl/storage.ts` 的 lane / seq / 全套 record 编解码
- Codex `thread-store` 的 SQLite、rollout migration、paginated fork 源码
- app-server 的 `thread/turns/list`、`thread/queue/*`、JSON-RPC 握手
- 用户记忆、RAG、MCP（Phase 6）
- 完整 TUI（rich 彩色输出可选）
- 把 `Agent` 改成按 Turn 对象循环；循环仍是 messages

---

## 四、HuskyAgent 要实现什么

### 4.0 从当前代码改什么

以 Phase 4 **现有文件**为起点。不回退钩子、并行、abort、`transform_context`：

| 现有 | Phase 5 变更 |
| --- | --- |
| `Agent.messages` 只在内存 | 每次轨迹变更后 `session.sync(messages)` |
| `Agent.reset()` 只清内存 | CLI `/reset`：留旧文件 + 新 Session + `reset()` |
| `CallLog.format_session_id` | **复用或挪到** `session`；CallLog 继续用自己的文件名 |
| `cli.py` 无 session 参数 | `--session-id` / `-c` / `--no-session` / `--session-dir`；`/sessions` |
| `status_text()` 已有 token / 工具次数 | 加上 `session: <id>` 与路径 |
| 压缩写回 `self.messages` | `maybe_compact` 之后也必须 sync（否则磁盘仍是未压缩稿） |
| 测试假定进程内 messages | 加 `test_session.py`；旧测试不强制带 Session |

`before_tool_call`、jail、并行、`continue_turn` 全部保留。

### 4.1 目标文件

```
huskyagent/
├── developmd/
│   ├── chapter5.md              # 本文档
│   └── DEVELOPMENT_GUIDE.md
├── src/huskyagent/
│   ├── session/
│   │   ├── __init__.py
│   │   ├── store.py             # ① JSONL 读写、原子 replace
│   │   └── manager.py           # ② create / load / list / latest
│   ├── agent.py                 # ③ restore + 变更时 sync
│   ├── cli.py                   # ④ 参数与斜杠命令
│   └── call_log.py              # ⑤ 可选：id 生成抽到 session，避免两套
└── tests/
    └── test_session.py           # ⑥ 新建
```

总指南 `4.1 模块对照表` 的 `session/store.py` 以本阶段落地为准。`manager.py` 是同阶段的薄封装，不要再拆 `protocol.py` / `turns.py` 除非 `/status` 真的需要数 Turn。

### 4.2 模块职责

#### ① `session/store.py`

文件格式（version 1，线性）：

```json
{"kind":"header","version":1,"id":"20260904-120000-abcd1234","created_at":"...","updated_at":"...","workdir":"/abs/path","parent_session_id":null}
{"kind":"message","message":{"role":"user","content":"...","timestamp":"..."}}
{"kind":"message","message":{"role":"assistant","content":"...","timestamp":"...","tool_calls":[...]}}
{"kind":"message","message":{"role":"tool","tool_call_id":"...","content":"...","timestamp":"..."}}
```

规则：

- `id` 字符集对齐 pi：字母数字开头结尾，中间允许 `.` `_` `-`。直接复用现有 `format_session_id` 即可。
- `workdir` 存 **resolve 后的绝对路径**。
- `sync(messages)`：过滤 hint → 写 `*.jsonl.tmp` → `os.replace` 到正式路径。
- `load()`：解析 header；逐行 `json.loads`；最后一行若 JSON 残缺则 **跳过并记一条 warning**（测试可捕获）；`kind` 未知则跳过（正向兼容）。
- 不把 `system` 写进文件。system prompt 仍来自 `system_prompt.md`。

```python
@dataclass
class SessionHeader:
    id: str
    created_at: str
    updated_at: str
    workdir: str
    version: int = 1
    parent_session_id: str | None = None

class SessionStore:
    def __init__(self, path: Path, header: SessionHeader) -> None: ...
    def sync(self, messages: list[Message]) -> None: ...
    def load_messages(self) -> list[Message]: ...
```

`path` 形如 `<session_dir>/<id>.jsonl`。目录不存在就 `mkdir(parents=True)`。

#### ② `session/manager.py`

```python
class SessionManager:
    def __init__(self, directory: Path) -> None: ...

    def create(self, workdir: Path, session_id: str | None = None) -> SessionStore: ...
    def load(self, session_id: str) -> SessionStore: ...
    def latest(self, workdir: Path | None = None) -> SessionStore | None: ...
    def list(self, workdir: Path | None = None) -> list[SessionInfo]: ...
```

`SessionInfo`：id、workdir、created_at、updated_at、mtime、path、message_count（可选，需要扫文件或只在打开后才有）。列表为了快，**第一期可以不扫 message_count**，只读 header + 文件 mtime。

`list` / `latest` 按 `mtime` 新到旧。`workdir` 过滤用 header 里的绝对路径。

`load` 找不到文件 → 明确错误（CLI 退出码 1），不要静默 create。

#### ③ `agent.py`

不要让 `Agent` import 文件系统细节。给一个窄钩子：

```python
class Agent:
    def __init__(..., on_messages_changed: Callable[[list[Message]], None] | None = None):
        self.on_messages_changed = on_messages_changed

    def _commit_messages(self) -> None:
        if self.on_messages_changed:
            self.on_messages_changed(_canonical_messages(self.messages))

    def restore(self, messages: list[Message]) -> None:
        self.messages = _canonical_messages(messages)
        self._repair_unpaired_tools()
        self.hints.state.tool_call_counts = counts_from_messages(self.messages)
        self._abort.clear()
        self._commit_messages()
```

`_commit_messages()` 的调用点（漏一个就会丢盘或盘上是旧稿）：

| 位置 | 何时 |
| --- | --- |
| `chat()` 追加 user 之后 | 崩溃发生在 LLM 前，resume 仍能 `/continue` |
| append assistant 之后 | |
| `_commit_result` / `_fill_unpaired_tool_results` | 每条 tool |
| `transform_context` 里 compact **写回** 之后 | 否则磁盘仍是未压缩 |
| `reset()` | 写成空列表（仅当 CLI 仍绑着同一文件时；见下） |

CLI `/reset` 的顺序必须是：**先换新 Session，再 `agent.reset()`**。否则会把旧文件写成空的。`reset()` 里仍调用 `_commit_messages` 没问题——此时钩子已经指向新文件。

`counts_from_messages`：

```python
def counts_from_messages(messages: list[Message]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            name = call["name"]
            counts[name] = counts.get(name, 0) + 1
    return counts
```

`_repair_unpaired_tools`：复用 Phase 4 的配对逻辑。加载坏文件时补 aborted，再 sync。

无 Session 时（测试、`--no-session`）`on_messages_changed=None`，行为与 Phase 4 完全相同。

#### ④ `cli.py`

```text
huskyagent [--session-id ID] [-c] [--no-session] [--session-dir DIR] [--workdir DIR] [-p PROMPT]
```

| 参数 | 含义 |
| --- | --- |
| `--session-dir` | 默认 `~/.huskyagent/sessions`；测试传入 `tmp_path` |
| `--session-id` | 打开已有 id；不存在则失败 |
| `-c` / `--continue-session` | 当前 workdir 下 mtime 最新的一份；没有则 create |
| `--no-session` | 不写盘 |
| 都没有 | create 新 id |

`-c` 与 `--session-id` 互斥。注意：不要和用户消息里的「继续」或 `/continue`（`continue_turn`）抢名字。CLI 长选项建议 `--continue-session`；短 `-c` 对齐 pi。交互斜杠仍用 `/continue` 表示 **同一 Session 内** 再跑 LLM。

斜杠命令：

```text
/sessions   列出当前 workdir 的 session（id、时间、路径）
/session    打印当前 id 与路径
/reset      新 Session 文件 + 清内存（旧文件保留）
/status     原有内容 + session id
/continue   不变（continue_turn）
```

启动时打印一行：`session: <id>  <path>`（`--no-session` 则 `session: (ephemeral)`）。

描述字符串改成「Phase 5」。彩色输出可选：`tool>` / `error>` / `aborted>` 用 ANSI，无 TTY 不着色。不要引入必须装的 TUI 依赖。

#### ⑤ CallLog

保持独立。若抽 `format_session_id`，让 `session` 与 `CallLog` 共用，避免两个 id 格式。Session id 与 CallLog 文件名 **不必相同**——一次 CLI 进程可以恢复旧 Session，同时写一份新的 `calls/*.json`。

#### ⑥ 测试（继续不消耗 API Key）

```python
def test_sync_roundtrip(tmp_path):
    # user + assistant(tool_calls) + tool 写盘再读，字段一致

def test_hint_not_persisted(tmp_path):
    # 即使有人把 hint 塞进 messages，文件里也没有 <system_hint>

def test_compacted_content_is_what_is_saved(tmp_path):
    # 压缩写回后再 sync；加载后 tool content 带 [COMPRESSED]

def test_restore_rebuilds_tool_counts():
    # 两条 bash tool_calls（含一条 block）→ counts["bash"] == 2

def test_load_skips_truncated_last_line(tmp_path):
    # 文件末尾追加半行 `{`；load 不抛，前面的消息还在

def test_workdir_mismatch_refused():
    # header.workdir 与传入 workdir 不同 → 错误，不 restore

def test_reset_keeps_old_file(tmp_path):
    # sync 旧的 → CLI 语义：新文件出现，旧文件 messages 仍在

def test_missing_session_id_errors(tmp_path):
    # load("nope") 失败，不自动 create

def test_restore_repairs_unpaired_tool_calls():
    # 文件里 assistant 带 tool_calls 但缺 tool → restore 后条数对齐
```

并行 / jail / abort 旧测试仍绿。Session 测试只用 `tmp_path`，不要写 `~/.huskyagent`。

### 4.3 可选（做完验收再碰）

- **整文件 fork**：`manager.fork(src_id)` → 新 id、`parent_session_id=src`、复制当前 messages。对应 Codex `thread/fork` 不带 `lastTurnId`。不要做 `/tree`。
- **ANSI 颜色**。
- `/status` 显示 Turn 数（数非 hint 的 user 消息）。

---

## 五、分日计划

总指南写 1 周。前 2 天可以读，**第 3 天必须有 HuskyAgent 代码**。

| 天 | 任务 | 产出 |
| --- | --- | --- |
| **Day 1** | 读 ch2 `load_message_history` + ch3 轨迹 vs 记忆；读 pi session-format 到 header | 能口述「为什么 CallLog 不能当 Session」 |
| **Day 2** | 读 Codex Core Primitives + Lifecycle；读 pi README Sessions 命令；对照自己的 messages | 一张 Session/Turn/Item 对照表（写在笔记里即可） |
| **Day 3** | `store.py`：header + sync/load + 原子 replace + 残缺尾行 | `test_sync_roundtrip` 等纯 IO 测试绿 |
| **Day 4** | `manager.py` + `Agent.restore` / `_commit_messages` / 重算 counts | 压缩后 save/load 单测绿 |
| **Day 5** | CLI：`--session-id` `-c` `--no-session` `/sessions` `/session` | 手工：聊一句、退出、再 resume |
| **Day 6** | `/reset` 新文件；workdir 冲突拒绝；加载补配对 | 验收 F1–F5 |
| **Day 7** | 回归 hello.py；可选颜色或 fork；把总指南本阶段勾上 | 验收清单打勾 |

若纠结 append 还是重写：按 2.4 做原子重写，不要在 Day 3 发明事件溯源。

---

## 六、环境准备

### 6.1 本仓库

不必新依赖。标准库 `json` + `pathlib` + `os.replace` 即可。

```bash
cd huskyagent
uv sync --extra dev
uv run pytest

# 手工（一次性目录，避免写进仓库）
mkdir -p /tmp/husky-phase5
uv run python -m huskyagent --workdir /tmp/husky-phase5 --session-dir /tmp/husky-phase5/sessions
# 说一句话，退出
uv run python -m huskyagent --workdir /tmp/husky-phase5 --session-dir /tmp/husky-phase5/sessions -c
# 应能记住上一句

# 指定 id
uv run python -m huskyagent --session-dir /tmp/husky-phase5/sessions --session-id <上面打印的id>
```

把 `sessions/` 和 `calls/` 加进 `.gitignore`（若还没有）。不要把真实对话提交进 git。

### 6.2 对照阅读（本阶段以读为主）

```bash
# 打开这些文件即可，不必为 Phase 5 安装新 extra：
#   ai-agent-book/book/chapter2.md          （搜 load_message_history）
#   ai-agent-book/book/chapter3.md          （记忆的层次结构）
#   pi/packages/coding-agent/docs/session-format.md
#   pi/packages/coding-agent/README.md      （## Sessions）
#   pi/packages/agent/src/harness/session/jsonl/types.ts
#   pi/packages/agent/src/harness/session/jsonl/repo.ts
#   codex/codex-rs/app-server/README.md     （Core Primitives + Lifecycle）
#   codex/codex-rs/thread-store/README.md
```

---

## 七、验收标准

全部打勾才算 Phase 5 完成，可进入 Phase 6。

### 功能验收

- [ ] **F1** 交互说一句 → 退出 → `--session-id` 再开，模型能用到上一句；文件为 JSONL，第一行是 header
- [ ] **F2** `-c` 恢复 **当前 workdir** 最近一次 Session；没有则新建；与 `--session-id` 互斥
- [ ] **F3** `/sessions` 列出当前 workdir 的 id；`/session` 与 `/status` 能看到当前 id；`--no-session` 不写盘
- [ ] **F4** `/reset` 之后旧 JSONL 仍在且内容完整，新 id 从空轨迹开始
- [ ] **F5** 压缩发生过的 Session，resume 后 tool 内容仍带 `[COMPRESSED]`，hint 不在文件里
- [ ] **F6** 人为截断最后一行后仍能 load；缺 `role=tool` 的文件 restore 后配对完整
- [ ] **F7** Phase 4 回归：jail / 并行 / abort / `/continue`（continue_turn）仍可用；hello.py 的 `-p` 仍能完成并留下 Session

### 代码验收

- [ ] **C1** `transform_context()` / 钩子 / 并行 **不回退**；`agent.py` 仍不 `import openai`
- [ ] **C2** Session 与 CallLog 分家；测试可注入 `--session-dir` / `SessionManager(tmp_path)`
- [ ] **C3** `on_messages_changed` 为 None 时旧单测无需改盘；新测试不依赖网络
- [ ] **C4** 原子 `os.replace`；不把 `~/.huskyagent` 写进 pytest

### 理解验收（能口头回答）

- [ ] **U1** 轨迹、CallLog、用户长期记忆各解决什么问题？为什么 resume 必须走轨迹而不是 `calls/*.json`？
- [ ] **U2** Codex 的 Thread / Turn / Item 分别对应你实现里的什么？为什么本阶段不把 Turn 做成第一类表？
- [ ] **U3** pi 用 `parentId` 树做原地分支；你为什么用线性快照？压缩写回和 append-only 审计日志如何折中？
- [ ] **U4** `thread/resume` 与 `thread/fork` 的产品差别是什么？`/continue`（continue_turn）和 `-c`（打开最近 Session）为什么不能合成一个命令？

---

## 八、与参考实现的对应关系

| HuskyAgent | 对应 pi | 对应 ai-agent-book | 对应 Codex |
| --- | --- | --- | --- |
| `SessionStore` JSONL | `harness/session/jsonl/`（线性子集） | ch2 `load_message_history(session)`；ch3 轨迹 | `ThreadStore::append_items` 的「历史文件」 |
| `SessionManager` | `SessionRepo` create/open/list | — | `thread/start` `thread/resume` `thread/list` |
| `Agent.restore` | 打开 session 后灌入 messages | 轨迹进入工作记忆 | `thread/resume` 后后续 `turn/start` |
| `on_messages_changed` | session 在每次 appendEntry 时落盘 | 轨迹只增（运行时允许压缩替换） | `LiveThread` 追加 item |
| `-c` / `--session-id` | `-c` / `--session` | — | `thread/resume` |
| `--no-session` | `--no-session` | — | `ephemeral: true` |
| `/reset` → 新文件 | `/new` | — | `thread/start`（清屏后新 thread） |
| `/continue` | `agent.continue()` | 纠正 / 重试 | 同一 Turn 内 resume，**不是** thread/resume |
| 可选 `fork` 整文件复制 | `/clone` 或 `--fork` 的简化 | — | `thread/fork` 不带 lastTurnId |
| （不做）lane / `/tree` | 树 + `/tree` | — | `thread/revert`、按 Turn 切片 fork |

总指南模块表里的 `session/store.py` 以本阶段落地为准。

---

## 九、常见陷阱

| 问题 | 原因 | 解决 |
| --- | --- | --- |
| resume 后 API 400 | 存盘时 abort 没补 `role=tool`，或把 hint 存进去了 | 加载走 `_canonical_messages` + 补配对；Phase 4 不变式不能破 |
| 压缩后下次又爆窗口 | `sync` 发生在 compact 之前，或只 append 未压缩行 | compact 写回后再 sync；用整文件重写 |
| `/reset` 把旧对话写成空文件 | 先 `reset()` 再换 Session，钩子还指着旧路径 | 先 create 新文件并换钩子，再 `reset()` |
| `-c` 续上了另一个项目的聊天 | 按全局 mtime 取 latest | 按 header.workdir 过滤 |
| `--workdir` 与 header 不同却继续跑 | 轨迹里的相对路径指向另一棵树 | 拒绝启动 |
| 用 CallLog resume | 里面是带 tools/system 的请求体 | 两套存储，文档和代码都分开 |
| pytest 写了家目录 | 默认 `~/.huskyagent` | 测试注入 `tmp_path` |
| 把 `Agent` 改成 async / 上 SQLite | 想 1:1 抄 Codex | 本阶段就是 JSONL 快照 |
| `/continue` 和 `-c` 搞混 | 都叫 continue | 一个是同轨迹再调 LLM，一个是打开文件 |
| 实现 `/tree` 或按 parentId 分支 | 读了 pi format v2 | 线性 list；fork 最多复制文件 |

---

## 十、Phase 5 完成后的下一步

进入 **[DEVELOPMENT_GUIDE.md — Phase 6](./DEVELOPMENT_GUIDE.md#phase-6扩展能力可选2-周)**：

- Grep / Glob 搜索工具
- MCP
- 用户记忆（第 3 章真正的「档案」层）
- 扩展系统

完整 OS 沙箱仍按 Phase 6+ 对标 Codex。本阶段若能讲清 Thread/Turn/Item 与自己 JSONL 的差别，协议「理解」部分就够了。

不要在 Phase 5 提前做记忆提取或 RAG：那会把流水账和档案混在一个文件里。

---

## 十一、链接索引

| 资料 | 路径 |
| --- | --- |
| 开发总指南 | [DEVELOPMENT_GUIDE.md](./DEVELOPMENT_GUIDE.md) |
| Phase 4 | [chapter4.md](./chapter4.md) |
| 第 2 章上下文 / 轨迹 | `../../ai-agent-book/book/chapter2.md` |
| 第 3 章记忆层次 | `../../ai-agent-book/book/chapter3.md` |
| pi Session 格式 | `../../pi/packages/coding-agent/docs/session-format.md` |
| pi coding-agent Sessions | `../../pi/packages/coding-agent/README.md` |
| pi JSONL header | `../../pi/packages/agent/src/harness/session/jsonl/types.ts` |
| pi SessionRepo | `../../pi/packages/agent/src/harness/session/jsonl/repo.ts` |
| Codex 协议原语 | `../../codex/codex-rs/app-server/README.md` |
| Codex thread-store | `../../codex/codex-rs/thread-store/README.md` |

---

*Phase 5 · 会话持久化 · HuskyAgent 学习路线*
