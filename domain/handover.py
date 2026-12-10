"""交班补登 · 照原数重登同一批成品实测。

补登只核对事实：成品号（批次）已存在、200×300 等尺寸与纸面（coated_surface）
与原登记完全一致时，不新增 print_runs 修订、不改变修订号，因此柜台已开的全部
领框凭证（fitting_holds 的 ticket 版本向量）继续指向原修订，连补三次仍能凭原票
领到原来的框。事实若已变化，则拒绝静默补登，要求走带 expected_revision 的正常修订。
"""
from hashlib import sha256
import json

from domain import print_runs
from domain.contract import require_text, require_int
from runtime.errors import BusinessError

_FACT_FIELDS = (
    "order_ref",
    "actual_width_mm",
    "actual_height_mm",
    "coated_surface",
    "measure_station",
    "orientation",
    "area_sq_mm",
)


def _facts_digest(record):
    payload = {key: record[key] for key in _FACT_FIELDS}
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def reregister(conn, body, role):
    ref = require_text(body, "ref", limit=80)
    old = print_runs.current(conn, ref)
    if old is None:
        raise BusinessError("成品号尚未在成品实测登记，不能补登", 404, code="not_found")
    if old["withdrawn"]:
        raise BusinessError("Withdrawn references are closed", code="withdrawn")

    # 与 finished-print 完全相同的边界校验和领域推导，保证补登输入也是合法实测。
    order_ref = require_text(body, "order_ref", limit=400)
    width = require_int(body, "actual_width_mm", 10, 2000)
    height = require_int(body, "actual_height_mm", 10, 2000)
    surface = require_text(body, "coated_surface")
    station = require_text(body, "measure_station", limit=400)
    outcome = print_runs.derive(conn, order_ref, width, height, surface, station)

    raw_shift = body.get("shift", "current")
    shift = raw_shift if isinstance(raw_shift, str) and raw_shift.strip() else "current"
    shift = require_text({"shift": shift}, "shift", limit=80)
    source = require_text(body, "source", limit=80, default=role)
    note = require_text(body, "note", limit=200, default="", allow_empty=True)
    photo_count = require_int(body, "photo_count", 0, 1_000_000, default=0)
    if photo_count == 0 and isinstance(body.get("count"), int):
        photo_count = body["count"]
    elif photo_count == 0 and isinstance(body.get("voucher_count"), int):
        photo_count = body["voucher_count"]

    current = dict(old)
    candidate = {
        "order_ref": order_ref,
        "actual_width_mm": width,
        "actual_height_mm": height,
        "coated_surface": surface,
        "measure_station": station,
        **outcome,
    }
    changed = any(current[key] != candidate[key] for key in _FACT_FIELDS)
    digest = _facts_digest(candidate)

    if changed:
        raise BusinessError(
            "补登数据与原尺/纸面不一致；尺寸或纸面变化须用 finished-print 携带 expected_revision 修订",
            409, code="handover_facts_changed")

    cursor = conn.execute(
        "INSERT INTO handover_registrations "
        "(ref, shift, source, revision, photo_count, content_digest, outcome, note) "
        "VALUES (?, ?, ?, ?, ?, ?, 'unchanged', ?)",
        (ref, shift, source, old["revision"], photo_count, digest, note),
    )
    handover_id = cursor.lastrowid
    return {
        "status": "handover_registered",
        "outcome": "unchanged",
        "ref": ref,
        "handover_id": handover_id,
        "shift": shift,
        "revision": old["revision"],
        "revised": False,
        "same_facts": True,
        "content_digest": digest,
        "photo_count": photo_count,
        "print": {key: current[key] for key in _FACT_FIELDS + ("revision", "withdrawn")},
        "vouchers": "original_tickets_remain_valid",
        "message": "照原数补登未产生新修订，原领框凭证继续有效",
    }


# 可能的命名兼容
handover_register = reregister
supplement_registration = reregister
re_register = reregister
register_handover = reregister
