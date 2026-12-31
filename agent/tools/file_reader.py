"""文件读取工具：读取文件内容、列出目录结构，供 Agent 审查项目代码。

安全边界（优化后）：
- 支持 allowed_roots 路径白名单：只允许读取/列出白名单目录内的内容，
  防止 Web 场景下被提示注入诱导读取磁盘任意文件（凭据、配置等）；
- read_file 支持 start_line/max_lines 分页，大文件可分段审查；
- 单文件大小上限、目录条目上限保持不变。
"""
import os

from .base import Tool

MAX_FILE_SIZE = 200 * 1024  # 单文件读取上限 200KB，防止撑爆上下文
MAX_LIST_ENTRIES = 100
DEFAULT_MAX_LINES = 400  # 单次读取默认行数上限，超出可用 start_line 续读

TEXT_SUFFIXES = {
    ".py", ".js", ".ts", ".java", ".go", ".c", ".cpp", ".h", ".rs",
    ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".html", ".css",
}


def _within_roots(path: str, roots: list[str] | None) -> bool:
    """路径是否落在白名单目录内（roots 为 None 时不限制，仅供本地 CLI 显式选择）。"""
    if not roots:
        return True
    target = os.path.normcase(os.path.realpath(path))
    for root in roots:
        root_resolved = os.path.normcase(os.path.realpath(root))
        try:
            if os.path.commonpath([target, root_resolved]) == root_resolved:
                return True
        except ValueError:
            continue  # 不同盘符（Windows）
    return False


class ListFilesTool(Tool):
    """列出目录下的文件与子目录。"""

    name = "list_files"
    description = (
        "列出指定目录下的文件和子目录（不递归）。用于了解项目结构，"
        "再配合 read_file 阅读具体文件。只能访问允许的项目目录。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "directory": {
                "type": "string",
                "description": "目录路径，'.' 表示当前目录",
            }
        },
        "required": ["directory"],
    }

    def __init__(self, allowed_roots: list[str] | None = None):
        self.allowed_roots = allowed_roots

    def execute(self, directory: str = ".") -> str:
        directory = os.path.abspath(directory)
        if not _within_roots(directory, self.allowed_roots):
            return f"错误：目录不在允许范围内: {directory}（仅限项目目录及白名单）"
        if not os.path.isdir(directory):
            return f"错误：目录不存在: {directory}"
        entries = sorted(os.listdir(directory))
        total = len(entries)
        if total > MAX_LIST_ENTRIES:
            entries = entries[:MAX_LIST_ENTRIES] + [f"...(共 {total} 条，仅显示前 {MAX_LIST_ENTRIES} 条)"]
        lines = []
        for name in entries:
            full = os.path.join(directory, name)
            tag = "[目录]" if os.path.isdir(full) else "[文件]"
            lines.append(f"{tag} {name}")
        return "\n".join(lines) or "（空目录）"


class ReadFileTool(Tool):
    """读取单个文本文件的内容（支持分页）。"""

    name = "read_file"
    description = (
        "读取指定文件的内容（仅支持文本文件，如 .py/.js/.md 等）。"
        "审查代码前先用本工具获取源码。大文件默认返回前 400 行，"
        "可用 start_line/max_lines 分页读取其余部分。只能访问允许的项目目录。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件相对或绝对路径"},
            "start_line": {"type": "integer", "description": "起始行号（从 1 开始），默认 1"},
            "max_lines": {"type": "integer", "description": "最多读取行数，默认 400"},
        },
        "required": ["path"],
    }

    def __init__(self, allowed_roots: list[str] | None = None):
        self.allowed_roots = allowed_roots

    def execute(self, path: str, start_line: int = 1, max_lines: int = DEFAULT_MAX_LINES) -> str:
        path = os.path.abspath(path)
        if not _within_roots(path, self.allowed_roots):
            return f"错误：路径不在允许范围内: {path}（仅限项目目录及白名单）"
        if not os.path.isfile(path):
            return f"错误：文件不存在: {path}"
        suffix = os.path.splitext(path)[1].lower()
        if suffix not in TEXT_SUFFIXES:
            return f"错误：不支持的文件类型 '{suffix}'（仅支持文本文件）"
        size = os.path.getsize(path)
        if size > MAX_FILE_SIZE:
            return f"错误：文件过大（{size} 字节 > {MAX_FILE_SIZE}），请拆分后审查"
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()

        try:
            start_line = max(1, int(start_line))
            max_lines = max(1, min(int(max_lines), 2000))
        except (TypeError, ValueError):
            return "错误：start_line/max_lines 必须是整数"

        all_lines = content.splitlines()
        total = len(all_lines)
        start = min(start_line, total + 1)
        selected = all_lines[start - 1:start - 1 + max_lines]
        end = start - 1 + len(selected)
        # 附带行号，方便 LLM 在审查意见中引用行号
        numbered = "\n".join(
            f"{i:>4} | {line}" for i, line in enumerate(selected, start)
        )
        range_note = f"第 {start}-{end} 行 / 共 {total} 行"
        if end < total:
            range_note += f"；继续读取请用 start_line={end + 1}"
        return f"文件 {path}（{size} 字节，{range_note}）内容如下：\n{numbered}"