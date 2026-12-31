"""Web 层离线测试：Gradio 构建 + 每会话独立 Agent + 真流式 + 错误兜底。

需要安装 gradio（pip install gradio）；未安装时自动跳过。无需 API Key。
运行: python test_web.py
"""
import io
import sys
import types

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

try:
    import gradio  # noqa: F401
except ImportError:
    print("[跳过] 未安装 gradio，Web 层测试不执行")
    sys.exit(0)

import web.app as webapp
from agent.agent import CodeReviewAgent
from agent.memory import Memory
from agent.tools.base import ToolRegistry
from agent.tools.code_executor import RunPythonTool


class ToolCallLLM:
    """第一次返回工具调用，第二次返回最终回答（模拟 ReAct 两步）。"""

    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools=None, temperature=0.2):
        self.calls += 1
        if self.calls == 1:
            fn = types.SimpleNamespace(name="run_python_code", arguments='{"code": "print(42)"}')
            tc = types.SimpleNamespace(id="call_1", function=fn)
            return types.SimpleNamespace(role="assistant", content=None, tool_calls=[tc])
        return types.SimpleNamespace(role="assistant", content="审查完成：42 验证通过。", tool_calls=None)


class BrokenLLM:
    def chat(self, messages, tools=None, temperature=0.2):
        raise RuntimeError("模拟 LLM 故障")


def make_agent(llm):
    reg = ToolRegistry()
    reg.register(RunPythonTool())
    agent = CodeReviewAgent(llm=llm, memory=Memory(system_prompt="s"), tool_registry=reg)
    import threading
    agent._web_lock = threading.Lock()
    return agent


# 1. Gradio 界面可构建
demo = webapp.build_ui()
deps = getattr(demo, "dependencies", None) or demo.config.get("dependencies", [])
assert len(deps) >= 4
print(f"[通过] Gradio 构建（gradio {gradio.__version__}，事件依赖 {len(deps)} 个）")

# 2. 空消息拦截
_, hist, _ = webapp.user_send("   ", [], None)
assert hist == []
print("[通过] 空消息拦截")

# 3. 流式输出：先 yield 工具进度，最后 yield 完整回答；会话 Agent 独立创建
webapp.create_agent = lambda: make_agent(ToolCallLLM())
history = [{"role": "user", "content": "审查 print(42)"}]
outputs = list(webapp.bot_reply(history, None))
assert len(outputs) >= 2, "应有中间进度 + 最终回答至少两帧"
mid_hist, mid_agent = outputs[0]
assert "工具调用" in mid_hist[-1]["content"] and "正在分析" in mid_hist[-1]["content"]
final_hist, final_agent = outputs[-1]
assert "审查完成" in final_hist[-1]["content"] and "42" in final_hist[-1]["content"]
assert mid_agent is final_agent and final_agent is not None
print(f"[通过] 真流式输出（{len(outputs)} 帧，含工具进度）")

# 4. 两个会话互不共享记忆
_, agent_a = outputs[-1]
outputs_b = list(webapp.bot_reply([{"role": "user", "content": "另一个会话"}], None))
agent_b = outputs_b[-1][1]
assert agent_a is not agent_b
assert len(agent_a.memory.history) > 0 and len(agent_b.memory.history) > 0
assert agent_a.memory.history is not agent_b.memory.history
print("[通过] 每会话独立 Agent")

# 5. 错误兜底：LLM 故障转为友好提示而非异常
webapp.create_agent = lambda: make_agent(BrokenLLM())
outputs_err = list(webapp.bot_reply([{"role": "user", "content": "触发故障"}], None))
assert "未能完成" in outputs_err[-1][0][-1]["content"]
print("[通过] 错误兜底")

# 6. 清空会话
hist_cleared, agent_cleared = webapp.clear_session(agent_a)
assert hist_cleared == [] and len(agent_cleared.memory.history) == 0
print("[通过] 清空会话")

print("\nWeb 层全部 6 项测试通过 ✔")