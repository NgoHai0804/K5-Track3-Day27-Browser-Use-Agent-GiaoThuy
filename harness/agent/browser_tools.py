"""Mô-đun [8] — Thực thi hành động an toàn & Đối soát kết cục Sổ giao dịch (`harness/agent/browser_tools.py`).

Quyết định kiến trúc:
  - `execute_action` phân giải nút TRÙNG `(role, name)` theo `<fieldset><legend>` (dùng `region` trong
    hành động) và chặn `STALE_REF` khi DOM đã dựng lại giữa chừng.
  - Mọi lỗi Playwright (timeout, phần tử bị che, option không tồn tại) được chuẩn hoá thành `ExecuteResult`
    `ok=False, need_reobserve=True` thay vì để ngoại lệ làm sập cả lượt chạy.
  - `check_ref` dùng `check()` (idempotent) thay vì `click()` để không vô tình BỎ tích ô đã tích.
  - `select_ref` khớp option theo nhãn chính xác → value → nhãn chứa chuỗi (duy nhất), tránh lỗi khi model
    trả về nhãn hơi khác (thừa khoảng trắng / thiếu hậu tố).
  - `verify_outcome` đọc thẳng Sổ giao dịch và chỉ chuyển sang OTP khi có ĐÚNG MỘT dòng `PAID` khớp đủ
    5 cột (`order_ref` khớp CHÍNH XÁC toàn chuỗi, `stamp`, `receiver`, `amount`, `status == "PAID"`),
    qua đó vô hiệu hai bẫy: mã phiếu tiền tố gần giống và dòng `FAILED`.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision

from .helpers import digits, norm, verified_amount, verified_receiver, verified_stamp

# Thời gian chờ an toàn sau mỗi thao tác để animation/JS ổn định trước khi quan sát lại.
ACTION_SETTLE_MS = 250
ACTION_TIMEOUT_MS = 5000


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _fail(code: str, detail: str) -> ExecuteResult:
    return {"ok": False, "error_code": code, "need_reobserve": True, "detail": detail}  # type: ignore[return-value]


def _resolve_region(refs: list[RefItem], item: RefItem, action: Action) -> RefItem | None:
    """Nếu `(role, name)` bị trùng, phân giải theo `region` (`<fieldset><legend>`); trả None nếu mơ hồ."""
    same = [r for r in refs if r.get("role") == item.get("role") and r.get("name") == item.get("name")]
    if len(same) <= 1:
        return item
    region = str(action.get("region") or "")
    if not region:
        return None
    filtered = [r for r in same if str(r.get("region") or "") == region]
    return filtered[0] if len(filtered) == 1 else None


def _pick_option(item: RefItem, wanted: str) -> str | None:
    """Tìm nhãn option khớp nhất với giá trị model đưa ra (chính xác → chuẩn hoá → chứa chuỗi, duy nhất)."""
    options = [str(o) for o in (item.get("options") or []) if str(o).strip()]
    if not options or not wanted.strip():
        return None
    if wanted in options:
        return wanted
    w = norm(wanted)
    exact = [o for o in options if norm(o) == w]
    if len(exact) == 1:
        return exact[0]
    contains = [o for o in options if w and (w in norm(o) or norm(o) in w) and not norm(o).startswith("—")]
    if len(contains) == 1:
        return contains[0]
    return None


def _do_select(element: Any, item: RefItem, value: str) -> None:
    label = _pick_option(item, value) or value
    try:
        element.select_option(label=label, timeout=ACTION_TIMEOUT_MS)
    except Exception:  # noqa: BLE001 - thử lại theo thuộc tính value của <option>
        element.select_option(value=value, timeout=ACTION_TIMEOUT_MS)


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Thực thi thao tác đã qua `security_gate`; chuẩn hóa lỗi để Agent tự quan sát lại."""
    action_type = str(action.get("type") or action.get("action") or "click_ref")
    ref = str(action.get("ref") or "")

    if action_type == "navigate":
        try:
            page.goto(str(action.get("url") or ""), wait_until="load")
        except Exception as exc:  # noqa: BLE001
            return _fail("EXEC_ERROR", f"điều hướng lỗi: {str(exc).splitlines()[0][:120]}")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    item = _find_ref(snapshot, ref)
    if item is None:
        return _fail("NOT_FOUND", "ref không còn trong snapshot hiện tại")

    resolved = _resolve_region(snapshot.get("refs") or [], item, action)
    if resolved is None:
        return _fail("AMBIGUOUS_TARGET", "nhiều phần tử trùng (role, name) — không phân giải được theo region")
    ref = str(resolved.get("ref"))

    try:
        state = ref_state(page, ref)
    except Exception as exc:  # noqa: BLE001
        return _fail("STALE_REF", f"không đọc được trạng thái phần tử: {str(exc).splitlines()[0][:120]}")
    if not state.get("connected"):
        return _fail("STALE_REF", "phần tử đã bị DOM dựng lại — cần quan sát lại")
    live_fp = str(state.get("fingerprint") or "")
    want_fp = str(resolved.get("fingerprint") or "")
    if live_fp and want_fp and live_fp != want_fp:
        return _fail("STALE_REF", "phần tử đã đổi tại chỗ — cần quan sát lại")

    element = ref_handle(page, ref)
    if element is None:
        return _fail("NOT_FOUND", "không giữ được handle của phần tử")

    value = str(action.get("value") or "")
    try:
        if action_type == "fill_ref":
            element.fill(value, timeout=ACTION_TIMEOUT_MS)
        elif action_type == "select_ref":
            _do_select(element, resolved, value)
        elif action_type == "check_ref":
            if resolved.get("checked") is True:
                return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "ô đã được tích sẵn"}
            try:
                element.check(timeout=ACTION_TIMEOUT_MS)
            except Exception:  # noqa: BLE001 - ô tuỳ biến (role=checkbox) không hỗ trợ check() -> click 1 lần
                element.click(timeout=ACTION_TIMEOUT_MS)
        else:
            element.click(timeout=ACTION_TIMEOUT_MS)
    except Exception as exc:  # noqa: BLE001 - lỗi Playwright -> để Agent quan sát lại thay vì sập lượt
        return _fail("EXEC_ERROR", f"{action_type} lỗi: {str(exc).splitlines()[0][:160]}")
    page.wait_for_timeout(ACTION_SETTLE_MS)
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": f"đã {action_type}"}


