"""Gradio Web 界面：与代码审查 Agent 聊天，实时展示工具调用过程。

优化点：
- 每个浏览器会话持有独立 Agent（gr.State），多用户/多标签页不再共享记忆，
  避免并发写入同一 Memory 导致消息序列损坏与会话串扰；
- 真流式：工具调用进度通过 generator 逐步 yield 到界面，不再等全部跑完才显示；
- 错误兜底：LLM/工具异常转为友好提示，而不是 Gradio 通用报错弹窗；
- 空消息拦截、会话内串行锁，避免同一会话并发请求交错。
"""
import inspect
import queue
import sys
import threading
from pathlib import Path

import gradio as gr

# 直接运行本文件时，把项目根目录加入模块搜索路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from factory import create_agent

# 演示用的示例代码（含典型 Bug），可一键填入
SAMPLE_CODE = '''import os

def get_user_data(user_id):
    users = {"1": "Alice", "2": "Bob"}
    return users[user_id]

def divide(a, b):
    return a / b

def read_config(path):
    f = open(path)
    data = f.read()
    return data

password = "admin123"
print(divide(10, 0))
'''

TITLE = "🔍 代码审查 Agent"
DESCRIPTION = (
    "基于通义千问 + 手写 ReAct Agent 循环的代码审查助手。"
    "支持：粘贴代码 / 指定文件路径审查，自动调用工具读取文件、"
    "执行 Python 代码验证 Bug，输出结构化审查报告。"
)


def _new_agent():
    agent = create_agent()
    agent._web_lock = threading.Lock()  # 同一会话内串行，防止记忆交错
    return agent


def _chatbot_kwargs() -> dict:
    """兼容 gradio 4.x/5.x（需显式 type='messages'）与 6.x（已移除该参数，默认 messages）。"""
    if "type" in inspect.signature(gr.Chatbot.__init__).parameters:
        return {"type": "messages"}
    return {}


def user_send(message, history, agent):
    if not message or not message.strip():
        return "", history, agent  # 拦截空消息，避免浪费 LLM 调用
    return "", history + [{"role": "user", "content": message}], agent


def bot_reply(history, agent):
    """流式回复：逐步 yield 工具进度，最后 yield 完整报告。"""
    if not history:
        yield history, agent
        return
    if agent is None:
        agent = _new_agent()
    message = history[-1]["content"]

    progress: queue.Queue = queue.Queue()

    def on_step(stage, detail):
        if stage == "tool_call":
            progress.put(f"🔧 **工具调用** {detail}")

    result = {}

    def worker():
        try:
            with agent._web_lock:
                result["answer"] = agent.run(message, on_step=on_step)
        except Exception as e:  # noqa: BLE001 - 界面兜底，向用户展示友好错误
            result["error"] = f"{type(e).__name__}: {e}"
        finally:
            progress.put(None)  # 结束哨兵

    threading.Thread(target=worker, daemon=True).start()

    steps = []
    while True:
        item = progress.get()
        if item is None:
            break
        steps.append(item)
        partial = "\n\n".join(steps) + "\n\n⏳ Agent 正在分析…"
        yield history + [{"role": "assistant", "content": partial}], agent

    if "error" in result:
        answer = f"⚠️ 本次审查未能完成：{result['error']}\n请稍后重试，或换一种更具体的提问方式。"
    else:
        answer = result.get("answer") or "（Agent 未返回内容）"
    content = ("\n\n".join(steps) + "\n\n---\n\n" if steps else "") + answer
    yield history + [{"role": "assistant", "content": content}], agent


def clear_session(agent):
    if agent is not None:
        agent.reset()
    return [], agent


def build_ui():
    with gr.Blocks(title=TITLE) as demo:
        gr.Markdown(f"# {TITLE}\n{DESCRIPTION}")
        # 每会话独立的 Agent 实例（None 表示尚未创建）
        agent_state = gr.State(None)

        with gr.Row():
            with gr.Column(scale=4):
                chatbot = gr.Chatbot(height=520, label="对话", **_chatbot_kwargs())
                msg = gr.Textbox(placeholder="粘贴代码或输入文件路径，例如：审查 examples/buggy_demo.py",
                                 label="输入", show_label=False)
                with gr.Row():
                    send_btn = gr.Button("发送", variant="primary")
                    clear_btn = gr.Button("清空会话")
            with gr.Column(scale=1):
                gr.Markdown("### 使用说明\n"
                            "1. 直接粘贴代码片段\n"
                            "2. 或输入项目内文件路径\n"
                            "3. Agent 会自动调用工具分析验证")
                fill_btn = gr.Button("填入示例代码")
                sample_box = gr.Textbox(label="示例代码", value=SAMPLE_CODE,
                                        lines=12, interactive=True)

        send_btn.click(user_send, [msg, chatbot, agent_state], [msg, chatbot, agent_state]) \
                .then(bot_reply, [chatbot, agent_state], [chatbot, agent_state])
        msg.submit(user_send, [msg, chatbot, agent_state], [msg, chatbot, agent_state]) \
           .then(bot_reply, [chatbot, agent_state], [chatbot, agent_state])
        clear_btn.click(clear_session, agent_state, [chatbot, agent_state])
        fill_btn.click(lambda s: s, sample_box, msg)

    return demo


if __name__ == "__main__":
    build_ui().launch(server_name="127.0.0.1", server_port=7860, inbrowser=True, show_error=True)