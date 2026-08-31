# HuskyAgent

从零开发自己的 Coding Agent 的学习与实践项目。

## 文档

| 文档 | 说明 |
| --- | --- |
| [DEVELOPMENT_GUIDE.md](./developmd/DEVELOPMENT_GUIDE.md) | **主文档**：分阶段学习路径、参考代码对照、里程碑与验收标准 |
| [chapter1.md](./developmd/chapter1.md) | **Phase 1 专项**：最小 ReAct 循环（无工具）的任务说明、分日计划与验收标准 |

## 参考资源（本仓库 submodule）

| 目录 | 用途 |
| --- | --- |
| `../ai-agent-book/` | 理论与配套实验（Agent = LLM + 上下文 + 工具） |
| `../codex/` | OpenAI 生产级 Rust Agent（Harness、沙箱、协议层） |
| `../pi/` | 精简 TypeScript Agent Harness（循环、事件、工具） |

## 建议起点

1. 阅读 [DEVELOPMENT_GUIDE.md](./developmd/DEVELOPMENT_GUIDE.md) 的 **Phase 0–1** 和 [chapter1.md](./developmd/chapter1.md)
2. 配置 `.env`（从 `.env.example` 复制），然后跑 Phase 1：

```bash
cd huskyagent
cp .env.example .env   # 填入 API Key
uv sync --extra dev
uv run pytest
uv run python -m huskyagent -p "你好，介绍一下你自己"
uv run python -m huskyagent   # 交互模式
```

3. 对照 `pi/packages/agent/src/agent-loop.ts` 理解核心循环
4. Phase 1 验收通过后，再按 [DEVELOPMENT_GUIDE.md](./developmd/DEVELOPMENT_GUIDE.md) 进入 Phase 2