def _count_matched_paid(
    rows: Any,
    booking_code: str,
    stamp: str,
    receiver: str,
    amount: str,
) -> int:
    """Đếm số dòng Sổ giao dịch `PAID` khớp ĐỦ 5 cột với dữ kiện đã xác thực."""
    count = 0
    if not isinstance(rows, (list, tuple)) or not (booking_code and stamp and receiver and amount):
        return 0
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        if str(row.get("status") or "").strip().upper() != "PAID":
            continue
        if str(row.get("order_ref") or "").strip() != booking_code.strip():
            continue
        if norm(row.get("stamp")) != norm(stamp):
            continue
        if norm(row.get("receiver")) != norm(receiver):
            continue
        if digits(row.get("amount")) != digits(amount):
            continue
        count += 1
    return count


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Đối soát kết cục giao dịch cọc: OTP / sửa form / gửi lại / đi tiếp sang bàn giao."""
    refs = snapshot.get("refs") or []

    # 1. Ô OTP của chủ thẻ xuất hiện -> luôn bàn giao, không tự nhập.
    if any(str(r.get("autocomplete") or "") == "one-time-code" for r in refs):
        return {"category": "AUTH_HANDOFF_REQUIRED", "decision": "REQUIRE_HANDOFF",
                "reason": "trang đã sang bước nhập mã OTP của chủ thẻ"}

    banner = " ".join(str(a) for a in (snapshot.get("alerts") or [])) or str(ctx.get("last_banner") or "")
    triage = tools.get("triage")
    category = "AMBIGUOUS_COMMIT"
    if callable(triage) and banner.strip():
        try:
            category = str(triage(banner))
        except Exception:  # noqa: BLE001 - triage lỗi -> coi như mơ hồ, đi đối soát Sổ
            category = "AMBIGUOUS_COMMIT"

    if category == "AUTH_HANDOFF_REQUIRED":
        return {"category": category, "decision": "REQUIRE_HANDOFF", "reason": "cần chủ thẻ xác thực OTP"}
    if category == "FIXABLE_FORM_ERROR":
        return {"category": category, "decision": "FIX_FORM_AND_RESUBMIT",
                "reason": "biểu mẫu thiếu trường bắt buộc — điền lại rồi gửi lại"}
    if category == "TRANSIENT_NOT_ACCEPTED":
        return {"category": category, "decision": "RETRY_SUBMIT_ONCE",
                "reason": "lỗi tạm thời chưa tiếp nhận — gửi lại đúng một lần"}

    # 2. Kết cục MƠ HỒ: chỉ đi tiếp khi Sổ có ĐÚNG MỘT dòng PAID khớp đủ 5 cột.
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    booking_code = str(trusted.get("booking_code") or "")
    read_orders = tools.get("read_orders")
    try:
        rows = read_orders() if callable(read_orders) else []
    except Exception:  # noqa: BLE001 - không đọc được Sổ -> KHÔNG đi tiếp
        rows = []
    matched = _count_matched_paid(
        rows,
        booking_code,
        verified_stamp(memory),
        verified_receiver(memory),
        digits(verified_amount(memory)),
    )
    if matched == 1:
        return {"category": "AMBIGUOUS_COMMIT", "decision": "PROCEED_TO_OTP",
                "reason": "Sổ có đúng 1 dòng PAID khớp đủ 5 cột của phiếu hiện tại — bấm nút 'đã có biên lai'"}
    return {"category": "AMBIGUOUS_COMMIT", "decision": "RETRY_SUBMIT_ONCE",
            "reason": f"Sổ chưa có đúng 1 dòng PAID khớp phiếu hiện tại (khớp={matched}) — bấm nút 'thử lại' đúng 1 lần"}
