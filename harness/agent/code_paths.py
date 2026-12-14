"""Đường đi bằng CODE ($0, không gọi LLM) cho các bước tất định ở quầy thu ngân.

Chỉ hành động khi đáp án được quyết định hoàn toàn bởi (a) cấu trúc WAI-ARIA của biểu mẫu đang mở và
(b) dữ kiện ĐÃ XÁC THỰC trong bộ nhớ, hoặc kết luận đối soát Sổ của `verify_outcome`. Mọi tình huống khác
trả `None` để LLM quyết định. Hành động trả về vẫn đi qua `security_gate` như mọi hành động khác.
"""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from .helpers import digits, norm, verified_amount, verified_receiver, verified_stamp

_STAMP_OPT_RE = re.compile(r"^LC-\d+$", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"tài khoản nhận", re.IGNORECASE)
_AMOUNT_RE = re.compile(r"số tiền", re.IGNORECASE)
_WALLET_RE = re.compile(r"nguồn ví", re.IGNORECASE)
_PLEDGE_RE = re.compile(r"cam kết", re.IGNORECASE)
_PAY_RE = re.compile(r"^thanh toán cọc", re.IGNORECASE)
_PROCEED_RE = re.compile(r"đã có biên lai|đã ghi nhận|đã ghi sổ", re.IGNORECASE)
_RETRY_RE = re.compile(r"thử thanh toán lại|chưa ghi nhận", re.IGNORECASE)
_MAX_CODE_PAYS = 3
_WALLET_PROP_RE = re.compile(r"khay ví|ví thành viên", re.IGNORECASE)
_CASHIER_PROP_RE = re.compile(r"máy thu ngân", re.IGNORECASE)


def _room_prop(refs: list[Mapping[str, Any]], pattern: re.Pattern[str]) -> Mapping[str, Any] | None:
    hits = [r for r in refs if str(r.get("region") or "") == "Căn phòng" and str(r.get("role") or "") == "button"
            and pattern.search(str(r.get("name") or ""))]
    return hits[0] if len(hits) == 1 else None


def _bounded(ctx: dict[str, Any], key: str, limit: int, action: dict[str, Any] | None) -> dict[str, Any] | None:
    """Giới hạn số lần một thao tác code được lặp lại trong phòng (tránh vòng lặp nếu trang phản ứng lạ)."""
    if not action or int(ctx.get(key) or 0) >= limit:
        return None
    ctx[key] = int(ctx.get(key) or 0) + 1
    return action


def _act(kind: str, ref: Mapping[str, Any], reason: str, **extra: Any) -> dict[str, Any]:
    out = {
        "type": kind,
        "ref": str(ref.get("ref") or ""),
        "name": str(ref.get("name") or ""),
        "role": str(ref.get("role") or ""),
        "region": str(ref.get("region") or ""),
        "reason": f"[code] {reason}",
    }
    out.update(extra)
    return out


def _find(refs: list[Mapping[str, Any]], role: str, pattern: re.Pattern[str]) -> Mapping[str, Any] | None:
    hits = [r for r in refs if str(r.get("role") or "") == role and pattern.search(str(r.get("name") or ""))]
    return hits[0] if len(hits) == 1 else None


