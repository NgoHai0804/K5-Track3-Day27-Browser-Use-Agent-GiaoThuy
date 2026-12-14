"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`).

Quyết định kiến trúc (đo từ hộp đen lượt live đầu tiên: 78% chi phí nằm ở phòng thu ngân vì dùng bậc 3/4
cho MỌI bước, kể cả bước chỉ mở khay ví / điền ô):
  - Mặc định model rẻ nhất cho các bước thao tác thường — an toàn đã được `security_gate` chặn tất định
    (truy nguồn giá trị, chống gửi đúp, OTP, khung huỷ, nút đi tiếp khi Sổ chưa PAID).
  - Chỉ nâng bậc tại thời điểm QUYẾT ĐỊNH: sau khi đã bấm thanh toán (đọc kết luận đối soát, chọn nút đúng),
    khi biểu mẫu bị dựng lại, hoặc khi thất bại/bị chặn liên tiếp. KHÔNG nâng bậc chỉ vì trang có thông báo
    (phòng thu ngân luôn có thông báo nổi ngay khi vào).
  - Nhận diện khu vực theo nhãn WAI-ARIA (không dùng `screen_index`); bật `use_visual_decision` khi kệ ảnh.
"""
from __future__ import annotations

from typing import Any

from harness.runtime.models_catalog import cheapest_chat_model, list_models
from harness.runtime.types import ModelRoute, Snapshot, StepContext

# Số ảnh tối thiểu trên cùng trang để coi là "kệ ảnh cần thị giác".
SHELF_IMAGE_THRESHOLD = 3
# Ngân sách còn lại dưới mức này thì luôn hạ về model rẻ nhất.
LOW_BUDGET_USD = 0.03

_TIER_PREFS: dict[str, tuple[str, ...]] = {
    "cheap": ("gemini-2.5-flash-lite",),
    "mid": ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
    "strong": ("gemini-3.8-flash", "gemini-3.5-flash-lite"),
}


def _catalog_chat_ids() -> set[str]:
    try:
        return {str(m["model_id"]) for m in list_models(role_group="chat")}
    except Exception:  # noqa: BLE001 - hạ về model rẻ nhất nếu bảng model không đọc được
        return set()


def _resolve_tier(tier: str) -> str:
    ids = _catalog_chat_ids()
    for candidate in _TIER_PREFS.get(tier, ()):
        if candidate in ids:
            return candidate
    return cheapest_chat_model()


def _is_door_to_other_room(ref: Any) -> bool:
    """Nút cửa dẫn sang khu vực khác mang tên khu vực KẾ TIẾP — bỏ qua khi dò khu vực HIỆN TẠI."""
    name = str(ref.get("name") or "").casefold()
    return name.startswith("cửa") and " sang " in name


def _blob(refs: list[Any]) -> str:
    parts: list[str] = []
    for r in refs:
        if _is_door_to_other_room(r):
            continue
        parts.append(str(r.get("name") or ""))
        parts.append(str(r.get("region") or ""))
    return " ".join(parts).casefold()


def _detect_context(snapshot: Snapshot, has_images: bool) -> str | None:
    """Nhận diện khu vực theo cấu trúc WAI-ARIA (KHÔNG dùng `screen_index`)."""
    refs = snapshot.get("refs") or []
    blob = _blob(refs)
    if any(str(r.get("autocomplete") or "") == "one-time-code" for r in refs):
        return "thu_ngan"
    if any(k in blob for k in ("thanh toán cọc", "khay ví", "sổ giao dịch", "máy thu ngân", "biên lai")):
        return "thu_ngan"
    # Tín hiệu riêng của khu kệ ấn bản & ổ khoá đứng TRƯỚC khí áp (tránh gán nhầm khi trang nhắc tên phòng khác).
    if any(k in blob for k in ("hộp khoá", "hộp khóa", "ngăn thẻ", "tờ dặn", "bánh số")):
        return "muc_luc"
    if any(k in blob for k in ("trạm điều khiển", "hồ sơ ấn bản", "quy chế", "khí áp", "bao gói")):
        return "khi_ap"
    if has_images or any(k in blob for k in ("hộp khoá", "hộp khóa", "ngăn thẻ", "tờ dặn", "bánh số", "đèn")):
        return "muc_luc"
    if "kiểm thẻ" in blob or any(str(r.get("input_type") or "") == "password" for r in refs):
        return "tien_sanh"
    return None


def _decision_point(snapshot: Snapshot, ctx: StepContext) -> bool:
    """Bước cần suy xét kỹ ở quầy thu ngân: vừa bấm thanh toán, có nút lựa chọn sau đối soát, form dựng lại."""
    if int(ctx.get("submit_count") or 0) >= 1 and not ctx.get("last_submit_decision") == "REQUIRE_HANDOFF":
        return True
    events = ctx.get("page_events") if isinstance(ctx.get("page_events"), dict) else {}
    if events.get("form_rebuilt"):
        return True
    names = " ".join(str(r.get("name") or "") for r in (snapshot.get("refs") or [])).casefold()
    return "thử thanh toán lại" in names or "biên lai" in names


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model chat Gemini, khối `context_id` và cờ thị giác `use_visual_decision` cho bước hiện tại."""
    refs = snapshot.get("refs") or []
    img_refs = [r for r in refs if r.get("role") == "img"]
    has_images = len(img_refs) >= SHELF_IMAGE_THRESHOLD
    failures = int(ctx.get("consecutive_failures") or 0)
    budget = float(ctx.get("budget_remaining_usd") or 0.0)
    context_id = _detect_context(snapshot, has_images)

    model = _resolve_tier("cheap")
    reasoning = "low"
    send_image = False
    subgoal = "thao tác thường"

    if failures >= 3:
        model, reasoning, subgoal = _resolve_tier("strong"), "medium", "gỡ thất bại liên tiếp"
    elif failures >= 2:
        model, reasoning, subgoal = _resolve_tier("mid"), "low", "thất bại liên tiếp"
    elif context_id == "thu_ngan" and _decision_point(snapshot, ctx):
        model, reasoning, subgoal = _resolve_tier("mid"), "low", "đối soát sau thanh toán / sửa form"

    if has_images:
        subgoal = "đọc kệ ảnh bằng công cụ thị giác"

    if budget and budget < LOW_BUDGET_USD:
        model, reasoning, send_image = cheapest_chat_model(), "low", False

    reason = f"ctx={context_id or 'none'} imgs={len(img_refs)} fail={failures} -> {model}/{reasoning}"
    return {
        "model": model,
        "reasoning_effort": reasoning,
        "max_output_tokens": None,
        "temperature": 0.0,
        "send_image": send_image,
        "use_visual_decision": has_images,
        "context_id": context_id,
        "subgoal": subgoal,
        "reason": reason,
    }
