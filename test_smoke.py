"""冒烟测试：验证工具系统、记忆模块与安全边界（零第三方依赖，无需 API Key）。

运行: python test_smoke.py
（openai 为延迟导入，未安装也能跑全部离线用例）
"""
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import py_compile
import pathlib

# 1. 语法检查所有模块
for f in pathlib.Path(".").rglob("*.py"):
    if ".venv" not in str(f):
        py_compile.compile(str(f), doraise=True)
print("[通过] 语法检查")

# 2. 工具注册表
from agent.tools.file_reader import ListFilesTool, ReadFileTool
from agent.tools.code_executor import RunPythonTool
from agent.tools.base import ToolRegistry

reg = ToolRegistry()
reg.register(ListFilesTool())
reg.register(ReadFileTool())
reg.register(RunPythonTool())
names = [t["function"]["name"] for t in reg.schemas()]
assert names == ["list_files", "read_file", "run_python_code"], names
print(f"[通过] 工具注册: {names}")

# 3. list_files
r1 = reg.execute("list_files", '{"directory": "."}')
assert "agent" in r1 and "main.py" in r1
print("[通过] list_files")

# 4. read_file（带行号）
r2 = reg.execute("read_file", '{"path": "examples/buggy_demo.py"}')
assert "   1 |" in r2
print("[通过] read_file")

# 5. read_file 异常路径
r2b = reg.execute("read_file", '{"path": "不存在.py"}')
assert r2b.startswith("错误")
print("[通过] read_file 错误处理")

# 6. 代码执行：正常输出
r3 = reg.execute("run_python_code", '{"code": "print(21*2)"}')
assert "42" in r3 and "退出码] 0" in r3
print("[通过] run_python_code 正常执行")

# 7. 代码执行：除零错误复现（验证 Bug 场景）
r4 = reg.execute("run_python_code", '{"code": "print(1/0)"}')
assert "ZeroDivisionError" in r4
print("[通过] run_python_code 捕获异常")

# 8. 工具 JSON 参数解析失败
r5 = reg.execute("run_python_code", "{bad json}")
assert "解析失败" in r5
print("[通过] 工具参数容错")

# 9. Memory 裁剪逻辑
from agent.memory import Memory

m = Memory(system_prompt="sys", max_messages=4)
for i in range(6):
    m.add({"role": "user", "content": f"msg{i}"})
msgs = m.get_messages()
assert msgs[0]["role"] == "system" and len(msgs) == 5
assert msgs[1]["content"] == "msg2"
print("[通过] Memory 裁剪")

# 10. Memory 裁剪后首条不能是 tool 消息
m2 = Memory(system_prompt="sys", max_messages=3)
m2.add({"role": "user", "content": "q1"})
m2.add({"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "x", "arguments": "{}"}}]})
m2.add({"role": "tool", "tool_call_id": "1", "content": "r1"})
m2.add({"role": "tool", "tool_call_id": "2", "content": "r2"})
m2.add({"role": "assistant", "content": "done"})
msgs2 = m2.get_messages()
assert msgs2[1]["role"] != "tool"
print("[通过] Memory 裁剪协议安全")

# 11. Agent 循环防死（mock LLM，不调真实 API）
from agent.agent import CodeReviewAgent


class MockLLM:
    def chat(self, messages, tools=None, temperature=0.2):
        class M:
            role = "assistant"
            content = "最终回答"
            tool_calls = None

        return M()


agent = CodeReviewAgent(llm=MockLLM(), memory=Memory(system_prompt="s"), tool_registry=reg)
assert agent.run("测试") == "最终回答"
agent.reset()
print("[通过] Agent 循环（Mock LLM）")

# 12. 执行沙箱：敏感环境变量不传入子进程
import os
import tempfile

os.environ["DASHSCOPE_API_KEY"] = "sk-smoke-test-secret"
r6 = reg.execute("run_python_code", '{"code": "import os; print(os.environ.get(\'DASHSCOPE_API_KEY\', \'<absent>\'))"}')
assert "<absent>" in r6 and "sk-smoke-test-secret" not in r6, f"环境变量泄露: {r6}"
print("[通过] 执行沙箱环境变量净化")

# 13. 执行沙箱：高频输出被限流，不会撑爆内存/上下文
r7 = reg.execute("run_python_code", '{"code": "print(\'x\' * 100000)"}')
assert len(r7) < 8000, f"输出未被截断: {len(r7)} 字符"
print("[通过] 执行沙箱输出限流")

# 14. 文件工具：路径白名单拦截越界读取
with tempfile.TemporaryDirectory() as outside:
    secret = os.path.join(outside, "secret.py")
    with open(secret, "w", encoding="utf-8") as f:
        f.write("KEY = 1")
    jailed = ReadFileTool(allowed_roots=[os.path.abspath(".")])
    r8 = jailed.execute(secret)
    assert r8.startswith("错误") and "允许范围" in r8, f"越界读取未被拦截: {r8}"
    jailed_list = ListFilesTool(allowed_roots=[os.path.abspath(".")])
    r8b = jailed_list.execute(outside)
    assert r8b.startswith("错误"), f"越界列目录未被拦截: {r8b}"
print("[通过] 文件工具路径白名单")

# 15. read_file 分页读取
paged = ReadFileTool()
r9 = paged.execute("examples/buggy_demo.py", start_line=1, max_lines=5)
assert "   1 |" in r9 and "   6 |" not in r9 and "start_line=6" in r9
r9b = paged.execute("examples/buggy_demo.py", start_line=6, max_lines=5)
assert "   6 |" in r9b
print("[通过] read_file 分页读取")

# 16. Memory：token 预算裁剪 + 当前轮完整保留 + 协议合法
m3 = Memory(system_prompt="sys", max_messages=100, max_tokens=200)
m3.add({"role": "user", "content": "旧问题" + "长" * 3000})
m3.add({"role": "assistant", "content": "旧回答" + "长" * 3000})
m3.add({"role": "user", "content": "当前问题"})
msgs3 = m3.get_messages()
assert msgs3[0]["role"] == "system"
assert msgs3[-1]["content"] == "当前问题"
assert sum(len(m.get("content") or "") for m in msgs3) < 4000, "token 预算裁剪未生效"
assert msgs3[1]["role"] == "user"
print("[通过] Memory token 预算裁剪")

# 17. Memory：超长工具结果入库截断
m4 = Memory(system_prompt="sys")
m4.add({"role": "tool", "tool_call_id": "1", "content": "a" * 50000})
assert len(m4.history[-1]["content"]) < 25000 and "截断" in m4.history[-1]["content"]
print("[通过] Memory 工具结果截断")

print("\n全部 17 项冒烟测试通过 ✔")
