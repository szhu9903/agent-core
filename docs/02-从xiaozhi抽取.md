# 02 · 从 xiaozhi 抽取

> 旧项目路径：`/Users/zhushuaijie/MyData/esp32/xiaozhi-esp32-server`
> 核心文件：`main/xiaozhi-server/core/connection.py` 的 `chat()`

## 关键决策：不要复制 Connection

这是抽取时唯一真正重要的选择。

| 方案 | 做法 | 结果 |
|---|---|---|
| A | 把 `Connection.py` 复制过来，慢慢删语音相关 | 快 2 天，但 `sentence_id` / TTS 队列 / `client_abort` 会渗透进每个函数；两周后想砍 TTS 会发现砍不动——因为你分不清哪行是核心、哪行是语音 |
| B ✅ | 照着逻辑重写 200 行内核，语音适配放最外层 | 慢 2 天，但边界从第一天就是干净的 |

**选 B。** 理由很实在：逻辑已经读透了，重写的边际成本极低；而清理耦合的成本会随代码量一直涨。

## 抽什么（保留）

| 旧项目 | 本项目 | 为什么保留 |
|---|---|---|
| **Provider 工厂**：VAD/ASR/LLM/TTS/Memory/Intent 七件套，`selected_module` 一行切换 | `providers/base.py` + `openai_compat.py` | 这是「模型层防腐」的标准做法，换厂商只改一个文件 |
| **统一工具层**：`UnifiedToolHandler` 按 ToolType 分发 5 个执行器 | `tools/registry.py` + `executor.py` | "工具来源异构、执行入口统一"这个模式很值钱 |
| **工具结果的 Action 语义**：RESPONSE / REQLLM / ERROR / NONE | `ToolResult.ok` + 循环是否继续 | 本质是"这个工具结果要不要再过一遍模型" |
| **配置外置**：运行配置全从 manager-api 拉 | `config.py` 的 Settings | 多租户 / 多设备型号必需 |

## 扔什么（砍掉）

| 旧项目 | 为什么砍 |
|---|---|
| WebSocket 音频通道、VAD、ASR、TTS 队列 | 属于"换输入输出方式"，不是内核 |
| `UnifiedToolHandler` 里的 `DeviceMCPExecutor` / `DeviceIoTExecutor` / 视觉分支 | 设备专属，通用场景不存在 |
| `sentence_id` / `SentenceType.FIRST/LAST` | 语音播报的批次概念，纯文本没有 |
| `client_abort` 散落各处的标志位 | 换成 `CancelToken` 贯穿 |
| 12 个 LLM provider 各写一份 | 先只留 OpenAI 兼容（覆盖 90%） |

## 映射表

```
旧项目                                  本项目
─────────────────────────────────────────────────────────────
Connection.chat() 递归                   loop.py 的 for + max_steps
Connection 上的状态字段                   session.py 的 messages 列表
UnifiedToolHandler + 5 执行器            tools/registry.py + executor.py
core/providers/llm/*（12 个）            providers/openai_compat.py
handle_llm_function_call 的 Action 分支   ToolResult.ok + 是否 continue
client_abort / epoch                    cancel.py 的 CancelToken
websocket_server + receiveAudioHandle    server.py 的 SSE
asyncio.run_coroutine_threadsafe(...)    原生 await（不再跨线程）
```

## 五个不能丢的细节（都是踩过坑换来的）

这些是旧项目里"看起来像补丁、其实是正确设计"的部分。重写时如果漏掉，会重新踩一遍。

### 1. `pre_content` 必须和 `tool_calls` 在同一条消息里

模型可能先说了半句"我查一下"再调工具。**这半句必须和 tool_calls 合并在同一条 `assistant` 消息**，拆成两条会破坏 OpenAI 协议约束。

```python
# loop.py::_assistant_with_calls
{"role": "assistant", "content": text or None, "tool_calls": [...]}
```

### 2. `arguments` 是分片下发的，必须累加

