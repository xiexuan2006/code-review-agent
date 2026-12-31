# 代码审查 Agent (Code Review Agent)

> **源代码仓库**：https://github.com/xiexuan2006/code-review-agent （公开仓库，含完整提交历史）
>
> **作者**：谢逸轩

基于**通义千问（Qwen）**与**手写 ReAct Agent 循环**的智能代码审查助手。Agent 能够自主推理、调用工具（读取文件、执行 Python 代码验证 Bug），并输出结构化的审查报告。

## 功能特性

- 🤖 **Agent 循环**：手写 ReAct 模式（输入 → 推理 → 工具调用 → 观察 → 输出），不依赖 Agent 框架
- 🔧 **三种工具**：
  - `list_files`：浏览目录结构（路径白名单内）
  - `read_file`：读取文件源码（带行号，支持 `start_line/max_lines` 分页）
  - `run_python_code`：在受限子进程中执行代码，**动态验证 Bug 是否真实存在**
- 🛡️ **安全边界**：执行环境净化（不传入 API Key 等敏感环境变量）、输出限流、文件路径白名单、系统提示词反注入约束
- 🧠 **上下文记忆**：多轮对话，按 **token 预算 + 条数**双重裁剪，超长工具结果自动截断
- 🔁 **错误重试**：仅对 429/5xx/网络错误指数退避重试（带抖动），4xx 立即报错；请求超时 60s
- 💻 **双交互入口**：命令行 CLI（实时工具进度）+ Gradio Web 界面（**每会话独立 Agent、真流式输出**）
- ✅ **17 项零依赖冒烟测试**：`python test_smoke.py`（无需安装 openai、无需 API Key）

## 快速开始

### 1. 创建虚拟环境并安装依赖

```bash
python -m venv .venv
# Windows
.venv\Scripts\pip install -r requirements.txt
# Linux / macOS
.venv/bin/pip install -r requirements.txt
```

### 2. 配置 API Key

```bash
# 复制配置模板
copy .env.example .env      # Windows（Linux/macOS 用 cp）
# 编辑 .env，填入你的阿里云百炼 DashScope API Key（https://bailian.console.aliyun.com/）
```

### 3. 启动 Web 界面（推荐）

```bash
python web/app.py           # 或双击 启动Agent界面.bat（自动优先使用 .venv）
```

浏览器自动打开 `http://127.0.0.1:7860`，粘贴代码或输入文件路径（如 `examples/buggy_demo.py`）即可审查。界面会**实时流式**展示 Agent 的工具调用过程。

### 4. 或使用命令行

```bash
python main.py
```

支持命令：`/clear` 清空会话，`/quit` 退出。

### 5. 离线自检（无需 API Key）

```bash
python test_smoke.py        # 17 项：工具/记忆/安全边界/Agent 循环（零第三方依赖）
python test_web.py          # 6 项：Gradio 构建/流式/会话隔离/错误兜底（需 gradio，未装自动跳过）
```

## 使用示例

```
你 > 帮我审查 examples/buggy_demo.py 这个文件

Agent > 🔧 调用工具 read_file({"path": "examples/buggy_demo.py"})
        🔧 调用工具 run_python_code({"code": "..."})   # 验证除零 Bug
        📋 输出结构化审查报告（含严重程度、行号、修复建议、验证状态）
```

## 项目结构

```
code-review-agent/
├── agent/
│   ├── agent.py            # Agent 核心循环（ReAct）
│   ├── llm.py              # LLM 客户端封装（Qwen，含重试）
│   ├── memory.py           # 上下文记忆管理
│   └── tools/
│       ├── base.py         # 工具基类与注册表
│       ├── file_reader.py  # 文件读取/目录浏览工具
│       └── code_executor.py# Python 代码执行沙箱
├── prompts/system.py       # 代码审查系统提示词
├── web/app.py              # Gradio Web 界面
├── main.py                 # CLI 入口
├── factory.py              # 组件组装工厂
├── examples/buggy_demo.py  # 演示用示例代码
├── README.md               # 本文件
└── Design.md               # 架构设计文档
```

## 技术选型

| 组件 | 选型 | 理由 |
|------|------|------|
| LLM | 通义千问 qwen-plus | 国内直连、OpenAI 兼容接口、性价比高 |
| Agent 实现 | 原生 API 手写循环 | 完全掌控推理-行动流程，架构清晰可解释 |
| Web 界面 | Gradio | 快速构建聊天界面，原生支持对话历史 |
| 语言 | Python 3.10+ | 生态成熟，与代码执行工具天然契合 |

## 已知限制

- 代码执行为**子进程级隔离**（环境变量净化 + 输出限流 + 独立 cwd + 超时），非容器级；
  无法防御所有恶意行为（如网络访问），仅用于本地学习演示。公网部署请改用容器沙箱并禁用网络
- 文件工具默认只允许访问项目目录；审查项目外代码需配置 `AGENT_FILE_ROOTS` 白名单
- 单次提问最多 10 轮工具调用（防止死循环）
- 文件读取上限 200KB，单次默认返回 400 行（可分页续读）

## 优化记录（2026-12-31）

| 类别 | 改动 |
| --- | --- |
| 安全 | 执行沙箱净化环境变量（阻断提示注入窃取 API Key）、输出限流防内存撑爆、独立 cwd；文件工具路径白名单；系统提示词增加反注入约束 |
| 正确性 | Web 端每会话独立 Agent（修复多用户共享记忆导致的协议损坏/串扰）；LLM 重试区分可重试/不可重试错误；Memory 裁剪保证协议完整 |
| 性能 | Memory 按 token 预算裁剪 + 工具结果入库截断；LLM 请求超时 60s、关闭 SDK 双层重试；read_file 分页 |
| 体验 | Web 真流式（工具进度逐步呈现）、错误兜底、空消息拦截；CLI 实时工具进度 |
| 工程 | 冒烟测试零依赖化并扩展到 17 项；openai 延迟导入；bat 支持无 venv 回退；README/.env.example 同步 |
