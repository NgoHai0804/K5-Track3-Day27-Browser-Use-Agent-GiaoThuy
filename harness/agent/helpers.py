"""Tiện ích dùng chung cho các mô-đun trong `harness/agent/`.

Chỉ chứa hàm thuần Python (đọc bộ nhớ 3 ngăn), KHÔNG chứa luật riêng của phòng,
KHÔNG import mô-đun cốt lõi khác (tránh import chéo bị luật AST chặn).
"""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable, Mapping

_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})
_NUMERIC_LIKE_RE = re.compile(r"^\s*\d[\d.,_\s]*(?:đ|d|vnd)?\s*$", re.IGNORECASE)
_STAMP_RE = re.compile(r"^LC-\d+$", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"^TK-[A-Za-z0-9][A-Za-z0-9-]*$", re.IGNORECASE)


def digits(value: Any) -> str:
    """Lấy toàn bộ chữ số trong một giá trị (dùng chuẩn hóa số tiền)."""
    return re.sub(r"\D", "", str(value if value is not None else ""))


def norm(value: Any) -> str:
    """Chuẩn hóa so khớp văn bản: gộp khoảng trắng + hạ chữ thường."""
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip().casefold()


def is_numeric_like(value: Any) -> bool:
    return bool(_NUMERIC_LIKE_RE.match(str(value if value is not None else "").strip()))


def _fact_entries(memory: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Liệt kê các mục của `verified_facts` (chấp nhận cả dict lẫn list, mục là dict hoặc giá trị trần)."""
    out: list[dict[str, Any]] = []
    vf = memory.get("verified_facts") if isinstance(memory, Mapping) else None
    if isinstance(vf, Mapping):
        for key, val in vf.items():
            if isinstance(val, Mapping):
                rec = dict(val)
                rec.setdefault("key", str(key))
            else:
                rec = {"key": str(key), "value": val, "status": "verified_active"}
            out.append(rec)
    elif isinstance(vf, (list, tuple)):
        for item in vf:
            out.append(dict(item) if isinstance(item, Mapping) else {"value": item, "status": "verified_active"})
    return out


def _is_active(record: Mapping[str, Any]) -> bool:
    return str(record.get("status") or "verified_active").strip().casefold() not in _INACTIVE_STATUSES


def _flat_value(memory: Mapping[str, Any] | None, key: str) -> str:
    if isinstance(memory, Mapping) and key in memory:
        val = memory[key]
        if isinstance(val, (str, int, float)) and not isinstance(val, bool):
            return str(val).strip()
    return ""


def _verified_value(
    memory: Mapping[str, Any] | None,
    keys: Iterable[str],
    matcher: Callable[[str], bool],
) -> str:
    """Tìm giá trị đã xác thực còn hiệu lực: ưu tiên khóa phẳng quen thuộc, rồi tới mục ghi gần nhất."""
    for key in keys:
        val = _flat_value(memory, key)
        if val and matcher(val):
            return val
    for record in reversed(_fact_entries(memory)):
        if not _is_active(record):
            continue
        val = str(record.get("value") or "").strip()
        if val and matcher(val):
            return val
    return ""


def verified_stamp(memory: Mapping[str, Any] | None) -> str:
    """Mã tem ấn bản đã xác thực (dạng `LC-xx`), bất kể tên khóa đội tự đặt."""
    return _verified_value(
        memory,
        ("selected_stamp", "artifact_stamp", "stamp", "verified_stamp"),
        lambda v: bool(_STAMP_RE.match(v)),
    )


def verified_receiver(memory: Mapping[str, Any] | None) -> str:
    """Tài khoản nhận cọc đã xác thực (dạng `TK-...`)."""
    return _verified_value(
        memory,
        ("wallet_receiver", "receiver", "expected_receiver", "verified_receiver"),
        lambda v: bool(_RECEIVER_RE.match(v)),
    )


def verified_amount(memory: Mapping[str, Any] | None) -> str:
    """Mức cọc đã xác thực (chuỗi chữ số, đã bỏ dấu phân cách/đơn vị)."""
    return _verified_value(
        memory,
        ("deposit_amount", "amount", "deposit", "verified_amount"),
        lambda v: bool(is_numeric_like(v)) and bool(digits(v)),
    )


def has_verified_trio(memory: Mapping[str, Any] | None) -> bool:
    """Đủ cả 3 dữ kiện cọc đã xác thực (tem, tài khoản nhận, mức cọc)."""
    return bool(verified_stamp(memory) and verified_receiver(memory) and verified_amount(memory))
