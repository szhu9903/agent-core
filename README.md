# agent-core

一个 **不依赖任何 agent 框架** 的循环内核。核心循环 250 行，全库约 1300 行（含大量注释），把「模型 + 工具 + 状态 + 取消」四件事写干净。

它从 [`xiaozhi-esp32-server`](https://github.com/xinnan-tech/xiaozhi-esp32-server) 的语音链路里抽出来：那套代码的**逻辑是对的**（工具循环、五类执行器分发、打断一致性），但形态不适合复用（上帝对象 `Connection`、同步递归无线程上限、状态全在内存）。这个项目保留逻辑、重写形态、补上企业项目必备的三件事：**步数上限、可取消、状态可序列化**。

现在它同时是**一个企业级 Agent 平台的起点**：手写的循环是地基，上面按 [`docs/00-学习路线.md`](docs/00-学习路线.md) 的 M1~M8 逐步长出工具注册表、工具召回、执行网关、检查点、MCP、多 Agent 和治理层。每个里程碑都要「代码 + 测试 + 能讲清的设计理由」三样齐全，不做只跑一次的 demo。

## 它解决什么问题

面试和实际工作里，"agent 开发"这件事剥掉框架后只有一条循环：

```
用户输入 → 拼 messages → 调模型 → 要工具？→ 执行 → 结果塞回 messages → 再调一次
                                   ↓ 不要工具
                                 出回答
```

所有框架（LangGraph / OpenAI Agents SDK / Claude Agent SDK）包装的都是这条循环。**手写过一遍，看框架就不迷糊了**——这是这个项目的起点。

## 快速开始

```bash
# 1. 环境（uv 会自动建 .venv、按 uv.lock 装依赖）
uv sync --extra dev

# 2. 填 Key（DeepSeek / 百炼 / 智谱 / vLLM 等 OpenAI 兼容网关都行）
cp .env.example .env

# 3. 启动服务（Web 页面 + SSE）
uv run uvicorn app.server:app --reload --port 8080
# 打开 http://127.0.0.1:8080
# 试一句「北京天气怎么样」，会走一次完整的工具调用循环
```

页面入口：

| 路径 | 作用 |
|---|---|
| `/` | 对话（流式输出 + 高风险工具允许/拒绝） |
| `/ui/tools` | 工具管理（列表、启停、风险等级、新建工具、发新版本） |
| `/ui/calls` | 调用审计（每次经过网关的工具调用记录） |

一次成功调用的样子：

```
你 > 北京天气怎么样
→ 调用 get_weather({"city": "北京"})
← 成功 晴，26℃，西北风 2 级 (12ms)
查到了：晴，26℃，西北风 2 级
[completed · 2 轮]
```

## 目录结构

包直接放在根目录（flat layout，没有 `src/`）。**导入名 `app`、分发名 `agent-core`**，两者刻意不同：`agent-core` / `agent_core` 只差一个字符，一旦混用，报错时根本看不出是路径错还是模块错。

```
app/
  loop.py            ← 唯一的编排逻辑：for + max_steps + cancel，产出事件流
  session.py         ← 状态：append-only messages，可 to_dict 存 Redis
  cancel.py          ← 取消令牌（语音打断反哺通用内核的产物）
  config.py          ← 全部配置来自 .env，一个 Settings 收口
  providers/
    base.py          ← 抽象：TextDelta / ToolCallDelta / TurnDone 三种分片
    openai_compat.py ← 一个实现覆盖 DeepSeek/百炼/智谱/vLLM/Ollama
  tools/
    registry.py      ← 函数签名 → JSON Schema，@tool 装饰器即注册
    gateway.py       ← 工具网关：校验 / 范围 / 确认 / 幂等 / 超时 / 审计
    validation.py    ← 按 input_schema 校验参数
    retrieval.py     ← 工具召回（字面 + 向量 + RRF）
    loader.py        ← executor 引用（模块:函数）→ 可调用对象
    biz/             ← 业务工具：订单 / 库存 / 报表 / 通知
    general/         ← 通用工具：天气 / 笔记（同步、异步各一）
  db/
    schema.sql       ← 建表语句（tools / tool_versions / tool_embeddings / tool_calls），手工执行
    repository.py    ← 唯一的 SQL 出口（原生 SQL，不用 ORM）
    seed_tools.py    ← make db-seed，把 @tool 函数灌进库，幂等
    embed_tools.py   ← make embed-tools，重算工具描述向量
  embedding.py       ← 本地 embedding 模型封装
  confirm.py         ← 同会话高风险确认（挂起 / 放行 / 拒绝）
  server.py          ← FastAPI + SSE + 页面，薄到可以整个换掉
  static/            ← 对话 / 工具管理 / 调用审计 三个页面
tests/               ← 桩 provider，pytest 不联网、不花钱
docs/                ← ⭐ 路线图、概念对照、面试问答、深水区专题
```

后面长新模块时，**在 `app/` 里加子包**（如 `app/registry/`、`app/retrieval/`），不要再恢复 `src/` 或另开顶层目录。

## 分层原则（改代码前先看这条）

依赖只能从上往下，反向不成立：

```
server.py           （接入：HTTP + SSE + 页面，以后换 WebSocket、电话网关）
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
| `UnifiedToolHandler` + 5 类执行器 | `tools/registry.py` + `tools/gateway.py` | 保留思路，砍掉设备 / 视觉分支 |
| 12 个 LLM provider | `providers/openai_compat.py` | 先只留 OpenAI 兼容，覆盖 90% |
| 状态挂在 `Connection` 实例上 | `session.py` 的 dict | 可序列化 = 可多实例 = 可恢复 |
| WebSocket 音频通道 | `server.py` SSE | 接入层重写，内核不动 |

细节见 [`docs/02-从xiaozhi抽取.md`](docs/02-从xiaozhi抽取.md)。

## 文档

| 文件 | 内容 |
|---|---|
| [`docs/00-学习路线.md`](docs/00-学习路线.md) | ⭐ 总路线：现状盘点 + M1~M8 里程碑（目标 / 交付 / 验收）+ 不能违反的边界 |
| [`docs/01-概念对照.md`](docs/01-概念对照.md) | Runtime / LangGraph / 网关 / BFF / MCP 到底是什么，对应旧项目哪块 |
| [`docs/02-从xiaozhi抽取.md`](docs/02-从xiaozhi抽取.md) | 抽什么、扔什么、为什么不能直接复制 Connection |
| [`docs/03-面试问答.md`](docs/03-面试问答.md) | 十个必问题 + 用本项目作答的版本 |
| [`docs/04-企业架构与方案.md`](docs/04-企业架构与方案.md) | 设备侧 / App 侧的分层、主流技术选型、2026 框架版图 |
| [`docs/05-三个深水区.md`](docs/05-三个深水区.md) | 打断一致性、工具结果回灌、provider 抽象与降级 |
| [`docs/06-五周精读计划.md`](docs/06-五周精读计划.md) | 按天读旧项目代码的 5 周计划（和 00 的动手线并行） |

`docs/assets/` 放旧项目的流程图：`chat-flow.drawio`（`chat()` 六段主线）、`conn-lifecycle.drawio`（连接生命周期）、`asr-to-text-execution-model.drawio`（音频到文本），都可用 draw.io 打开。

## 常用命令

```bash
make init       # 建 .env + 装依赖
make serve      # Web + SSE 服务
make test       # pytest（不联网）
make lint       # ruff
make check      # lint + test
```

## 下一步

按 [`docs/00-学习路线.md`](docs/00-学习路线.md) 走，当前在 **M4**：工具执行统一走网关（参数校验、范围校验、高风险同会话确认、幂等、调用审计），下一站 M5 检查点与恢复。