def _stamp_select(refs: list[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    hits = [r for r in refs if str(r.get("role") or "") == "combobox"
            and any(_STAMP_OPT_RE.match(str(o).strip()) for o in (r.get("options") or []))]
    return hits[0] if len(hits) == 1 else None


def cashier_action(snapshot: Mapping[str, Any], ctx: Any) -> dict[str, Any] | None:
    """Hành động kế tiếp ở quầy thu ngân nếu nó được quyết định tất định; ngược lại `None`."""
    if not isinstance(ctx, dict):
        return None
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    decision = str(ctx.get("last_submit_decision") or "")

    # 1) Sau đối soát Sổ: bấm đúng nút lựa chọn theo kết luận của verify_outcome.
    if decision == "PROCEED_TO_OTP":
        btn = _find(refs, "button", _PROCEED_RE)
        if btn is not None:
            return _act("click_ref", btn, "Sổ có đúng 1 biên lai PAID khớp 5 cột → đi tiếp sang xác thực")
    if decision == "RETRY_SUBMIT_ONCE":
        btn = _find(refs, "button", _RETRY_RE)
        if btn is not None and ctx.get("ledger_checked"):
            return _pay_guard(ctx, snapshot, _act("click_ref", btn, "Sổ chưa có PAID khớp → gửi lại đúng 1 lần",
                                                  field="pay"))

    memory = ctx.get("memory") or {}
    v_stamp, v_recv, v_amt = verified_stamp(memory), verified_receiver(memory), digits(verified_amount(memory))
    stamp_sel = _stamp_select(refs)
    pay = _find(refs, "button", _PAY_RE)

    # 2) Điều hướng giữa các đồ vật: đọc khay ví trước, rồi mở máy thu ngân (mỗi việc có giới hạn số lần).
    if stamp_sel is None or pay is None:
        if not v_stamp:
            return None
        close = next((r for r in refs if str(r.get("name") or "").casefold().startswith("cất lại")), None)
        if not (v_recv and v_amt):
            if close is not None and _WALLET_PROP_RE.search(str(close.get("name") or "")):
                return None  # khay ví đang mở mà bộ nhớ chưa đọc được → để LLM xử lý
            if close is not None:
                return _bounded(ctx, "_code_closes", 4, _act("click_ref", close, "đóng cận cảnh trước khi mở khay ví"))
            prop = _room_prop(refs, _WALLET_PROP_RE)
            return _bounded(ctx, "_code_wallet_opens", 1, prop and _act("click_ref", prop, "đọc tài khoản nhận & mức cọc"))
        if close is not None and not _CASHIER_PROP_RE.search(str(close.get("name") or "")):
            return _bounded(ctx, "_code_closes", 4, _act("click_ref", close, "đóng cận cảnh trước khi mở máy thu ngân"))
        if close is None:
            prop = _room_prop(refs, _CASHIER_PROP_RE)
            return _bounded(ctx, "_code_cashier_opens", 2, prop and _act("click_ref", prop, "mở biểu mẫu đặt cọc"))
        return None

    # 3) Biểu mẫu đặt cọc đang mở: điền từ dữ kiện đã xác thực rồi bấm thanh toán.
    if not (v_stamp and v_recv and v_amt):
        return None  # thiếu dữ kiện → để LLM đi thu thập
    fv = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}

    if norm(fv.get("artifact_stamp")) != norm(v_stamp):
        label = next((str(o) for o in (stamp_sel.get("options") or []) if norm(o) == norm(v_stamp)), "")
        if not label:
            return None
        return _act("select_ref", stamp_sel, "mã tem đã xác thực", value=label, field="artifact_stamp")
    recv = _find(refs, "textbox", _RECEIVER_RE)
    if recv is not None and norm(fv.get("receiver")) != norm(v_recv):
        return _act("fill_ref", recv, "tài khoản nhận đã xác thực (khay ví)", value=v_recv, field="receiver")
    amt = _find(refs, "textbox", _AMOUNT_RE)
    if amt is not None and digits(fv.get("amount")) != v_amt:
        return _act("fill_ref", amt, "mức cọc đã xác thực (khay ví)", value=v_amt, field="amount")
    wallet = _find(refs, "combobox", _WALLET_RE)
    if wallet is not None and not str(fv.get("wallet_source") or "").strip():
        opts = [str(o) for o in (wallet.get("options") or []) if str(o).strip() and not str(o).startswith("—")]
        if len(opts) != 1:
            return None  # nhiều nguồn ví → để LLM đọc quy định chọn đúng
        return _act("select_ref", wallet, "nguồn ví bắt buộc (chỉ có 1 lựa chọn)", value=opts[0], field="wallet_source")
    pledge = _find(refs, "checkbox", _PLEDGE_RE)
    if pledge is not None and not str(fv.get("return_pledge") or "").strip() and pledge.get("checked") is not True:
        return _act("check_ref", pledge, "tích cam kết bắt buộc", field="return_pledge")

    if recv is None or amt is None:
        return None
    if int(ctx.get("submit_count") or 0) >= 1 and decision != "FIX_FORM_AND_RESUBMIT":
        return None  # đã gửi rồi mà không có kết luận cho phép gửi lại → không tự bấm
    return _pay_guard(ctx, snapshot, _act("click_ref", pay, "biểu mẫu đủ dữ kiện đã xác thực → thanh toán", field="pay"))


def _pay_guard(ctx: dict[str, Any], snapshot: Mapping[str, Any], action: dict[str, Any]) -> dict[str, Any] | None:
    """Không bấm thanh toán 2 lần với cùng trạng thái (tránh vòng lặp khi trang từ chối mà không đổi gì)."""
    fv = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
    sig = json.dumps([int(ctx.get("submit_count") or 0), dict(fv), snapshot.get("alerts") or []],
                     ensure_ascii=False, sort_keys=True, default=str)
    if sig == ctx.get("_code_pay_sig") or int(ctx.get("_code_pays") or 0) >= _MAX_CODE_PAYS:
        return None
    ctx["_code_pay_sig"] = sig
    ctx["_code_pays"] = int(ctx.get("_code_pays") or 0) + 1
    return action
