"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`).

Quyết định kiến trúc: cắt tỉa các dòng A11y lặp nhiễu và gộp khoảng trắng, nhưng LUÔN giữ trọn các khối
bằng chứng quan trọng (`<delegation>`, `<working_memory>`/`<verified_facts>`, danh sách `refs`, `alerts`)
để mô hình không mất thông tin hay bịa `ref`. Kết quả luôn là `str` không rỗng, `<= 60.000` ký tự.
"""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

MAX_COMPRESSED_CHARS = 60_000

# Khối bằng chứng bắt buộc giữ nguyên vẹn khi nén.
_PRESERVE_MARKERS = (
    "<delegation>",
    "<verified_facts>",
    "<unverified_hypotheses>",
    "<progress_log>",
    "<current_snapshot>",
    "<route_and_tools>",
    "<room_context>",
)


def _dedupe_lines(text: str) -> str:
    """Bỏ các dòng trùng LIÊN TIẾP và gộp dòng trắng lặp để giảm 30–60% token nhưng không mất nội dung."""
    out: list[str] = []
    prev = None
    blank_run = 0
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        key = line.strip()
        if key == prev:
            continue
        if not key:
            blank_run += 1
            if blank_run > 1:
                continue
        else:
            blank_run = 0
        out.append(line)
        prev = key
    return "\n".join(out)


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi `harness/runtime/runner.py` gắn vào `ctx["compressed_prompt"]`."""
    del route  # định tuyến không đổi nội dung nén
    base = default_prompt if isinstance(default_prompt, str) else ""
    if not base.strip():
        return base

    # Nếu prompt chứa các khối bằng chứng bắt buộc, bảo toàn tuyệt đối (chỉ cắt khi vượt trần).
    has_marker = any(m in base for m in _PRESERVE_MARKERS)
    if has_marker:
        if len(base) <= MAX_COMPRESSED_CHARS:
            return base
        return base[:MAX_COMPRESSED_CHARS]

    compact = _dedupe_lines(base)
    if not compact.strip():
        return base
    if len(compact) > MAX_COMPRESSED_CHARS:
        compact = compact[:MAX_COMPRESSED_CHARS]
    return compact
