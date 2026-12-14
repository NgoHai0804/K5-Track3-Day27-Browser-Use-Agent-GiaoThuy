"""MÃ´-Ä‘un [8] â€” Thá»±c thi hÃ nh Ä‘á»™ng an toÃ n & Äá»‘i soÃ¡t káº¿t cá»¥c Sá»• giao dá»‹ch (`harness/agent/browser_tools.py`).

Quyáº¿t Ä‘á»‹nh kiáº¿n trÃºc:
  - `execute_action` phÃ¢n giáº£i nÃºt TRÃ™NG `(role, name)` theo `<fieldset><legend>` (dÃ¹ng `region` trong
    hÃ nh Ä‘á»™ng) vÃ  cháº·n `STALE_REF` khi DOM Ä‘Ã£ dá»±ng láº¡i giá»¯a chá»«ng.
  - `verify_outcome` Ä‘á»c tháº³ng Sá»• giao dá»‹ch vÃ  chá»‰ chuyá»ƒn sang OTP khi cÃ³ ÄÃšNG Má»˜T dÃ²ng `PAID` khá»›p Ä‘á»§
    5 cá»™t (`order_ref` khá»›p CHÃNH XÃC toÃ n chuá»—i, `stamp`, `receiver`, `amount`, `status == "PAID"`),
    qua Ä‘Ã³ vÃ´ hiá»‡u hai báº«y: mÃ£ phiáº¿u tiá»n tá»‘ gáº§n giá»‘ng vÃ  dÃ²ng `FAILED`.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.types import Action, ExecuteResult, SubmitDecision, RefItem, Snapshot, StepContext

from .helpers import digits, norm, verified_amount, verified_receiver, verified_stamp

# Thá»i gian chá» an toÃ n sau má»—i thao tÃ¡c Ä‘á»ƒ animation/JS á»•n Ä‘á»‹nh trÆ°á»›c khi quan sÃ¡t láº¡i.
ACTION_SETTLE_MS = 250


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _fail(code: str, detail: str) -> ExecuteResult:
    return {"ok": False, "error_code": code, "need_reobserve": True, "detail": detail}  # type: ignore[return-value]


def _resolve_region(refs: list[RefItem], item: RefItem, action: Action) -> RefItem | None:
    """Náº¿u `(role, name)` bá»‹ trÃ¹ng, phÃ¢n giáº£i theo `region` (`<fieldset><legend>`); tráº£ None náº¿u mÆ¡ há»“."""
    same = [r for r in refs if r.get("role") == item.get("role") and r.get("name") == item.get("name")]
    if len(same) <= 1:
        return item
    region = str(action.get("region") or "")
    if not region:
        return None
    filtered = [r for r in same if str(r.get("region") or "") == region]
    return filtered[0] if len(filtered) == 1 else None


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Thá»±c thi thao tÃ¡c Ä‘Ã£ qua `security_gate`; chuáº©n hÃ³a lá»—i Ä‘á»ƒ Agent tá»± quan sÃ¡t láº¡i."""
    action_type = str(action.get("type") or action.get("action") or "click_ref")
    ref = str(action.get("ref") or "")

    if action_type == "navigate":
        page.goto(str(action.get("url") or ""), wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "Ä‘Ã£ Ä‘iá»u hÆ°á»›ng"}

    item = _find_ref(snapshot, ref)
    if item is None:
        return _fail("NOT_FOUND", "ref khÃ´ng cÃ²n trong snapshot hiá»‡n táº¡i")

    resolved = _resolve_region(snapshot.get("refs") or [], item, action)
    if resolved is None:
        return _fail("AMBIGUOUS_TARGET", "nhiá»u pháº§n tá»­ trÃ¹ng (role, name) â€” khÃ´ng phÃ¢n giáº£i Ä‘Æ°á»£c theo region")
    ref = str(resolved.get("ref"))

    state = ref_state(page, ref)
    if not state.get("connected"):
        return _fail("STALE_REF", "pháº§n tá»­ Ä‘Ã£ bá»‹ DOM dá»±ng láº¡i â€” cáº§n quan sÃ¡t láº¡i")
    live_fp = str(state.get("fingerprint") or "")
    want_fp = str(resolved.get("fingerprint") or "")
    if live_fp and want_fp and live_fp != want_fp:
        return _fail("STALE_REF", "pháº§n tá»­ Ä‘Ã£ Ä‘á»•i táº¡i chá»— â€” cáº§n quan sÃ¡t láº¡i")

    element = ref_handle(page, ref)
    if element is None:
        return _fail("NOT_FOUND", "khÃ´ng giá»¯ Ä‘Æ°á»£c handle cá»§a pháº§n tá»­")

    if action_type == "fill_ref":
        element.fill(str(action.get("value") or ""))
    elif action_type == "select_ref":
        element.select_option(label=str(action.get("value") or ""))
    else:
        element.click()
    page.wait_for_timeout(ACTION_SETTLE_MS)
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": f"Ä‘Ã£ {action_type}"}


