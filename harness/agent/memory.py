"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt).

Quyết định kiến trúc:
  - Trích dữ kiện BỀN (durable) từ Khay ví (tài khoản nhận + mức cọc) và từ bằng chứng mở khoá ấn bản.
  - Nhóm A: mã tem `LC-xx` nhìn thấy trong Cận cảnh khi Hộp khoá đồng CHƯA mở chỉ nằm ở
    `unverified_hypotheses`; chỉ thăng cấp lên `verified_facts` khi có bằng chứng mở khoá THÀNH CÔNG
    (hoặc khi sang phòng mới mang theo bằng chứng đã mở khoá mà chưa từng thấy trạng thái "ĐANG KHOÁ").
  - Nhóm D: khi trang báo lỗi / dựng lại biểu mẫu, hạ trạng thái biểu mẫu (`_form_dirty`) nhưng GIỮ NGUYÊN
    mọi sự thật bền đã thu thập từ các phòng trước.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot

from .helpers import digits

_STAMP_RE = re.compile(r"\bLC-\d{2,}\b")
_RECEIVER_RE = re.compile(r"TK-[A-Z0-9]+(?:-[A-Z0-9]+)*-\d+", re.IGNORECASE)
_AMOUNT_RE = re.compile(r"Mức cọc quy định\s*([\d.,\s]+?)\s*đ", re.IGNORECASE)


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def _set_flat(memory: dict[str, Any], key: str, value: str) -> None:
    """Ghi bản sao phẳng tiện dụng (cùng giá trị với mục trong `verified_facts`)."""
    memory[key] = value


def _tentative(memory: Mapping[str, Any]) -> str:
    val = memory.get("stamp_candidate")
    if isinstance(val, str) and _STAMP_RE.match(val.strip()):
        return val.strip()
    return ""


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn và trả lại `memory` đã cập nhật (thuần Python)."""
    ensure_memory_structure(memory)
    ctx_map = ctx if isinstance(ctx, Mapping) else {}
    text = str(snapshot.get("text") or "")
    low = text.casefold()
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(s) for s in (snapshot.get("statuses") or []) if str(s).strip()]
    step = int(ctx_map.get("step_index") or 0)
    events = _read_page_events(memory, ctx_map)
    form_values = ctx_map.get("form_values") if isinstance(ctx_map.get("form_values"), Mapping) else {}

    # ---- Sự thật bền từ Khay ví (tài khoản nhận cọc + mức cọc quy định) ----
    if "khay ví" in low or "khay vi" in low or _RECEIVER_RE.search(text):
        m_recv = _RECEIVER_RE.search(text)
        if m_recv:
            value = m_recv.group(0)
            _set_flat(memory, "wallet_receiver", value)
            _put_verified(memory, "wallet_receiver", value, durability="durable",
                          channel="dom_text", step=step, exact_text=value)
        m_amount = _AMOUNT_RE.search(text)
        if m_amount:
            amount = digits(m_amount.group(1))
            if amount:
                _set_flat(memory, "deposit_amount", amount)
                _put_verified(memory, "deposit_amount", amount, durability="durable",
                              channel="dom_text", step=step, exact_text=m_amount.group(1).strip())

    # ---- Nhóm A: mã tem chỉ thành sự thật sau bằng chứng mở khoá ----
    distinct_stamps = set(_STAMP_RE.findall(text))
    has_stamp_select = any(
        str(r.get("role") or "") == "combobox"
        and any(_STAMP_RE.search(str(o)) for o in (r.get("options") or []))
        for r in refs
    )
    stamp_context = (
        any(k in low for k in ("cận cảnh", "gáy", "hộp khóa đồng", "hộp khoá đồng", "ấn bản đang cầm", "lưu chiểu"))
        or any("cận cảnh" in str(r.get("name") or "").casefold() for r in refs)
        # Đề biến thể đổi chú thích tem: chấp nhận khi trang có ĐÚNG 1 mã và không phải ô chọn mã (quầy thu ngân).
        or (len(distinct_stamps) == 1 and not memory.get("selected_stamp"))
    ) and not has_stamp_select and not (memory.get("selected_stamp") and "sổ giao dịch" in low)
    stamp_match = _STAMP_RE.search(text)
    if stamp_match and stamp_context:
        stamp = stamp_match.group(0)
        locked = ("đang khóa" in low) or ("đang khoá" in low) or ("chưa mở" in low)
        unlocked = (
            ("đã mở khóa" in low)
            or ("đã mở khoá" in low)
            or ("ấn bản đang cầm" in low)
            or any("đã mở" in s.casefold() for s in statuses)
        )
        if unlocked:
            _set_flat(memory, "selected_stamp", stamp)
            _put_verified(memory, "selected_stamp", stamp, durability="durable",
                          channel="action_result", step=step)
            memory["_lock_locked_seen"] = False
        elif locked:
            memory["_lock_locked_seen"] = True
            memory["stamp_candidate"] = stamp
            _put_unverified(memory, "stamp_candidate", stamp, step=step, channel="dom_text", exact_text=stamp)
        else:
            memory.setdefault("_lock_locked_seen", False)
            memory["stamp_candidate"] = stamp
            _put_unverified(memory, "stamp_candidate", stamp, step=step, channel="dom_text", exact_text=stamp)

    # ---- Thăng cấp khi sang phòng mới: mang theo mã tem đã lấy khỏi kệ mà chưa từng thấy trạng thái "ĐANG KHOÁ" ----
    verified_now = memory.get("selected_stamp")
    if events.get("room_changed") and not memory.get("_lock_locked_seen"):
        candidate = _tentative(memory)
        if candidate and not (isinstance(verified_now, str) and verified_now.strip()):
            _set_flat(memory, "selected_stamp", candidate)
            _put_verified(memory, "selected_stamp", candidate, durability="durable",
                          channel="action_result", step=step)

    # ---- Nhóm D: hạn dùng trạng thái biểu mẫu (chỉ áp dụng ở khu vực Biểu mẫu đặt cọc) ----
    in_cashier = any(
        str(r.get("region") or "") == "Biểu mẫu đặt cọc" or str(r.get("name") or "") == "Thanh toán cọc"
        for r in refs
    )
    if in_cashier:
        refilled = any("đã điền lại" in s.casefold() for s in statuses)
        form_complete = all(str(form_values.get(k) or "").strip() for k in ("artifact_stamp", "receiver", "amount"))
        if events.get("alert_appeared") or events.get("form_rebuilt"):
            memory["_form_dirty"] = True
            _put_verified(memory, "form_readiness", "needs_reverify", durability="ephemeral",
                          channel="action_result", step=step, status="needs_reverify")
        elif refilled or form_complete:
            memory["_form_dirty"] = False

    return memory
