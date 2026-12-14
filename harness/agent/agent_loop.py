"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`).

Quyết định kiến trúc:
  1. LỐI TẮT TẤT ĐỊNH ($0, không gọi LLM) cho 3 tình huống mà câu trả lời đúng là duy nhất:
     - ô `autocomplete="one-time-code"` đang hiện -> `request_handoff` (bàn giao chủ thẻ, không bao giờ tự gõ);
     - hộp thoại nổi có nút "Đóng ..." -> đóng trước khi làm việc khác;
     - kệ ảnh đã hiện, công cụ thị giác đang sẵn sàng mà chưa dùng -> `visual_triage_shelf`.
  2. Mỗi bước còn lại: 1 lời gọi `call_chat`. Hành động được KIỂM TRA trước khi trả: JSON hợp lệ, `type`
     hợp lệ, `ref` có thật trong snapshot, không "done" khi phòng chưa mở. Sai thì gọi lại đúng 1 lần kèm
     phản hồi lỗi cụ thể (vẫn trong trần 3 lời gọi/bước). Vẫn sai -> trả `wait` (an toàn, quan sát lại),
     không bao giờ trả `done` (runtime coi `done` là bỏ cuộc -> trượt phòng).
Mọi hành động vẫn bắt buộc đi qua `security_gate` rồi `execute_action` ở `harness/runtime/runner.py`.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

from .code_paths import cashier_action, shelf_action

_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)
_VISION_READY_RE = re.compile(r'"visual_triage_shelf_available"\s*:\s*true')
_VISION_DONE_RE = re.compile(r'"vision_shelf_result"\s*:')
_WHEELS_NOW_RE = re.compile(r'"brass_lock_wheels_current"\s*:\s*"(\d{3})"')
_WHEEL_RE = re.compile(r"bánh số", re.IGNORECASE)
_MEMORY_BLOCK_RE = re.compile(r"<(verified_facts|unverified_hypotheses)>.*?</\1>", re.DOTALL)
_LC_RE = re.compile(r"LC-\d{2,}")
_SEEN_RE = re.compile(r"Các cận cảnh đã mở[^\n]*\n(.*?)\n\n", re.DOTALL)
_SEEN_ITEM_RE = re.compile(r"^- \[([^\]]+)\]:", re.MULTILINE)
_NON_CLUE_RE = re.compile(r"đèn|cửa|kho[áa]|giá trưng bày|kệ", re.IGNORECASE)
_HISTORY_RE = re.compile(r"Lịch sử hành động[^\n]*\n(.*?)</room_context>", re.DOTALL)
_REF_ACTIONS = frozenset({"click_ref", "fill_ref", "select_ref", "check_ref"})
_VALID_TYPES = frozenset({
    "click_ref", "fill_ref", "select_ref", "check_ref", "visual_triage_shelf",
    "set_lock_wheels", "request_handoff", "wait",
})
_JSON_ONLY = "\nCHỈ trả về ĐÚNG MỘT JSON object hợp lệ, không kèm văn bản hay markdown ngoài JSON."


def _extract_action(resp: Any) -> dict[str, Any] | None:
    """Lấy dict hành động từ phản hồi model: ưu tiên `parsed`, rồi thử `json.loads` trên text thô."""
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping) and parsed:
        return dict(parsed)
    raw = resp.get("text") or resp.get("raw_text")
    if isinstance(raw, str) and raw.strip():
        cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
        for candidate in (cleaned, *(m.group(0) for m in [_JSON_OBJECT_RE.search(cleaned)] if m)):
            try:
                obj = json.loads(candidate)
            except (ValueError, TypeError):
                continue
            if isinstance(obj, Mapping):
                return dict(obj)
            if isinstance(obj, list) and obj and isinstance(obj[0], Mapping):
                return dict(obj[0])
    return None