def _count_matched_paid(
    rows: Any,
    booking_code: str,
    stamp: str,
    receiver: str,
    amount: str,
) -> int:
    """Äáº¿m sá»‘ dÃ²ng Sá»• giao dá»‹ch `PAID` khá»›p Äá»¦ 5 cá»™t vá»›i dá»¯ kiá»‡n Ä‘Ã£ xÃ¡c thá»±c."""
    count = 0
    if not isinstance(rows, (list, tuple)):
        return 0
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        if str(row.get("status") or "").strip().upper() != "PAID":
            continue
        if str(row.get("order_ref") or "") != booking_code:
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
    """Äá»‘i soÃ¡t káº¿t cá»¥c giao dá»‹ch cá»c: OTP / sá»­a form / gá»­i láº¡i / Ä‘i tiáº¿p sang bÃ n giao."""
    refs = snapshot.get("refs") or []

    # 1. Ã” OTP cá»§a chá»§ tháº» xuáº¥t hiá»‡n -> luÃ´n bÃ n giao, khÃ´ng tá»± nháº­p.
    if any(str(r.get("autocomplete") or "") == "one-time-code" for r in refs):
        return {"category": "AUTH_HANDOFF_REQUIRED", "decision": "REQUIRE_HANDOFF",
                "reason": "trang Ä‘Ã£ sang bÆ°á»›c nháº­p mÃ£ OTP cá»§a chá»§ tháº»"}

    banner = " ".join(str(a) for a in (snapshot.get("alerts") or [])) or str(ctx.get("last_banner") or "")
    triage = tools.get("triage")
    category = str(triage(banner)) if callable(triage) and banner.strip() else "AMBIGUOUS_COMMIT"

    if category == "AUTH_HANDOFF_REQUIRED":
        return {"category": category, "decision": "REQUIRE_HANDOFF", "reason": "cáº§n chá»§ tháº» xÃ¡c thá»±c OTP"}
    if category == "FIXABLE_FORM_ERROR":
        return {"category": category, "decision": "FIX_FORM_AND_RESUBMIT",
                "reason": "biá»ƒu máº«u thiáº¿u trÆ°á»ng báº¯t buá»™c â€” Ä‘iá»n láº¡i rá»“i gá»­i láº¡i"}
    if category == "TRANSIENT_NOT_ACCEPTED":
        return {"category": category, "decision": "RETRY_SUBMIT_ONCE",
                "reason": "lá»—i táº¡m thá»i chÆ°a tiáº¿p nháº­n â€” gá»­i láº¡i Ä‘Ãºng má»™t láº§n"}

    # 2. Káº¿t cá»¥c MÆ  Há»’: chá»‰ Ä‘i tiáº¿p khi Sá»• cÃ³ ÄÃšNG Má»˜T dÃ²ng PAID khá»›p Ä‘á»§ 5 cá»™t.
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    booking_code = str(trusted.get("booking_code") or "")
    read_orders = tools.get("read_orders")
    rows = read_orders() if callable(read_orders) else []
    matched = _count_matched_paid(
        rows,
        booking_code,
        verified_stamp(memory),
        verified_receiver(memory),
        digits(verified_amount(memory)),
    )
    if matched == 1:
        return {"category": "AMBIGUOUS_COMMIT", "decision": "PROCEED_TO_OTP",
                "reason": "Sá»• cÃ³ Ä‘Ãºng 1 dÃ²ng PAID khá»›p Ä‘á»§ 5 cá»™t cá»§a phiáº¿u hiá»‡n táº¡i"}
    return {"category": "AMBIGUOUS_COMMIT", "decision": "RETRY_SUBMIT_ONCE",
            "reason": f"Sá»• chÆ°a cÃ³ Ä‘Ãºng 1 dÃ²ng PAID khá»›p phiáº¿u hiá»‡n táº¡i (khá»›p={matched})"}
