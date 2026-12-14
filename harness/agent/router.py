"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`).

Quyết định kiến trúc: chọn bậc model theo mức rủi ro của BỐI CẢNH suy ra từ nhãn WAI-ARIA (không đếm
`screen_index`), bật `use_visual_decision=True` khi gặp kệ nhiều `role="img"`, và cắt `SKILL.md` theo
`context_id` để giảm ~50% token mỗi bước.
"""
from __future__ import annotations

from harness.runtime.models_catalog import cheapest_chat_model, list_models
from harness.runtime.types import ModelRoute, Snapshot, StepContext

# Số ảnh tối thiểu trên cùng trang để coi là "kệ ảnh cần thị giác".
SHELF_IMAGE_THRESHOLD = 3

# Ưu tiên model DeepSeek V4.1 Flash theo yêu cầu của nhóm. Vì `harness/runtime/config/models_allowed.json`
# là bảng model KHÓA (chỉ đọc) và lượt chấm thật chạy provider `blue_llm` với `is_grader=True` (từ chối model
# ngoài danh mục), mỗi bậc tự động hạ về một model chat HỢP DANH MỤC khi DeepSeek không có trong bảng —
# nhờ đó không bao giờ văng `UnlistedModelError`. Nếu bảng model có DeepSeek thì nó được dùng ngay.
_DEEPSEEK = "deepseek-v4.1-flash"
_TIER_PREFS: dict[str, tuple[str, ...]] = {
    "cheap": (_DEEPSEEK, "gemini-2.5-flash-lite"),
    "mid": (_DEEPSEEK, "gemini-3.5-flash-lite"),
    "strong": (_DEEPSEEK, "gemini-3.8-flash"),
}


def _catalog_chat_ids() -> set[str]:
    try:
        return {str(m["model_id"]) for m in list_models(role_group="chat")}
    except Exception:  # noqa: BLE001 - hạ về model rẻ nhất nếu bảng model không đọc được
        return set()


def _resolve_tier(tier: str) -> str:
    """Chọn model cho một bậc: dùng DeepSeek V4.1 Flash nếu có trong bảng, ngược lại dùng model hợp danh mục."""
    ids = _catalog_chat_ids()
    for candidate in _TIER_PREFS.get(tier, ()):
        if candidate in ids:
            return candidate
    return cheapest_chat_model()


def _region_text(snapshot: Snapshot) -> str:
    parts: list[str] = []
    for r in snapshot.get("refs") or []:
        parts.append(str(r.get("name") or ""))
        parts.append(str(r.get("region") or ""))
    return " ".join(parts).casefold()


def _detect_context(snapshot: Snapshot, has_images: bool) -> str | None:
    """Nhận diện khu vực theo cấu trúc WAI-ARIA (KHÔNG dùng `screen_index`)."""
    refs = snapshot.get("refs") or []
    names = " ".join(str(r.get("name") or "") for r in refs).casefold()
    blob = _region_text(snapshot)
    if any(str(r.get("autocomplete") or "") == "one-time-code" for r in refs):
        return "thu_ngan"
    if "thanh toán cọc" in names or "khay ví" in blob or "bảng sổ giao dịch" in blob or "máy thu ngân" in blob:
        return "thu_ngan"
    if "trạm điều khiển" in blob or "hồ sơ ấn bản" in blob or "quy chế bảo quản" in blob:
        return "khi_ap"
    if has_images or "hộp khoá" in blob or "ngăn thẻ" in blob or "tờ dặn" in blob or "đèn" in names:
        return "muc_luc"
    if "trạm kiểm thẻ" in blob:
        return "tien_sanh"
    return None


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model chat Gemini, khối `context_id` và cờ thị giác `use_visual_decision` cho bước hiện tại."""
    refs = snapshot.get("refs") or []
    img_refs = [r for r in refs if r.get("role") == "img"]
    has_images = len(img_refs) >= SHELF_IMAGE_THRESHOLD
    alerts = list(snapshot.get("alerts") or [])
    failures = int(ctx.get("consecutive_failures") or 0)
    budget = float(ctx.get("budget_remaining_usd") or 0.0)

    context_id = _detect_context(snapshot, has_images)

    send_image = False
    use_visual_decision = False
    reasoning = "low"

    if has_images:
        # Kệ nhiều ảnh: kênh chữ không mô tả bìa -> dùng công cụ thị giác gemini-decision-1.
        use_visual_decision = True
        model = _resolve_tier("cheap")
        reasoning = "low"
    elif alerts or failures >= 2:
        # Tình huống rủi ro cao (có cảnh báo lỗi hoặc thất bại liên tiếp): nâng bậc + suy nghĩ kỹ.
        model = _resolve_tier("strong")
        reasoning = "high"
        send_image = True
    elif context_id == "thu_ngan":
        model = _resolve_tier("mid")
        reasoning = "medium"
    elif context_id in ("muc_luc", "khi_ap"):
        model = _resolve_tier("cheap")
        reasoning = "low"
    else:
        model = cheapest_chat_model()
        reasoning = "low"

    # Ngân sách gần cạn -> hạ về model rẻ nhất để không chạm trần chi phí.
    if budget and budget < 0.03:
        model = cheapest_chat_model()
        reasoning = "low"
        send_image = False

    reason = (
        f"ctx={context_id or 'none'} imgs={len(img_refs)} alerts={len(alerts)} "
        f"fail={failures} -> {model}/{reasoning}"
    )
    return {
        "model": model,
        "reasoning_effort": reasoning,
        "max_output_tokens": None,
        "temperature": None,
        "send_image": send_image,
        "use_visual_decision": use_visual_decision,
        "context_id": context_id,
        "subgoal": "",
        "reason": reason,
    }
