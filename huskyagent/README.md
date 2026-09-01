# HuskyAgent

从零开发自己的 Coding Agent 的学习与实践项目。

## 文档

| 文档 | 说明 |
| --- | --- |
| [DEVELOPMENT_GUIDE.md](./developmd/DEVELOPMENT_GUIDE.md) | **主文档**：分阶段学习路径、参考代码对照、里程碑与验收标准 |
| [chapter1.md](./developmd/chapter1.md) | **Phase 1 专项**：最小 ReAct 循环（无工具）的任务说明、分日计划与验收标准 |
| [chapter2.md](./developmd/chapter2.md) | **Phase 2 专项**：工具系统 + 第一个 Coding Agent（read/write/edit/bash） |

## 参考资源（本仓库 submodule）

| 目录 | 用途 |
| --- | --- |
| `../ai-agent-book/` | 理论与配套实验（Agent = LLM + 上下文 + 工具） |
| `../codex/` | OpenAI 生产级 Rust Agent（Harness、沙箱、协议层） |
| `../pi/` | 精简 TypeScript Agent Harness（循环、事件、工具） |

## 建议起点

1. 阅读 [DEVELOPMENT_GUIDE.md](./developmd/DEVELOPMENT_GUIDE.md) 的 **Phase 0–2**、[chapter1.md](./developmd/chapter1.md) 和 [chapter2.md](./developmd/chapter2.md)
2. 配置 `.env`（从 `.env.example` 复制），然后跑测试和 CLI：

```bash
cd huskyagent
cp .env.example .env   # 填入 API Key
uv sync --extra dev
uv run pytest
uv run python -m huskyagent -p "你好，介绍一下你自己"
uv run python -m huskyagent -p "创建 hello.py 并运行"
uv run python -m huskyagent   # 交互模式
```

3. 对照 `pi/packages/agent/src/agent-loop.ts` 理解核心循环
4. 工具任务请在一次性目录运行，避免写进源码树：`uv run python -m huskyagent --workdir /tmp/husky-phase2 -p "创建 hello.py 并运行"`
