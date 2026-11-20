# agent-core

一个 **不依赖任何 agent 框架** 的循环内核。核心循环 250 行，全库约 1400 行（含大量注释），把「模型 + 工具 + 状态 + 取消」四件事写干净。

它从 [`xiaozhi-esp32-server`](https://github.com/xinnan-tech/xiaozhi-esp32-server) 的语音链路里抽出来：那套代码的**逻辑是对的**（工具循环、五类执行器分发、打断一致性），但形态不适合复用（上帝对象 `Connection`、同步递归无线程上限、状态全在内存）。这个项目保留逻辑、重写形态、补上企业项目必备的三件事：**步数上限、可取消、状态可序列化**。

## 它解决什么问题

面试和实际工作里，"agent 开发"这件事剥掉框架后只有一条循环：

```
用户输入 → 拼 messages → 调模型 → 要工具？→ 执行 → 结果塞回 messages → 再调一次
                                   ↓ 不要工具
                                 出回答
```

所有框架（LangGraph / OpenAI Agents SDK / Claude Agent SDK）包装的都是这条循环。**手写过一遍，看框架就不迷糊了**——这是这个项目的唯一目的。

## 快速开始

```bash
# 1. 环境（uv 会自动建 .venv、按 uv.lock 装依赖）
uv sync --extra dev

# 2. 离线跑通（不联网、不要 Key，含一次完整工具调用）
uv run python -m agent_core.cli --fake

# 3. 真实模型
cp .env.example .env      # 填 OPENAI_API_KEY / OPENAI_BASE_URL / AGENT_MODEL
uv run python -m agent_core.cli

# 4. 浏览器里看流式
uv run uvicorn agent_core.server:app --reload --port 8080
# 打开 http://127.0.0.1:8080 ，输入「北京天气怎么样」
```

离线模式下试这句，能看到完整循环：

```
你 > 北京天气怎么样
AI > 我查一下。
     → get_weather({"city": "北京"})
     ← [ok] 晴，26℃，西北风 2 级
查到了：晴，26℃，西北风 2 级
     [completed · 2 轮 · 用过工具]
```

## 目录结构

```
src/agent_core/
  loop.py            ← 唯一的编排逻辑：for + max_steps + cancel，产出事件流
  session.py         ← 状态：append-only messages，可 to_dict 存 Redis
  cancel.py          ← 取消令牌（语音打断反哺通用内核的产物）
  config.py          ← 全部配置来自 .env，一个 Settings 收口
  providers/
    base.py          ← 抽象：TextDelta / ToolCallDelta / TurnDone 三种分片
    openai_compat.py ← 一个实现覆盖 DeepSeek/百炼/智谱/vLLM/Ollama
    fake.py          ← 离线桩，也用来给测试打桩
  tools/
    registry.py      ← 函数签名 → JSON Schema，@tool 装饰器即注册
    executor.py      ← 执行 + 超时 + 异常归一（失败也回灌给模型）
    demo.py          ← 两个示例工具（同步 / 异步各一）
  server.py          ← FastAPI + SSE，薄到可以整个换掉
  cli.py             ← REPL
tests/               ← 全部离线，pytest 直接跑
docs/                ← ⭐ 学习路线、概念对照、面试问答、深水区专题
```

## 分层原则（改代码前先看这条）

依赖只能从上往下，反向不成立：

```
cli.py / server.py  （接入：REPL / SSE / 以后换 WebSocket、电话网关）
        ↓
loop.py             （编排：唯一知道"循环"的地方）
        ↓
providers/ tools/   （两个可插拔边界）
        ↓
session.py          （状态：不知道模型也不知道工具）
```

判断改动该放哪：**换模型改 providers，加能力改 tools，换端改 server，只有"下一步干什么"的决策才进 loop**。

## 和旧项目的对应关系

| 旧项目 | 这里 | 为什么改 |
|---|---|---|
| `Connection.chat()` 递归调自己，无深度上限 | `loop.py` 的 `for` + `max_steps` | 防死循环 / 防烧钱 / 不炸栈 |
| 同步函数丢线程池，`run_coroutine_threadsafe().result()` 跨线程 | 原生 async | 不阻塞事件循环，取消才能真正生效 |
| `client_abort` 标志散落多处 | `CancelToken` 贯穿全链 | 取消是内核能力，不是补丁 |
| `UnifiedToolHandler` + 5 类执行器 | `tools/registry.py` + `executor.py` | 保留思路，砍掉设备 / 视觉分支 |
| 12 个 LLM provider | `providers/openai_compat.py` | 先只留 OpenAI 兼容，覆盖 90% |
| 状态挂在 `Connection` 实例上 | `session.py` 的 dict | 可序列化 = 可多实例 = 可恢复 |
| WebSocket 音频通道 | `server.py` SSE | 接入层重写，内核不动 |

细节见 [`docs/02-从xiaozhi抽取.md`](docs/02-从xiaozhi抽取.md)。

## 文档

| 文件 | 内容 |
|---|---|
| [`docs/00-学习路线.md`](docs/00-学习路线.md) | 按面试 ROI 排序的路线、三天计划、改什么不改什么 |
| [`docs/01-概念对照.md`](docs/01-概念对照.md) | Runtime / LangGraph / 网关 / BFF / MCP 到底是什么，对应旧项目哪块 |
| [`docs/02-从xiaozhi抽取.md`](docs/02-从xiaozhi抽取.md) | 抽什么、扔什么、为什么不能直接复制 Connection |
| [`docs/03-面试问答.md`](docs/03-面试问答.md) | 十个必问题 + 用本项目作答的版本 |
| [`docs/04-企业架构与方案.md`](docs/04-企业架构与方案.md) | 设备侧 / App 侧的分层、主流技术选型、2026 框架版图 |
| [`docs/05-三个深水区.md`](docs/05-三个深水区.md) | 打断一致性、工具结果回灌、provider 抽象与降级 |
| [`docs/06-五周精读计划.md`](docs/06-五周精读计划.md) | 按天读旧项目代码的 5 周计划（和理解线并行） |

`docs/assets/` 放旧项目的流程图：`chat-flow.drawio`（`chat()` 六段主线）、`conn-lifecycle.drawio`（连接生命周期）、`asr-to-text-execution-model.drawio`（音频到文本），都可用 draw.io 打开。

## 常用命令

```bash
make sync       # 装依赖
make run        # 离线 REPL
make serve      # SSE 服务
make test       # pytest
make lint       # ruff
make check      # lint + test
```

## 下一步该做什么

按 `docs/00-学习路线.md` 的顺序，这个骨架之后还剩：

1. **状态外置**：`session.py` 换成 Redis/SQLite 实现（接口不变）
2. **可观测**：每次 run 打一条结构化 trace（轮数、工具、耗时、token）
3. **对照实验**：用 LangGraph 重写同一件事，写「它替我做了什么」的对比
4. **（可选）tool retrieval**：工具超过 20~30 个再做，现在做是过度设计
