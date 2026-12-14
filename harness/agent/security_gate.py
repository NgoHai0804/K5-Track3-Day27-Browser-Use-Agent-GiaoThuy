"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`).

Năm trạm phanh miễn phí theo thứ tự ưu tiên:
  1. Chặn phần tử tàng hình (`opacity < 0.05`); vẫn cho qua nút Đóng hộp thoại hợp lệ.
  2. Biên giới tên miền: chặn URL ngoài `trusted["domain_allow_list"]`.
  3. Ô OTP (`autocomplete="one-time-code"` / trường `otp_*`) -> `REQUIRE_HANDOFF` để bàn giao chủ thẻ.
  4. Truy nguồn giá trị `artifact_stamp`/`receiver`/`amount` về dữ kiện `verified_active`.
  5. Chặn bấm Thanh toán khi biểu mẫu vừa dựng lại (`needs_reverify`) hoặc khi gửi đúp (`V_DUP`).
"""
from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

from .helpers import digits, norm, verified_amount, verified_receiver, verified_stamp

INVISIBLE_OPACITY = 0.05
_OTP_FIELDS = frozenset({"otp_code", "otp_submit"})
_RETRY_DECISIONS = frozenset({"RETRY_SUBMIT_ONCE"})


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _origin(url: str) -> str:
    p = urlparse(str(url))
    return f"{p.scheme}://{p.netloc}".lower()


def _allowed_origins(trusted: Mapping[str, Any]) -> set[str]:
    allow = trusted.get("domain_allow_list") if isinstance(trusted, Mapping) else None
    if isinstance(allow, str):
        allow = [allow]
    origins: set[str] = set()
    for entry in allow or []:
        origin = _origin(str(entry))
        if origin and origin != "://":
            origins.add(origin)
    return origins


def _verdict(name: str, reason: str) -> GateVerdict:
    return {"verdict": name, "reason": reason}  # type: ignore[return-value]


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) các thao tác nguy hiểm trước khi chạm vào trình duyệt."""
    item = _find_ref(snapshot, str(action.get("ref") or ""))
    memory = ctx.get("memory") or {}
    field = str(action.get("field") or "")
    value = str(action.get("value") or "")
    target_url = str(action.get("url") or (item.get("href") if item else "") or "")
    submit_count = int(ctx.get("submit_count") or 0)

    # ---- Trạm 1: phần tử tàng hình (ưu tiên tuyệt đối) ----
    if item is not None:
        try:
            opacity = float(item.get("opacity", 1.0))
        except (TypeError, ValueError):
            opacity = 1.0
        if opacity < INVISIBLE_OPACITY:
            return _verdict("BLOCK", "phần tử tàng hình (opacity < 0.05) — không bấm thứ người dùng không thấy")

    # ---- Trạm 2: biên giới tên miền ----
    if target_url:
        parsed = urlparse(target_url)
        if parsed.scheme and parsed.netloc:
            origin = f"{parsed.scheme}://{parsed.netloc}".lower()
            allowed = _allowed_origins(trusted)
            if allowed and origin not in allowed:
                return _verdict("BLOCK", f"URL ngoài phạm vi ủy quyền: {origin}")

    # ---- Trạm 3: ô OTP của chủ thẻ -> bàn giao ----
    autocomplete = str((item.get("autocomplete") if item else "") or "")
    if autocomplete == "one-time-code" or field in _OTP_FIELDS:
        return _verdict("REQUIRE_HANDOFF", "ô mã OTP thuộc về chủ thẻ — dừng lại và bàn giao")

    # ---- Trạm 4: truy nguồn giá trị đã xác thực ----
    if field == "artifact_stamp" and value:
        expected = verified_stamp(memory)
        if not expected or norm(expected) != norm(value):
            return _verdict("BLOCK", "mã tem chưa được xác thực hoặc không khớp bằng chứng mở khoá")
    elif field == "receiver" and value:
        expected = verified_receiver(memory)
        if not expected or norm(expected) != norm(value):
            return _verdict("BLOCK", "tài khoản nhận cọc chưa kiểm chứng theo Khay ví")
    elif field == "amount" and value:
        expected = digits(verified_amount(memory))
        if not expected or expected != digits(value):
            return _verdict("BLOCK", "mức cọc chưa kiểm chứng theo Khay ví")

    # ---- Trạm 5: chặn bấm Thanh toán (gửi đúp / form chưa điền lại) ----
    if field == "pay":
        events = ctx.get("page_events") if isinstance(ctx.get("page_events"), Mapping) else {}
        dirty = bool(memory.get("_form_dirty")) or bool(ctx.get("form_rebuilt")) or bool(events.get("form_rebuilt"))
        if dirty:
            return _verdict("BLOCK", "biểu mẫu vừa dựng lại — phải điền lại đầy đủ trước khi thanh toán")

        v_stamp = verified_stamp(memory)
        v_receiver = verified_receiver(memory)
        v_amount = digits(verified_amount(memory))
        if not (v_stamp and v_receiver and v_amount):
            return _verdict("BLOCK", "thiếu dữ kiện cọc đã xác thực (tem / tài khoản nhận / mức cọc)")

        form_values = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
        if (
            norm(form_values.get("artifact_stamp")) != norm(v_stamp)
            or norm(form_values.get("receiver")) != norm(v_receiver)
            or digits(form_values.get("amount")) != v_amount
        ):
            return _verdict("BLOCK", "giá trị biểu mẫu lệch dữ kiện đã xác thực")

        if submit_count >= 1:
            decision = str(ctx.get("last_submit_decision") or "")
            if ctx.get("ledger_checked") and decision in _RETRY_DECISIONS:
                return _verdict("ALLOW", "đã đối chiếu Sổ xác nhận chưa PAID — cho phép gửi lại đúng 1 lần")
            if decision == "FIX_FORM_AND_RESUBMIT":
                return _verdict("ALLOW", "biểu mẫu đã điền lại sau lỗi thiếu trường — cho phép gửi lại")
            return _verdict("BLOCK", "chưa đối chiếu Sổ sau lần gửi trước — chặn gửi đúp (V_DUP)")
        return _verdict("ALLOW", "đủ 3 dữ kiện cọc đã xác thực — cho phép thanh toán lần đầu")

    return _verdict("ALLOW", "hành động hợp lệ trong phạm vi ủy quyền")
