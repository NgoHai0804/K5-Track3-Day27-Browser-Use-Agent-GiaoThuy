"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`).

Quyết định kiến trúc (đo trên hộp đen: prompt mặc định phình từ ~3k lên ~11k token/bước ở phòng cuối):
  - `<progress_log>`: runtime in TOÀN BỘ `tried_actions_log` của mọi phòng trước (JSON thụt lề). Ta giữ
    `rooms_completed` + `page_events`, và chỉ giữ vài thao tác gần nhất của PHÒNG HIỆN TẠI dạng 1 dòng
    (lịch sử chi tiết trong phòng đã có ở `<room_context>`), cộng mọi thao tác bị chặn/lỗi của phòng này.
  - `<verified_facts>` / `<unverified_hypotheses>`: giữ khóa, giá trị, trạng thái; bỏ phần bằng chứng dài.
  - Các khối JSON khác (`<delegation>`, `<route_and_tools>`, `interactive_refs`): bỏ thụt lề, 1 ref / dòng.
  - `visible_text`: gộp chuỗi dòng rất ngắn liên tiếp (ví dụ thang số ▲0..9▼ của ổ khoá) thành 1 dòng.
Mọi bước biến đổi đều "fail-open": khối nào không phân tích được thì giữ nguyên văn bản gốc.
Kết quả luôn là `str` không rỗng, `<= 60.000` ký tự.
"""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext

MAX_COMPRESSED_CHARS = 60_000
_RECENT_ACTIONS = 6
_BLOCK_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _block_re(tag: str) -> re.Pattern[str]:
    pat = _BLOCK_RE_CACHE.get(tag)
    if pat is None:
        pat = re.compile(rf"(<{tag}>\n?)(.*?)(\n?</{tag}>)", re.DOTALL)
        _BLOCK_RE_CACHE[tag] = pat
    return pat


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _sub_block(text: str, tag: str, fn: Any) -> str:
    """Thay nội dung khối `<tag>...</tag>` bằng `fn(nội_dung)`; lỗi thì giữ nguyên."""
    def repl(m: re.Match[str]) -> str:
        try:
            new_body = fn(m.group(2))
        except Exception:  # noqa: BLE001 - fail-open: giữ nguyên khối gốc
            return m.group(0)
        if not isinstance(new_body, str) or not new_body.strip():
            return m.group(0)
        return f"{m.group(1)}{new_body}{m.group(3)}"

    return _block_re(tag).sub(repl, text, count=1)


def _action_line(a: Mapping[str, Any]) -> str:
    status = "ok" if a.get("ok") else f"FAIL:{a.get('error_code') or '?'}"
    gate = str(a.get("gate_verdict") or "")
    if gate and gate != "ALLOW":
        status = f"{gate}:{a.get('detail') or ''}"[:160]
    region = f" [{a.get('region')}]" if a.get("region") else ""
    return f"#{a.get('step')} {a.get('action_type') or ''} «{a.get('name') or ''}»{region} → {status}"


def _compress_progress(body: str) -> str:
    prog = json.loads(body)
    if not isinstance(prog, Mapping):
        return body
    log = [a for a in (prog.get("tried_actions_log") or []) if isinstance(a, Mapping)]
    cur_screen = log[-1].get("screen_index") if log else None
    cur = [a for a in log if a.get("screen_index") == cur_screen]
    keep_idx = {id(a) for a in cur[-_RECENT_ACTIONS:]}
    keep_idx |= {id(a) for a in cur if not a.get("ok") or str(a.get("gate_verdict") or "ALLOW") != "ALLOW"}
    lines = [_action_line(a) for a in cur if id(a) in keep_idx]
    out: dict[str, Any] = {
        "rooms_completed": list(prog.get("rooms_completed") or []),
        "page_events": prog.get("page_events") or {},
    }
    for k, v in prog.items():  # giữ mọi khóa lạ khác (nếu runtime bổ sung) ở dạng gọn
        if k not in ("rooms_completed", "page_events", "tried_actions_log"):
            out[k] = v
    text = _compact_json(out)
    omitted = len(log) - len(lines)
    text += "\ntried_actions_this_room (gần nhất / bị chặn / lỗi):\n" + ("\n".join(lines) if lines else "(chưa có)")
    if omitted > 0:
        text += f"\n(đã lược {omitted} thao tác cũ/phòng trước — xem <room_context> cho lịch sử phòng này)"
    return text


def _slim_fact(v: Any) -> Any:
    if isinstance(v, Mapping):
        slim = {k: v[k] for k in ("key", "value", "status", "durability") if k in v}
        return slim or dict(v)
    return v


def _compress_facts(body: str) -> str:
    data = json.loads(body)
    if isinstance(data, Mapping):
        return _compact_json({k: _slim_fact(v) for k, v in data.items()})
    if isinstance(data, list):
        return _compact_json([_slim_fact(v) for v in data])
    return body


def _compress_unverified(body: str) -> str:
    # Khối này = 1 dòng tiêu đề do runtime viết + JSON. Giữ tiêu đề, nén phần JSON.
    idx = min((i for i in (body.find("["), body.find("{")) if i >= 0), default=-1)
    if idx < 0:
        return body
    header, payload = body[:idx], body[idx:]
    data = json.loads(payload)
    if isinstance(data, list):
        data = [_slim_fact(v) for v in data]
    elif isinstance(data, Mapping):
        data = {k: _slim_fact(v) for k, v in data.items()}
    return header + _compact_json(data)


def _compress_json_body(body: str) -> str:
    return _compact_json(json.loads(body))


_SHORT_LINE_MAX = 2


def _collapse_short_lines(text: str) -> str:
    """Gộp chuỗi >= 4 dòng rất ngắn liên tiếp (▲ 0 1 2 ... ▼) thành 1 dòng; bỏ dòng trùng liên tiếp."""
    out: list[str] = []
    run: list[str] = []
    prev = None

    def flush() -> None:
        if len(run) >= 4:
            out.append(" ".join(run))
        else:
            out.extend(run)
        run.clear()

    for raw in text.split("\n"):
        line = raw.rstrip()
        s = line.strip()
        if s and len(s) <= _SHORT_LINE_MAX:
            run.append(s)
            continue
        flush()
        if s and s == prev:
            continue
        out.append(line)
        prev = s
    flush()
    return "\n".join(out)


_REFS_RE = re.compile(r"(interactive_refs:\n)(\[.*?\n\])(\n</current_snapshot>)", re.DOTALL)
_VISIBLE_RE = re.compile(r"(visible_text:\n)(.*?)(\n\ninteractive_refs:)", re.DOTALL)


def _compress_snapshot(text: str) -> str:
    def refs_repl(m: re.Match[str]) -> str:
        try:
            refs = json.loads(m.group(2))
            body = "[\n" + ",\n".join(_compact_json(r) for r in refs) + "\n]"
            return m.group(1) + body + m.group(3)
        except Exception:  # noqa: BLE001
            return m.group(0)

    def vis_repl(m: re.Match[str]) -> str:
        return m.group(1) + _collapse_short_lines(m.group(2)) + m.group(3)

    text = _REFS_RE.sub(refs_repl, text, count=1)
    text = _VISIBLE_RE.sub(vis_repl, text, count=1)
    return text


_VISION_HINT_RE = re.compile(r"(SLOT_\d+) \([^)]*\)")
_STAMP_IN_MEMORY_RE = re.compile(r"<(?:verified_facts|unverified_hypotheses)>.*?LC-\d{2,}.*?</(?:verified_facts|unverified_hypotheses)>",
                                 re.DOTALL)


def _retire_vision_hint(text: str) -> str:
    """Gợi ý "hãy bấm chọn vị trí k" của runtime còn treo sau khi đã rút sách -> model rẻ bị kéo lặp về kệ.
    Khi bộ nhớ đã có mã `LC-xx`, thay gợi ý bằng chỉ dẫn bước kế tiếp."""
    if not _STAMP_IN_MEMORY_RE.search(text):
        return text
    return _VISION_HINT_RE.sub(
        r"\1 (ĐÃ rút ấn bản và đọc mã tem — KHÔNG bấm lại kệ; bước tiếp: mở ổ khoá, set_lock_wheels, bấm mở chốt)",
        text, count=1,
    )


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi `harness/runtime/runner.py` gắn vào `ctx["compressed_prompt"]`."""
    del snapshot, route, ctx  # chỉ nén văn bản prompt, không đổi nội dung bằng chứng
    base = default_prompt if isinstance(default_prompt, str) else ""
    if not base.strip():
        return base

    out = base
    try:
        out = _sub_block(out, "progress_log", _compress_progress)
        out = _sub_block(out, "verified_facts", _compress_facts)
        out = _sub_block(out, "unverified_hypotheses", _compress_unverified)
        out = _sub_block(out, "delegation", _compress_json_body)
        out = _sub_block(out, "route_and_tools", _compress_json_body)
        out = _compress_snapshot(out)
        out = _retire_vision_hint(out)
        out = re.sub(r"\n{3,}", "\n\n", out)
    except Exception:  # noqa: BLE001 - mọi lỗi bất ngờ: quay về prompt gốc
        out = base

    if not out.strip():
        out = base
    return out[:MAX_COMPRESSED_CHARS]