`id` 和 `name` 只在第一个分片出现（后续是 `None`），所以用"非 None 才覆盖"；`arguments` 每个分片都是片段，必须 `+=`。

```python
if chunk.id:    slot["id"] = chunk.id       # 覆盖
if chunk.name:  slot["name"] = chunk.name   # 覆盖
if chunk.arguments: slot["arguments"] += chunk.arguments   # 累加
```

写错了会拼出非法 JSON，然后工具调用静默失败。

### 3. 工具失败也要回灌给模型

不能静默（用户等到超时），也不能抛出去（整轮没了）。**错误是一种信息**，让模型自己决定重试还是道歉。

旧项目 `_handle_function_result` 的 `ERROR` / `NOTFOUND` 分支就是这个意思；本项目收敛到 `executor.py` 的返回值里。

### 4. 历史裁剪不能切出"孤立的 tool 消息"

OpenAI 协议要求 `tool_calls` 和 `tool` 消息成对。裁剪历史时如果起点正好落在一个 `tool` 消息上，下一次请求直接 400。

```python
# session.py::_tail
while start > 0 and msgs[start].get("role") == "tool":
    start -= 1     # 往前推到对应的 assistant
```

同理，用户在工具执行中途打断，会留下"有 tool_calls 没 tool 结果"的半条消息，需要 `_drop_dangling_tool_calls` 清理。

### 5. 纯工具轮次不要发"结束"信号

旧项目的坑最典型：`play_music` 是异步任务，要几秒后才开始推音频。如果这时候已经发了 TTS `stop`，设备立刻退出"播报中"，固件只解码"播报中"收到的音频帧——表现就是**有封面没声音**。

通用化后的等价问题：**别在工具还没跑完的时候告诉前端"这轮结束了"**。本项目的做法是 `done` 事件只在循环真正退出时发一次。

## 旧项目的流程图

`docs/assets/chat-flow.drawio`（可用 draw.io 打开）画的是 `chat()` 的六段主线：

```
入口 → A 复位状态 → B [depth==0?] → C 记忆+历史→LLM → D 流式消费
      → E [有工具调用?] → 执行 → 回 Action 分支 → 递归回 B
      → F 收尾（冲残句 → 写历史 → depth==0 发 LAST）
```

对照本项目的 `loop.py`：

| 旧图 | 本项目 |
|---|---|
| B 的 `depth == 0` 判断 | 消失了。`FIRST`/`LAST` 是语音批次概念，纯文本不需要 |
| C 的记忆查询 | 消失（本项目没做长期记忆，见 `00-学习路线.md` P0） |
| D 的流式消费大框 | `loop.py::_turn`，但只有三种分片，没有敏感过滤/情绪/攒句 |
| E 的四分支 Action | `if not calls: 结束 / else: 继续` |
| 递归回 B | `for` 循环的下一轮 |

**画这张图的价值**：它让你看清"哪些复杂度是语音带来的、哪些是 agent 本身带来的"。砍掉语音那部分，剩下的就是这个仓库。

## 为什么它不能当通用 agent 模板

| 层 | 旧项目 | 评价 |
|---|---|---|
| 接入 | WS 设备协议 + manager-api | 设备形态完整，缺对外 API |
| 网关 | 无独立网关，鉴权散在 Connection 里 | 企业必补 |
| Runtime | `Connection.chat()` 单 agent 循环 | 逻辑对，工程形态不对 |
| 工具 | 5 类执行器统一分发 + MCP | ⭐ 这块比大多数企业项目做得细 |
| 记忆 | provider 化，但 nomem 也能跑 | 只有会话级，无长期知识层 |
| 模型 | 12 个 LLM provider 配置化 | 标准做法 |
| 横切 | 基本空白 | 没 trace、没评测、没预算、没 HITL |

结论：**能当"语音设备的 agent runtime 模板"，不能当"通用 agent 模板"。** 判断标准是——你要做的是不是"语音硬件 + 调工具"。