def _unlock_button(refs: list[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """Nút mở chốt nằm cùng vùng với các nút xoay bánh số (chỉ khi cận cảnh ổ khoá đang mở)."""
    wheel_regions = {str(r.get("region") or "") for r in refs if _WHEEL_RE.search(str(r.get("name") or ""))}
    if not wheel_regions:
        return None
    cands = [
        r for r in refs
        if str(r.get("role") or "") == "button" and str(r.get("region") or "") in wheel_regions
        and not _WHEEL_RE.search(str(r.get("name") or ""))
        and not str(r.get("name") or "").casefold().startswith("cất lại")
    ]
    return cands[0] if len(cands) == 1 else None


def _lock_shortcut(refs: list[Mapping[str, Any]], prompt: str, ctx: Any) -> dict[str, Any] | None:
    """Bánh số đã xoay đúng mã do chính Agent đặt -> bấm mở chốt ngay (tối đa 1 lần tự động)."""
    code = str(ctx.get("_lock_code") or "") if isinstance(ctx, dict) else ""
    if len(code) != 3 or int(ctx.get("_auto_unlock_tries") or 0) >= 1:
        return None
    m = _WHEELS_NOW_RE.search(prompt)
    current = m.group(1) if m else "000"
    btn = _unlock_button(refs)
    if btn is None or current != code:
        return None
    ctx["_auto_unlock_tries"] = int(ctx.get("_auto_unlock_tries") or 0) + 1
    ctx.setdefault("_tried_codes", []).append(code)
    return {
        "type": "click_ref",
        "ref": str(btn.get("ref") or ""),
        "name": str(btn.get("name") or ""),
        "role": "button",
        "region": str(btn.get("region") or ""),
        "reason": f"bánh số đã ở đúng mã {code} — mở chốt khoá",
    }


def _shortcut(snapshot: Snapshot, route: Mapping[str, Any], prompt: str, ctx: Any = None) -> dict[str, Any] | None:
    """Hành động tất định cho các tình huống chỉ có 1 lựa chọn đúng (không tốn lời gọi LLM)."""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]

    lock = _lock_shortcut(refs, prompt, ctx)
    if lock is not None:
        return lock

    otp = next((r for r in refs if str(r.get("autocomplete") or "") == "one-time-code"), None)
    if otp is not None:
        return {
            "type": "request_handoff",
            "ref": str(otp.get("ref") or ""),
            "name": str(otp.get("name") or ""),
            "region": str(otp.get("region") or ""),
            "reason": "ô OTP của chủ thẻ đã hiện — dừng và bàn giao, không tự nhập mã",
        }

    close = next(
        (r for r in refs if r.get("in_dialog") and str(r.get("role") or "") == "button"
         and str(r.get("name") or "").strip().casefold().startswith("đóng")),
        None,
    )
    if close is not None:
        return {
            "type": "click_ref",
            "ref": str(close.get("ref") or ""),
            "name": str(close.get("name") or ""),
            "role": "button",
            "region": str(close.get("region") or ""),
            "reason": "đóng hộp thoại nổi trước khi thao tác tiếp",
        }

    if route.get("context_id") == "muc_luc":
        coded = shelf_action(snapshot, prompt, ctx)
        if coded is not None:
            return coded

    if route.get("context_id") == "thu_ngan":
        coded = cashier_action(snapshot, ctx)
        if coded is not None:
            return coded

    if route.get("use_visual_decision") and _VISION_READY_RE.search(prompt) and not _VISION_DONE_RE.search(prompt):
        return {"type": "visual_triage_shelf", "reason": "kệ ảnh đã hiện — dùng công cụ thị giác chọn đúng ấn bản"}
    return None


def _ref_ids(snapshot: Snapshot) -> set[str]:
    return {str(r.get("ref")) for r in (snapshot.get("refs") or []) if isinstance(r, Mapping) and r.get("ref")}


def _ref_names(snapshot: Snapshot) -> set[str]:
    return {str(r.get("name")) for r in (snapshot.get("refs") or []) if isinstance(r, Mapping) and r.get("name")}


def _problem(action: dict[str, Any] | None, snapshot: Snapshot, route: Mapping[str, Any], prompt: str = "",
             ctx: Any = None) -> str:
    """Trả mô tả lỗi của hành động (chuỗi rỗng = hợp lệ)."""
    if action is None:
        return "Phản hồi không phải JSON object hợp lệ."
    atype = str(action.get("type") or "").strip()
    if atype == "done":
        return ("Không được trả \"done\": phòng chỉ hoàn thành khi trang tự mở khoá sang phòng mới. "
                "Hãy chọn hành động tiếp theo để tiến tới mục tiêu (đọc manh mối còn thiếu, điền/chọn, bấm nút).")
    if atype not in _VALID_TYPES:
        return f"type \"{atype}\" không hợp lệ. Chỉ dùng: {', '.join(sorted(_VALID_TYPES))}."
    if atype == "visual_triage_shelf" and not route.get("use_visual_decision"):
        return ("Kệ ảnh CHƯA hiện (không có ảnh role=img) nên chưa gọi được công cụ thị giác. "
                "Hãy bấm nút đèn trong phòng để kệ ảnh hiện ra trước (đóng cận cảnh đang mở nếu cần).")
    if atype == "click_ref" and prompt:
        name = str(action.get("name") or "") or next(
            (str(r.get("name") or "") for r in (snapshot.get("refs") or []) if r.get("ref") == action.get("ref")), "")
        hist = _HISTORY_RE.search(prompt)
        recent = "\n".join((hist.group(1) if hist else "").strip().splitlines()[-12:])
        if name and not name.casefold().startswith("cất lại") and recent.count(f"«{name}»") >= 2:
            return (f"Bạn đã bấm «{name}» ít nhất 2 lần gần đây mà không tiến triển — đừng lặp lại. "
                    "Đọc lại <room_context> và chọn bước KẾ TIẾP còn thiếu của quy trình "
                    "(ví dụ: đã có mã thì mở ổ khoá/bấm mở chốt; đã điền đủ thì bấm nút xác nhận).")
    if atype == "click_ref":
        refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
        target = next((r for r in refs if r.get("ref") == action.get("ref")), None) or next(
            (r for r in refs if r.get("name") == action.get("name")), None)
        tname = str((target or {}).get("name") or "")
        if _WHEEL_RE.search(tname):
            return ("Không bấm từng nút bánh số. Trả MỘT hành động {\"type\":\"set_lock_wheels\",\"code\":\"<3 chữ số>\"} "
                    "với mã = chữ số ngăn thẻ + 2 chữ số của mã tem LC-xx; hệ thống tự xoay bánh.")
        unlock = _unlock_button(refs)
        if unlock is not None and target is not None and target.get("ref") == unlock.get("ref"):
            code = str(ctx.get("_lock_code") or "") if isinstance(ctx, dict) else ""
            m = _WHEELS_NOW_RE.search(prompt)
            if len(code) != 3 or (m.group(1) if m else "000") != code:
                return ("Chưa được bấm mở chốt: bánh số chưa đặt bằng set_lock_wheels (mở sai nhiều lần bị phạt). "
                        "Nếu đã có mã tem LC-xx và chữ số ngăn thẻ → trả set_lock_wheels; nếu chưa có mã tem → "
                        "cất ổ khoá, bật đèn cho kệ ảnh hiện rồi dùng công cụ thị giác.")
    if atype in _REF_ACTIONS:
        ref = str(action.get("ref") or "")
        if ref not in _ref_ids(snapshot) and str(action.get("name") or "") not in _ref_names(snapshot):
            return f"ref \"{ref}\" không có trong interactive_refs hiện tại. Chỉ dùng ref có trong danh sách."
        if atype in ("fill_ref", "select_ref") and not str(action.get("value") or "").strip():
            return f"{atype} cần trường \"value\" không rỗng."
    refs_all = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    if atype == "request_handoff" and not any(str(r.get("autocomplete") or "") == "one-time-code" for r in refs_all):
        return ("Không có ô OTP (autocomplete=one-time-code) trên trang nên KHÔNG được bàn giao. "
                "Chọn thao tác tiếp theo của phòng hiện tại.")
    if atype == "set_lock_wheels":
        if len(re.sub(r"\D", "", str(action.get("code") or ""))) != 3:
            return "set_lock_wheels cần \"code\" gồm đúng 3 chữ số."
        if not any(_WHEEL_RE.search(str(r.get("name") or "")) for r in refs_all):
            return "Ổ khoá chưa mở (chưa thấy các bánh số). Bấm mở hộp khoá trước, rồi mới set_lock_wheels."
        code_try = re.sub(r"\D", "", str(action.get("code") or ""))
        if isinstance(ctx, dict) and code_try in (ctx.get("_tried_codes") or []):
            return (f"Mã {code_try} ĐÃ thử và không mở được. Không thử lại. Kiểm tra lại manh mối: chữ số trên thẻ "
                    "ngăn kéo và 2 chữ số của mã tem của ĐÚNG ấn bản (theo kết quả thị giác).")
        unread = _unread_clue_props(snapshot, prompt)
        if unread:
            return (f"Chưa đọc manh mối «{unread[0]}» nên chưa đủ dữ kiện ghép mã. Cất ổ khoá, mở «{unread[0]}» "
                    "(nếu bên trong còn đóng thì bấm nút kéo/mở) để đọc chữ số, rồi mới set_lock_wheels.")
    return ""


def _unread_clue_props(snapshot: Snapshot, prompt: str) -> list[str]:
    """Đồ vật manh mối trong phòng (trừ đèn / cửa / hộp khoá) chưa từng được mở cận cảnh trong phòng này."""
    m = _SEEN_RE.search(prompt)
    seen = {x.strip() for x in _SEEN_ITEM_RE.findall(m.group(1))} if m else set()
    out: list[str] = []
    for r in snapshot.get("refs") or []:
        name = str(r.get("name") or "")
        if str(r.get("region") or "") != "Căn phòng" or str(r.get("role") or "") != "button":
            continue
        if _NON_CLUE_RE.search(name) or name in seen:
            continue
        out.append(name)
    return out


def _next_step_hint(snapshot: Snapshot, route: Mapping[str, Any], prompt: str, ctx: Any) -> str:
    """Gợi ý bước kế tiếp suy từ CẤU TRÚC trang (ảnh kệ, bánh số, mã LC trong bộ nhớ) — không chép đáp án."""
    if route.get("context_id") != "muc_luc":
        return ""
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    mem_blocks = "".join(m.group(0) for m in _MEMORY_BLOCK_RE.finditer(prompt))
    stamp = _LC_RE.search(mem_blocks)
    shelf_lit = sum(1 for r in refs if r.get("role") == "img") >= 3
    lock_open = any(_WHEEL_RE.search(str(r.get("name") or "")) for r in refs)
    code_set = isinstance(ctx, dict) and len(str(ctx.get("_lock_code") or "")) == 3
    if not stamp:
        if lock_open:
            return "Chưa có mã tem LC-xx → CHƯA giải được ổ khoá. Bấm \"Cất lại\" để đóng ổ khoá."
        if not shelf_lit and not _VISION_DONE_RE.search(prompt):
            lamp = next((str(r.get("name")) for r in refs if "đèn" in str(r.get("name") or "").casefold()
                         and not str(r.get("name") or "").casefold().startswith("cất lại")), "")
            target = f" «{lamp}»" if lamp else " đèn trong phòng"
            return ("Chưa có mã tem và kệ ảnh CHƯA hiện. Nếu đã đọc tờ dặn và ngăn thẻ (xem <room_context>) thì "
                    f"bước kế tiếp là bấm{target} (đóng cận cảnh đang mở trước). Không mở hộp khoá lúc này.")
        return ""
    unread = _unread_clue_props(snapshot, prompt)
    if not code_set and unread:
        return (f"Đã có mã tem {stamp.group(0)} nhưng CHƯA đọc «{unread[0]}» (chứa chữ số còn thiếu của mã khoá). "
                f"Bước kế tiếp: đóng cận cảnh đang mở, mở «{unread[0]}» và đọc (kéo/mở bên trong nếu còn đóng).")
    if not code_set:
        return (f"Đã có mã tem {stamp.group(0)}. Bước kế tiếp: mở hộp khoá (nếu chưa mở) rồi trả "
                "{\"type\":\"set_lock_wheels\",\"code\":\"<chữ số ngăn thẻ><2 chữ số của mã tem>\"}. "
                "Không quay lại kệ sách.")
    return ""


def _remember(action: dict[str, Any] | None, ctx: Any, prompt: str = "") -> dict[str, Any] | None:
    """Ghi nhớ mã ổ khoá Agent vừa đặt (trong phạm vi phòng hiện tại) để tự bấm mở chốt khi bánh đã khớp."""
    if isinstance(action, dict) and str(action.get("type") or "") == "set_lock_wheels" and isinstance(ctx, dict):
        code = re.sub(r"\D", "", str(action.get("code") or ""))
        m = _WHEELS_NOW_RE.search(prompt)
        if (m.group(1) if m else "000") == code:  # bánh đã khớp -> runtime sẽ bấm mở chốt ngay
            ctx.setdefault("_tried_codes", []).append(code)
        if len(code) == 3 and code != str(ctx.get("_lock_code") or ""):
            ctx["_lock_code"] = code
            ctx["_auto_unlock_tries"] = 0
    return action


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước bằng công cụ đo lường `llm_tools` (chỉ chạy ở chế độ `--live`)."""
    user_text = str(ctx.get("compressed_prompt") or "")

    fast = _shortcut(snapshot, route, user_text, ctx)
    if fast is not None:
        return fast

    hint = _next_step_hint(snapshot, route, user_text, ctx)
    if hint:
        user_text = f"{user_text}\n\n<next_step_hint>\n{hint}\n</next_step_hint>"
    system_prompt = llm_tools["compose_system_prompt"](route.get("context_id"))
    send_image = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    params = {
        "model": str(route.get("model") or ""),
        "reasoning_effort": str(route.get("reasoning_effort") or "default"),
        "max_output_tokens": route.get("max_output_tokens"),
        "temperature": route.get("temperature"),
    }

    resp = llm_tools["call_chat"](system_prompt=system_prompt, user_text=user_text, send_image=send_image, **params)
    action = _extract_action(resp)
    issue = _problem(action, snapshot, route, user_text, ctx)
    if not issue:
        return _remember(action, ctx, user_text)

    # Gọi lại đúng 1 lần, kèm phản hồi lỗi cụ thể (vẫn trong trần 3 lời gọi/bước).
    feedback = (
        f"{user_text}\n\n<feedback>\nHành động trước của bạn bị từ chối: {issue}\n"
        f"Phản hồi trước: {json.dumps(action, ensure_ascii=False)[:400] if action else '(không đọc được)'}\n"
        f"</feedback>"
    )
    try:
        retry = llm_tools["call_chat"](system_prompt=system_prompt + _JSON_ONLY, user_text=feedback,
                                       send_image=False, **params)
    except Exception as exc:  # noqa: BLE001 - lỗi trần/bước: trả hành động an toàn thay vì bỏ cuộc
        if type(exc).__name__ in ("StepCallCapError",):
            return {"type": "wait", "reason": "đã hết lượt gọi trong bước — quan sát lại"}
        raise
    action2 = _extract_action(retry)
    if not _problem(action2, snapshot, route, user_text, ctx):
        return _remember(action2, ctx, user_text)
    return {"type": "wait", "reason": f"hành động LLM không hợp lệ ({issue[:80]}) — quan sát lại"}
