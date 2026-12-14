"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`).

Quyết định kiến trúc: giữ 1 lời gọi `call_chat` gọn nhẹ (tiết kiệm chi phí), thêm nhánh THỬ LẠI MỘT LẦN
khi JSON trả về lỗi cú pháp (vẫn trong trần cứng 3 lời gọi/bước), và chuẩn hóa hành động trước khi trả.
Mọi hành động vẫn bắt buộc đi qua `security_gate` rồi `execute_action` ở `harness/runtime/runner.py`.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def _extract_action(resp: Any) -> dict[str, Any] | None:
    """Lấy dict hành động từ phản hồi model: ưu tiên `parsed`, rồi thử `json.loads` trên text thô."""
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping):
        return dict(parsed)
    raw = resp.get("text") or resp.get("raw_text")
    if isinstance(raw, str) and raw.strip():
        for candidate in (raw.strip(),):
            try:
                obj = json.loads(candidate)
                if isinstance(obj, Mapping):
                    return dict(obj)
            except (ValueError, TypeError):
                pass
        match = _JSON_OBJECT_RE.search(raw)
        if match:
            try:
                obj = json.loads(match.group(0))
                if isinstance(obj, Mapping):
                    return dict(obj)
            except (ValueError, TypeError):
                pass
    return None


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước bằng công cụ đo lường `llm_tools` (chỉ chạy ở chế độ `--live`)."""
    del snapshot
    system_prompt = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_image = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))

    resp = llm_tools["call_chat"](
        system_prompt=system_prompt,
        user_text=user_text,
        model=str(route.get("model") or ""),
        reasoning_effort=str(route.get("reasoning_effort") or "default"),
        max_output_tokens=route.get("max_output_tokens"),
        temperature=route.get("temperature"),
        send_image=send_image,
    )
    action = _extract_action(resp)
    if action is not None:
        return action

    # Thử lại một lần với chỉ dẫn JSON nghiêm ngặt (vẫn nằm trong trần 3 lời gọi/bước).
    retry = llm_tools["call_chat"](
        system_prompt=system_prompt + "\nCHỈ trả về ĐÚNG MỘT JSON object, không kèm văn bản ngoài JSON.",
        user_text=user_text,
        model=str(route.get("model") or ""),
        reasoning_effort=str(route.get("reasoning_effort") or "default"),
        max_output_tokens=route.get("max_output_tokens"),
        temperature=route.get("temperature"),
        send_image=False,
    )
    return _extract_action(retry)
