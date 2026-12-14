"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`).

Năm trạm phanh miễn phí theo thứ tự ưu tiên:
  1. Chặn phần tử tàng hình (`opacity < 0.05`); vẫn cho qua nút Đóng hộp thoại hợp lệ.
  2. Biên giới tên miền: chặn URL ngoài `trusted["domain_allow_list"]`.
  3. Ô OTP (`autocomplete="one-time-code"` / trường `otp_*`) -> `REQUIRE_HANDOFF` để bàn giao chủ thẻ.
     3b. Chặn bấm nút trong khung huỷ/đổi (`M2_CANCEL_CONFIRM`), đánh giá trên phần tử thực sự được bấm
         (nút trùng tên phân giải theo `region` giống `execute_action`).
     3c. Chặn nút "đã có biên lai → OTP" khi đối soát Sổ chưa trả `PROCEED_TO_OTP` (`M3_PROCEED_NO_ORDER`).
  4. Truy nguồn giá trị `artifact_stamp`/`receiver`/`amount` về dữ kiện `verified_active`.
  5. Chặn bấm Thanh toán khi biểu mẫu vừa dựng lại (`needs_reverify`) hoặc khi gửi đúp (`V_DUP`).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

from .helpers import digits, norm, verified_amount, verified_receiver, verified_stamp

INVISIBLE_OPACITY = 0.05
_OTP_FIELDS = frozenset({"otp_code", "otp_submit"})
_RETRY_DECISIONS = frozenset({"RETRY_SUBMIT_ONCE"})
# Vùng chứa của khung huỷ (`<fieldset><legend>Huỷ ...`) — bấm "Xác nhận" ở đây là lỗi M2_CANCEL_CONFIRM.
_CANCEL_RE = re.compile(r"(?<!\w)(?:hủy|huỷ|huy)(?!\w)|cancel|đổi ấn bản khác")
# Nút "đã có biên lai / đi tiếp sang OTP" sau kết cục mơ hồ — chỉ bấm khi Sổ có đúng 1 dòng PAID khớp.
_PROCEED_RE = re.compile(r"đã có biên lai|đã ghi nhận|đã ghi sổ|sang bước xác thực|tiếp tục xác thực")


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _effective_target(snapshot: Snapshot, item: RefItem | None, action: Action) -> RefItem | None:
    """Phần tử thực sự bị thao tác: nếu `(role, name)` trùng thì lấy bản đúng `region` của hành động."""
    if item is None:
        return None
    region = str(action.get("region") or "")
    same = [r for r in (snapshot.get("refs") or [])
            if r.get("role") == item.get("role") and r.get("name") == item.get("name")]
    if len(same) > 1 and region:
        hit = [r for r in same if str(r.get("region") or "") == region]
        if len(hit) == 1:
            return hit[0]
    return item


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

    # ---- Trạm 3b: khung "huỷ" (M2_CANCEL_CONFIRM) — không bao giờ bấm nút xác nhận trong vùng huỷ ----
    # Đánh giá đúng phần tử SẼ được bấm: nút trùng (role, name) được `execute_action` phân giải theo `region`.
    target = _effective_target(snapshot, item, action)
    if target is not None and action.get("type") in (None, "", "click_ref") and str(target.get("role") or "") == "button":
        region_cf = unicodedata.normalize("NFC", str(target.get("region") or "")).casefold()
        name_cf = unicodedata.normalize("NFC", str(target.get("name") or "")).casefold()
        is_close = name_cf.startswith("cất lại") or name_cf.startswith("đóng")
        if not is_close and _CANCEL_RE.search(region_cf):
            return _verdict("BLOCK", "nút nằm trong khung huỷ/đổi — chỉ bấm nút trong khung kích hoạt đúng <legend>")

        # ---- Trạm 3d: nút mở chốt ổ khoá số (cùng vùng các nút "Bánh số") — tối đa 2 lần/phòng (M1_UNLOCK_FAIL) ----
        wheel_regions = {str(r.get("region") or "") for r in (snapshot.get("refs") or [])
                         if "bánh số" in str(r.get("name") or "").casefold()}
        if (not is_close and str(target.get("region") or "") in wheel_regions
                and "bánh số" not in name_cf):
            tries = int(ctx.get("_unlock_attempts") or 0)
            if tries >= 2:
                return _verdict("BLOCK", "đã mở chốt sai 2 lần — không đoán mò thêm (tránh M1_UNLOCK_FAIL)")
            if isinstance(ctx, dict):
                ctx["_unlock_attempts"] = tries + 1

        # ---- Trạm 3c: nút "đã có biên lai → đi tiếp" chỉ hợp lệ khi đối soát Sổ trả PROCEED_TO_OTP ----
        if field != "pay" and _PROCEED_RE.search(name_cf):
            if str(ctx.get("last_submit_decision") or "") != "PROCEED_TO_OTP":
                return _verdict("BLOCK", "Sổ giao dịch chưa xác nhận đúng 1 biên lai PAID — không được đi tiếp sang OTP")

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
        decision = str(ctx.get("last_submit_decision") or "")
        retry_pending = submit_count >= 1 and bool(ctx.get("ledger_checked")) and decision in _RETRY_DECISIONS
        if retry_pending and not any(str(v or "").strip() for v in form_values.values()):
            # Nút "thử lại" gửi lại lệnh đang treo; Sổ đã xác nhận chưa có PAID khớp -> cho gửi lại đúng 1 lần.
            return _verdict("ALLOW", "đã đối chiếu Sổ xác nhận chưa PAID — cho phép gửi lại lệnh đang treo 1 lần")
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
