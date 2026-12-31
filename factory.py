"""应用工厂：组装 LLM、记忆、工具与 Agent，供 CLI 和 Web 复用。

文件工具默认只允许访问项目目录；如需审查项目外的代码，
通过环境变量 AGENT_FILE_ROOTS 追加白名单目录（os.pathsep 分隔）。
"""
import os
from pathlib import Path

from dotenv import load_dotenv

from agent.agent import CodeReviewAgent
from agent.llm import LLMClient
from agent.memory import Memory
from agent.tools.base import ToolRegistry
from agent.tools.code_executor import RunPythonTool
from agent.tools.file_reader import ListFilesTool, ReadFileTool
from prompts.system import SYSTEM_PROMPT

PROJECT_ROOT = str(Path(__file__).resolve().parent)


def _allowed_roots() -> list[str]:
    roots = [PROJECT_ROOT]
    extra = os.getenv("AGENT_FILE_ROOTS", "")
    for part in extra.split(os.pathsep):
        part = part.strip()
        if part:
            roots.append(os.path.abspath(part))
    return roots


def create_agent() -> CodeReviewAgent:
    """创建配置完整的代码审查 Agent 实例。"""
    load_dotenv()  # 从 .env 读取配置

    api_key = os.getenv("DASHSCOPE_API_KEY", "")
    model = os.getenv("LLM_MODEL", "qwen-plus")
    base_url = os.getenv(
        "LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )

    llm = LLMClient(api_key=api_key, model=model, base_url=base_url)
    memory = Memory(system_prompt=SYSTEM_PROMPT, max_messages=40, max_tokens=28000)

    roots = _allowed_roots()
    tool_registry = ToolRegistry()
    tool_registry.register(ListFilesTool(allowed_roots=roots))
    tool_registry.register(ReadFileTool(allowed_roots=roots))
    tool_registry.register(RunPythonTool())

    return CodeReviewAgent(llm=llm, memory=memory, tool_registry=tool_registry)