"""CLI 入口：命令行方式与代码审查 Agent 对话。

优化点：实时打印工具调用进度（不再长时间无反馈）；异常兜底更宽，REPL 不中断。
"""
import sys

from factory import create_agent


def main():
    print("=" * 60)
    print("  代码审查 Agent (Code Review Agent) - CLI 模式")
    print("  输入代码文件路径或直接粘贴代码，Agent 将进行审查")
    print("  命令: /clear 清空会话 | /quit 退出")
    print("=" * 60)

    try:
        agent = create_agent()
    except ValueError as e:
        print(f"\n初始化失败: {e}")
        sys.exit(1)

    def on_step(stage, detail):
        if stage == "tool_call":
            print(f"  🔧 {detail[:200]}", flush=True)

    while True:
        try:
            user_input = input("\n你 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见！")
            break
        if not user_input:
            continue
        if user_input == "/quit":
            print("再见！")
            break
        if user_input == "/clear":
            agent.reset()
            print("会话已清空。")
            continue

        print("\nAgent 思考中...\n")
        try:
            answer = agent.run(user_input, on_step=on_step)
            print(answer)
        except KeyboardInterrupt:
            print("\n[已中断本次回答]")
        except Exception as e:  # noqa: BLE001 - REPL 兜底，保持会话可用
            print(f"[错误] {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()