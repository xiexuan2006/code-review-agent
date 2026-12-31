"""LLM 客户端封装：基于 OpenAI 兼容接口调用通义千问，带指数退避重试。

优化点：
- 区分可重试错误（429/5xx/网络）与不可重试错误（400/401/403 等），
  后者立即抛出，避免无效等待并保留真实错误信息；
- 显式设置请求超时（SDK 默认 600s 过长）；
- 关闭 SDK 内置重试，避免与外层重试叠加放大请求次数；
- 退避加入随机抖动，降低并发场景下的同步重试风暴；
- OpenAI 依赖延迟导入：未安装 openai 时仍可导入本模块做离线测试。
"""
import random
import time

DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_MODEL = "qwen-plus"
REQUEST_TIMEOUT_SECONDS = 60


class LLMClient:
    """通义千问 LLM 客户端（OpenAI 兼容模式）。"""

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL,
                 base_url: str = DEFAULT_BASE_URL, max_retries: int = 3):
        if not api_key:
            raise ValueError("API Key 不能为空，请在 .env 中配置 DASHSCOPE_API_KEY")
        from openai import OpenAI  # 延迟导入，离线测试无需安装 openai

        self.client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=REQUEST_TIMEOUT_SECONDS,
            max_retries=0,  # 重试统一由本类管理，避免双层叠加
        )
        self.model = model
        self.max_retries = max_retries

    def chat(self, messages: list, tools: list | None = None, temperature: float = 0.2):
        """调用 LLM，仅对可重试错误按指数退避重试。

        Args:
            messages: OpenAI 格式的消息列表
            tools: 工具的 JSON Schema 定义列表
            temperature: 生成温度，代码审查场景用低温度保证稳定

        Returns:
            助手消息对象（可能包含 content 或 tool_calls）
        """
        last_error = None
        for attempt in range(self.max_retries):
            try:
                kwargs = {
                    "model": self.model,
                    "messages": messages,
                    "temperature": temperature,
                }
                if tools:
                    kwargs["tools"] = tools
                response = self.client.chat.completions.create(**kwargs)
                return response.choices[0].message
            except Exception as e:
                last_error = e
                if not self._retryable(e):
                    raise RuntimeError(f"LLM 调用失败（不可重试）: {e}") from e
                if attempt < self.max_retries - 1:
                    wait = 2 ** attempt + random.uniform(0, 0.5)
                    print(f"[LLM] 第 {attempt + 1} 次调用失败: {e}，{wait:.1f}s 后重试")
                    time.sleep(wait)
        raise RuntimeError(
            f"LLM 调用在 {self.max_retries} 次尝试后仍失败: {last_error}"
        ) from last_error

    @staticmethod
    def _retryable(error: Exception) -> bool:
        """429/5xx/网络类错误可重试；4xx（鉴权、参数、上下文超限等）不可重试。"""
        status = getattr(error, "status_code", None)
        if status is None:
            return True  # 连接/超时等无状态码错误
        return status == 429 or status >= 500