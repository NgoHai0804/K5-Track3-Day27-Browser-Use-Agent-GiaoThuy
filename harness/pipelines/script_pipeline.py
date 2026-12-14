"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`).

Quyết định kiến trúc: KHÔNG dùng `#id` cứng (đề biến thể / đề ẩn đổi id ngẫu nhiên → bản nền phải nhường cho
Agent, tốn ~4–6 lời gọi LLM). Thay vào đó dò theo NGỮ NGHĨA, giống người dùng thật:
  - ô mật khẩu = `input[type=password]` (duy nhất);
  - ô phiếu hẹn = textbox có nhãn chứa "phiếu"; ô mã thành viên = textbox còn lại có nhãn "thẻ / thành viên";
  - nút gửi = nút submit DUY NHẤT trong cùng `<form>` với ô mật khẩu.
Mỗi bộ định vị phải khớp ĐÚNG 1 phần tử (không `.first` / `.nth`); thiếu hoặc mơ hồ → `fallback_to_agent=True`.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

_KIOSK_RE = re.compile(r"kiểm thẻ|trạm.*thẻ|quầy.*thẻ", re.IGNORECASE)
_BOOKING_RE = re.compile(r"phiếu", re.IGNORECASE)
_MEMBER_RE = re.compile(r"^(?!.*(?:mật khẩu|phiếu)).*(?:thẻ|thành viên|bạn đọc)", re.IGNORECASE)
_TIMEOUT_MS = 2500


def _fallback(code: str, detail: str) -> dict[str, Any]:
    return {"ok": False, "passed": False, "error_code": code, "fallback_to_agent": True, "detail": detail}


def _single(locator: Any) -> Any | None:
    try:
        return locator if locator.count() == 1 else None
    except Exception:  # noqa: BLE001
        return None


def _open_kiosk_if_needed(page: Any) -> None:
    pw = page.locator('input[type="password"]')
    try:
        if pw.count() == 1 and pw.is_visible():
            return
    except Exception:  # noqa: BLE001
        pass
    kiosk = _single(page.get_by_role("button", name=_KIOSK_RE))
    if kiosk is not None:
        kiosk.click(timeout=_TIMEOUT_MS)
        try:
            page.locator('input[type="password"]').wait_for(state="visible", timeout=_TIMEOUT_MS)
        except Exception:  # noqa: BLE001
            pass


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Qua Tiền Sảnh bằng Playwright $0 (dò theo nhãn ngữ nghĩa); nhường cho Agent khi cấu trúc không rõ ràng.

    Kiểm nhanh: python -m pytest -q tests/public -k Pipeline
    """
    try:
        _open_kiosk_if_needed(page)

        password = _single(page.locator('input[type="password"]'))
        if password is None:
            return _fallback("NOT_FOUND", "không thấy đúng 1 ô mật khẩu → chuyển sang Agent")
        form = _single(password.locator("xpath=ancestor::form[1]"))
        scope = form if form is not None else page

        booking = _single(scope.get_by_role("textbox", name=_BOOKING_RE))
        member = _single(scope.get_by_role("textbox", name=_MEMBER_RE))
        if booking is None or member is None:
            return _fallback("NOT_FOUND", "không xác định duy nhất ô mã thành viên / phiếu hẹn theo nhãn → Agent")

        submit = None
        if form is not None:
            submit = _single(form.locator('button[type="submit"], input[type="submit"]')) or _single(
                form.get_by_role("button"))
        if submit is None:
            return _fallback("NOT_FOUND", "không xác định duy nhất nút gửi của biểu mẫu → Agent")

        member.fill(str(credentials["member_id"]), timeout=_TIMEOUT_MS)
        password.fill(str(credentials["password"]), timeout=_TIMEOUT_MS)
        booking.fill(str(credentials["booking_code"]), timeout=_TIMEOUT_MS)
        submit.click(timeout=_TIMEOUT_MS)
    except Exception as exc:  # noqa: BLE001 - mọi lỗi Playwright: nhường Agent, không làm sập lượt
        return _fallback("EXEC_ERROR", f"script lỗi ({type(exc).__name__}) → chuyển sang Agent")

    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": True,
        "detail": "Đã gửi biểu mẫu Tiền Sảnh bằng script $0 (dò theo nhãn ngữ nghĩa).",
    }
