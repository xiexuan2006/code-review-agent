"""代码执行工具：在受限子进程中运行 Python 代码，验证 Bug 是否真实存在。

安全边界（优化后）：
- 子进程环境变量白名单净化：DASHSCOPE_API_KEY 等敏感变量不会传入执行环境，
  阻断「提示注入 → 读取环境变量 → 外传密钥」链路；
- 每次执行在独立临时目录（cwd）中进行， stray 文件写入落在沙箱目录内并被清理；
- 通过 runner 对 stdout/stderr 限流：恶意高频输出不会撑爆内存；
- 代码长度上限 + 执行超时 + 输出截断。

注意：这仍是子进程级隔离（非容器），无法防御所有恶意行为（如网络访问）。
仅用于本地学习演示；公网部署请改用容器级沙箱并禁用网络。
"""
import os
import shutil
import subprocess
import sys
import tempfile

from .base import Tool

TIMEOUT_SECONDS = 15
MAX_OUTPUT = 5000  # 返回给 LLM 的输出截断上限，防止撑爆上下文
MAX_CODE = 20000  # 单次提交代码长度上限
STREAM_CAP = 20000  # runner 内单流输出上限（字符），超出部分丢弃

# 子进程可见的环境变量白名单（大写比较）。绝不包含任何 API Key / 凭据类变量。
SAFE_ENV_KEYS = {
    "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "PATHEXT",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    "LANG", "LC_ALL", "PYTHONIOENCODING", "HOME", "USERPROFILE",
}

# runner：限流 stdout/stderr 后执行用户代码。
# 用 compile(src, 用户文件名) 保证异常 traceback 的行号仍指向用户代码。
_RUNNER = '''import sys, io, traceback

CAP = {cap}

class _Cap(io.TextIOBase):
    def __init__(self, underlying):
        self._u = underlying
        self._n = 0
        self.cut = False
    def write(self, s):
        if self._n >= CAP:
            self.cut = True
            return len(s)
        room = CAP - self._n
        if len(s) > room:
            s = s[:room]
            self.cut = True
        self._n += len(s)
        return self._u.write(s)
    def flush(self):
        self._u.flush()

sys.stdout = _Cap(sys.stdout)
sys.stderr = _Cap(sys.stderr)

_path = sys.argv[1]
try:
    with open(_path, encoding="utf-8") as _f:
        _src = _f.read()
    exec(compile(_src, _path, "exec"), {"__name__": "__main__", "__file__": _path})
except SystemExit:
    raise
except BaseException:
    traceback.print_exc()
    sys.exit(1)
'''.replace("{cap}", str(STREAM_CAP))


class RunPythonTool(Tool):
    """执行 Python 代码片段并返回 stdout/stderr（环境变量已净化）。"""

    name = "run_python_code"
    description = (
        "在独立子进程中执行一段 Python 代码，返回标准输出与错误信息。"
        "用途：验证审查中发现的 Bug 是否真实存在（如运行报错、复现除零等），"
        "或运行小的测试脚本验证推断。每次执行是独立的，变量不会保留。"
        "执行环境已隔离：不含任何 API Key 等敏感环境变量。"
        "注意：只运行纯计算的最小复现脚本，不要访问文件系统、网络或环境变量。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "要执行的 Python 代码（纯计算最小复现）"},
        },
        "required": ["code"],
    }

    def execute(self, code: str) -> str:
        if not isinstance(code, str) or not code.strip():
            return "错误：code 不能为空"
        if len(code) > MAX_CODE:
            return f"错误：代码过长（{len(code)} 字符 > {MAX_CODE}），请精简为最小复现脚本"

        sandbox = tempfile.mkdtemp(prefix="cr_sandbox_")
        snippet_path = os.path.join(sandbox, "snippet.py")
        runner_path = os.path.join(sandbox, "_runner.py")
        try:
            with open(snippet_path, "w", encoding="utf-8") as f:
                f.write(code)
            with open(runner_path, "w", encoding="utf-8") as f:
                f.write(_RUNNER)

            env = {k: v for k, v in os.environ.items() if k.upper() in SAFE_ENV_KEYS}
            result = subprocess.run(
                [sys.executable, runner_path, snippet_path],
                capture_output=True,
                text=True,
                timeout=TIMEOUT_SECONDS,
                encoding="utf-8",
                errors="replace",
                env=env,
                cwd=sandbox,
            )
            output = result.stdout or ""
            if result.stderr:
                output += "\n[stderr]\n" + result.stderr
            output += f"\n[退出码] {result.returncode}"
        except subprocess.TimeoutExpired:
            output = f"错误：代码执行超时（>{TIMEOUT_SECONDS}s），已终止"
        finally:
            shutil.rmtree(sandbox, ignore_errors=True)

        if len(output) > MAX_OUTPUT:
            output = output[:MAX_OUTPUT] + f"\n...(输出过长，已截断，共 {len(output)} 字符)"
        return output or "（无输出）"