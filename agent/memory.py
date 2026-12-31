"""上下文记忆：维护多轮对话历史，按 token 预算裁剪早期轮次以控制上下文规模。

优化点：
- 旧版按消息条数裁剪，单条大文件读取（200KB）即可撑爆上下文；
  现改为「条数上限 + token 预算」双重约束，估算基于字符数（代码/中文混合场景保守取 1/3）；
- 工具结果入库时截断（保留头尾），防止单次 read_file 占满预算；
- 裁剪永远保留「最后一条 user 消息及其之后的当前轮」，保证协议完整；
- 历史部分裁剪后清理头部孤儿 tool / 不完整 tool_calls 组，
  确保发送给 LLM 的序列符合 OpenAI 协议（tool 必有前置 tool_calls）。
"""
import json

# 单条工具结果入库上限（字符）；超出保留头尾，LLM 可用 read_file 分页参数补读
TOOL_RESULT_CAP = 20000
TOOL_RESULT_HEAD = 16000
TOOL_RESULT_TAIL = 3000


def estimate_tokens(message: dict) -> int:
    """粗略估算一条消息的 token 数：字符数 / 3 + 固定开销。

    对英文代码偏保守（实际约 4 字符/token），对中文偏激进（约 1.5 字符/token），
    取 3 作为混合场景的折中，宁可少发一点也不超上下文。
    """
    text = message.get("content") or ""
    total = len(text)
    for call in message.get("tool_calls") or []:
        total += len(call.get("function", {}).get("arguments") or "")
        total += len(call.get("function", {}).get("name") or "")
    return total // 3 + 8


class Memory:
    """对话记忆管理。

    保存 system 提示 + 对话轮次；超过条数上限或 token 预算时，
    从最早的历史开始裁剪，但完整保留当前轮（最后一条 user 及其之后）。
    """

    def __init__(self, system_prompt: str, max_messages: int = 40,
                 max_tokens: int = 28000, tool_result_cap: int = TOOL_RESULT_CAP):
        self.system_message = {"role": "system", "content": system_prompt}
        self.max_messages = max_messages
        self.max_tokens = max_tokens
        self.tool_result_cap = tool_result_cap
        self.history: list[dict] = []

    def add(self, message):
        """追加一条消息（dict 或 OpenAI Message 对象均可），超长工具结果自动截断。"""
        if not isinstance(message, dict):
            message = self._message_to_dict(message)
        if message.get("role") == "tool":
            content = message.get("content") or ""
            if len(content) > self.tool_result_cap:
                message = {
                    **message,
                    "content": (
                        content[:TOOL_RESULT_HEAD]
                        + f"\n…[结果过长已截断，原始共 {len(content)} 字符；"
                        "read_file 支持 start_line/max_lines 分页补读]…\n"
                        + content[-TOOL_RESULT_TAIL:]
                    ),
                }
        self.history.append(message)

    def get_messages(self) -> list[dict]:
        """返回发送给 LLM 的消息列表（system + 裁剪后的历史 + 完整当前轮）。"""
        msgs = self.history
        if len(msgs) > self.max_messages:
            msgs = msgs[-self.max_messages:]

        # 定位当前轮起点：最后一条 user 消息；当前轮必须完整保留
        last_user = -1
        for i in range(len(msgs) - 1, -1, -1):
            if msgs[i].get("role") == "user":
                last_user = i
                break
        if last_user < 0:
            # 窗口内没有 user（极端裁剪）：至少保证协议合法
            return [self.system_message] + self._clean_protocol(msgs)

        head, tail = msgs[:last_user], msgs[last_user:]
        budget = self.max_tokens - estimate_tokens(self.system_message)
        budget -= sum(estimate_tokens(m) for m in tail)

        kept: list[dict] = []
        for message in reversed(head):
            cost = estimate_tokens(message)
            if budget - cost < 0:
                break  # 预算不足即停止（当前轮在 tail 中，不受影响）
            kept.append(message)
            budget -= cost
        kept.reverse()

        return [self.system_message] + self._clean_protocol(kept) + tail

    @staticmethod
    def _clean_protocol(items: list[dict]) -> list[dict]:
        """清理窗口头部的协议孤儿：

        - 首条 tool 消息（其 assistant/tool_calls 已被裁掉）→ 丢弃；
        - 首条 assistant 带 tool_calls 但后续 tool 响应不全 → 丢弃（随后继续清理孤儿 tool）；
        - 首条为 user、普通 assistant 或完整的 tool_calls 组 → 合法，停止。
        """
        items = list(items)
        while items:
            first = items[0]
            role = first.get("role")
            if role == "tool":
                items.pop(0)
                continue
            if role == "assistant" and first.get("tool_calls"):
                expected = {call.get("id") for call in first["tool_calls"]}
                found = set()
                j = 1
                while j < len(items) and items[j].get("role") == "tool":
                    found.add(items[j].get("tool_call_id"))
                    j += 1
                if expected <= found:
                    break
                items.pop(0)
                continue
            break
        return items

    def clear(self):
        """清空对话历史，开启新一轮会话。"""
        self.history = []

    @staticmethod
    def _message_to_dict(message) -> dict:
        """将 OpenAI SDK 的 Message 对象转为可序列化 dict。"""
        result = {"role": message.role, "content": message.content or ""}
        if getattr(message, "tool_calls", None):
            result["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in message.tool_calls
            ]
        return result

    def dump(self) -> str:
        """导出会话记录（JSON 字符串），便于调试与展示。"""
        return json.dumps([self.system_message] + self.history,
                          ensure_ascii=False, indent=2)