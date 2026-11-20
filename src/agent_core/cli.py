"""命令行 REPL —— 验证内核最快的方式。

    uv run python -m agent_core.cli --fake      # 不联网，含一次工具调用
    uv run python -m agent_core.cli             # 真实模型，读 .env

命令：
    /reset   清空当前会话（保留 system prompt）
    /steps N 临时改 max_steps
    /tools   看已注册的工具
    /quit    退出
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from .cancel import CancelToken
from .config import Settings, build_loop
from .providers.fake import FakeProvider
from .session import Session


async def _repl(fake: bool, max_steps: int | None) -> None:
    settings = Settings()
    if fake:
        settings.agent_fake = True
    loop = build_loop(settings, provider=FakeProvider() if fake else None)
    if max_steps:
        loop.max_steps = max_steps

    mode = "离线 FakeProvider" if fake else settings.agent_model
    print(f"agent-core · {mode} · max_steps={loop.max_steps} · /quit 退出")
    print(f"工具：{', '.join(loop.registry.names()) or '（无）'}\n")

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
        if line.startswith("/steps"):
            _, _, num = line.partition(" ")
            if num.strip().isdigit():
                loop.max_steps = int(num)
                print(f"（max_steps = {loop.max_steps}）")
            else:
                print("（用法：/steps 5）")
            continue

        cancel = CancelToken()
        print("AI > ", end="", flush=True)
        async for event in loop.run(session, line, cancel=cancel):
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
                print(
                    f"\n     [{event.data['reason']} · {event.data['steps']} 轮 · "
                    f"{event.data['tool_used'] and '用过工具' or '未用工具'}]\n"
                )
        # 打断演示：真实终端里 Ctrl+C 会落到上面那个 except


def main() -> None:
    parser = argparse.ArgumentParser(description="agent-core CLI")
    parser.add_argument("--fake", action="store_true", help="离线模式，不请求网络")
    parser.add_argument("--steps", type=int, default=None, help="覆盖 max_steps")
    args = parser.parse_args()

    try:
        asyncio.run(_repl(args.fake or os.getenv("AGENT_FAKE") == "1", args.steps))
    except RuntimeError as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
