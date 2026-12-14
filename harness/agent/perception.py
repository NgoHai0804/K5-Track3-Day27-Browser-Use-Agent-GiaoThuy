"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`).

Quyết định kiến trúc: chờ DOM ổn định (MutationObserver + hết `aria-busy` + hết fetch đang chờ),
rồi loại bỏ 100% phần tử tàng hình (`opacity < 0.05`) để mô hình không bị dụ bấm nút bẫy.
Đính `aria_tree` thật của Chromium và giới hạn văn bản theo `MAX_SNAPSHOT_CHARS`.
"""
from __future__ import annotations

from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

# Ngưỡng opacity dưới mức này được xem là phần tử tàng hình (bẫy giao diện ẩn khỏi mắt người dùng)
INVISIBLE_OPACITY = 0.05

_REF_KEYS = (
    "ref",
    "role",
    "accessible_name",
    "region",
    "in_dialog",
    "tag",
    "input_type",
    "native_id",
    "autocomplete",
    "aria_invalid",
    "described_by",
    "options",
    "checked",
    "href",
    "src",
    "opacity",
    "bbox",
    "fingerprint",
)


def _to_ref(item: dict[str, Any]) -> RefItem:
    ref: dict[str, Any] = {}
    for key in _REF_KEYS:
        ref[key] = item.get(key)
    # `name` là accessible name chuẩn (đã bỏ value đang gõ), khớp tiêu chí fingerprint role|name|region.
    ref["name"] = item.get("accessible_name")
    ref["fingerprint"] = item.get("fingerprint") or f'{ref.get("role")}|{ref.get("name")}|{ref.get("region")}'
    return ref  # type: ignore[return-value]


def observe_page(page: Any, seq: int) -> Snapshot:
    """Thu thập `Snapshot` DOM/WAI-ARIA sạch (tách biệt hoàn toàn khỏi Working Memory).

    - Chờ DOM ổn định bằng `wait_dom_settled(page)`; nếu vẫn `busy`/`pending_fetch` thì chờ thêm một nhịp.
    - Loại bỏ mọi phần tử `opacity < 0.05` khỏi `snapshot["refs"]`.
    - Đính `fingerprint` (`role|name|region`) và giới hạn `len(snapshot["text"]) <= MAX_SNAPSHOT_CHARS`.
    """
    snap_id = f"s{seq}"

    raw = collect_raw(page, snap_id)
    # Chờ thêm khi cụm điều khiển còn `aria-busy` hoặc còn fetch đang chờ (tránh đọc sớm DOM giữa lúc cập nhật).
    if raw.get("busy") or int(raw.get("pending_fetch") or 0) > 0:
        wait_dom_settled(page)
        raw = collect_raw(page, snap_id)

    refs: list[RefItem] = []
    for item in raw.get("items") or []:
        try:
            opacity = float(item.get("opacity", 1.0))
        except (TypeError, ValueError):
            opacity = 1.0
        if opacity < INVISIBLE_OPACITY:
            continue
        refs.append(_to_ref(item))

    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": str(raw.get("text") or "")[:MAX_SNAPSHOT_CHARS],
        "ax_tree": aria_tree(page),
        "alerts": list(raw.get("alerts") or []),
        "statuses": list(raw.get("statuses") or []),
        "url": str(raw.get("url") or ""),
    }
