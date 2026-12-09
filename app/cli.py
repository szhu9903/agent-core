"""命令行 REPL —— 验证内核最快的方式。

    uv run python -m app.cli              # 读 .env 里的模型配置
    uv run python -m app.cli --steps 3    # 临时压一轮步数上限

命令：
    /reset   清空当前会话（保留 system prompt）
    /tools   看已注册的工具
    /quit    退出
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from .cancel import CancelToken
from .config import Settings, build_loop
from .session import Session
from .trace import JsonlSink, TraceRecorder, traced_events


async def _repl(max_steps: int | None) -> None:
    settings = Settings()
    loop = build_loop(settings)
    if max_steps:
        loop.max_steps = max_steps

    trace_sink = JsonlSink(settings.agent_trace_path)

    print(f"agent-core · {settings.agent_model} · max_steps={loop.max_steps} · /quit 退出")
    print(f"工具：{', '.join(loop.registry.names()) or '（无）'}")
    print(f"trace：{settings.agent_trace_path}\n")

    session = Session()
    while True:
        try:
            line = input("你 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            continue
        if line in ("/quit", "/exit"):
            return
        if line == "/reset":
            session.reset()
            print("（会话已清空）")
            continue
        if line == "/tools":
            for spec in loop.registry.schemas():
                fn = spec["function"]
                print(f"  {fn['name']}: {fn['description']}")
            print()
            continue

        cancel = CancelToken()
        recorder = TraceRecorder(session_id=session.id, sink=trace_sink)
        print("AI > ", end="", flush=True)
        async for event in traced_events(loop.run(session, line, cancel=cancel), recorder):
            if event.type == "text":
                print(event.data["text"], end="", flush=True)
            elif event.type == "step" and event.data["step"] > 1:
                print(f"\n     [第 {event.data['step']} 轮] ", end="", flush=True)
            elif event.type == "tool_call":
                print(f"\n     → {event.data['name']}({event.data['arguments']})", flush=True)
            elif event.type == "tool_result":
                flag = "ok" if event.data["ok"] else "fail"
                print(f"     ← [{flag}] {event.data['content']}", flush=True)
            elif event.type == "error":
                print(f"\n     [错误] {event.data['message']}", flush=True)
            elif event.type == "done":
                tokens = event.data.get("usage", {}).get("total_tokens", 0)
                print(
                    f"\n     [{event.data['reason']} · {event.data['steps']} 轮 · "
                    f"{event.data['tool_used'] and '用过工具' or '未用工具'} · "
                    f"{tokens} tok]\n"
                )


def main() -> None:
    parser = argparse.ArgumentParser(description="agent-core CLI")
    parser.add_argument("--steps", type=int, default=None, help="覆盖 max_steps")
    args = parser.parse_args()

    try:
        asyncio.run(_repl(args.steps))
    except RuntimeError as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
