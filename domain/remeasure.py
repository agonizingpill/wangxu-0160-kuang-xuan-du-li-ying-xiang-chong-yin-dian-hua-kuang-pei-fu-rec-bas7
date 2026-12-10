"""晚到量尺差异 · 标准尺复量派工 · 按成品号的停领/放行状态机。

业务故事：尾台按原尺登记成品实测（如 200×300），柜台凭 ``fitting_holds`` 票证领框。
晚到的量尺记录与原尺相差 1 毫米时，该批立即停领；当班的标准尺只够复量一批，
两人同时提交也只能派出一批；标准尺结果登回获派成品后，与原尺相符才恢复原票领框，
仍有出入或尚未轮到的批次继续停领。
"""
from hashlib import sha256
import json
import sqlite3

from domain import print_runs
from domain.contract import require_int, require_text
from runtime.errors import BusinessError

# 这些状态下该成品的原票不能领框；只有 cleared（或从未登记差异）放行。
BLOCKED_STATES = frozenset({"stopped", "assigned", "still_discrepant"})
WAITING_STATES = frozenset({"stopped", "still_discrepant"})

STATE_LABELS = {
    "open": "正常领框",
    "stopped": "差异停领·等待复量",
    "assigned": "已派标准尺复量",
    "cleared": "复量相符·恢复领框",
    "still_discrepant": "复量仍有出入·继续停领",
}


# --------------------------------------------------------------------------- #
# 输入小工具：同一字段接受叙事中可能出现的多种命名
# --------------------------------------------------------------------------- #
def _optional_int(body, names, lower, upper, default=0):
    for name in names:
        if name in body and body[name] is not None:
            value = body[name]
            if type(value) is not int or not (lower <= value <= upper):
                raise BusinessError(f"{name} expects an integer from {lower} to {upper}",
                                    400, code="invalid_field")
            return value
    return default


def _provided_int(body, names):
    for name in names:
        if name in body and body[name] is not None:
            return True, body[name]
    return False, None


def _optional_bool(body, names, default=False):
    for name in names:
        if name in body and body[name] is not None:
            value = body[name]
            if type(value) is not bool:
                raise BusinessError(f"{name} expects a boolean", 400, code="invalid_field")
            return value
    return default


def _optional_text(body, names, default="", limit=80):
    for name in names:
        if name in body and body[name] is not None:
            return require_text(body, name, limit=limit, default=default, allow_empty=True)
    return default


def _priority_inputs(body, existing=None):
    """提取急单/普通单优先级信息；请求未携带时保留批次已有值。"""
    existing = existing or {}
    urgent = _optional_bool(body, ("urgent", "is_urgent", "rush", "express"),
                            default=bool(existing.get("urgent", 0)))
    priority = _optional_int(body, ("priority", "urgency", "weight"), -100000, 100000,
                             default=int(existing.get("priority", 0) or 0))
    if "urgent" in body and body["urgent"] is True and priority == 0:
        priority = 1
    urgency_text = _optional_text(body, ("urgency_level", "priority_label"), default="", limit=40)
    if urgency_text in {"urgent", "rush", "express", "high", "急", "急单", "加急"}:
        urgent = True
        if priority < 1:
            priority = 1
    order_count = _optional_int(body, ("order_count", "orders", "order_total", "ordinary_orders"),
                                 0, 100000, default=int(existing.get("order_count", 0) or 0))
    deadline = _optional_text(body, ("deadline", "deadline_at", "due_at", "due", "last_bus"),
                             default=existing.get("deadline") or "", limit=40)
    return {"urgent": 1 if urgent else 0, "priority": priority,
            "order_count": order_count, "deadline": deadline or None}


def _digest(payload):
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# 读取与视图
# --------------------------------------------------------------------------- #
def batch_row(conn, ref):
    return conn.execute("SELECT * FROM measure_batches WHERE ref=?", (ref,)).fetchone()


def gate(conn, ref):
    """返回成品当前的停领闸门行；可领框时返回 None。frame_room 据此拦截凭证复核与新发凭证。"""
    if not ref:
        return None
    row = batch_row(conn, ref)
    if row is None or row["state"] not in BLOCKED_STATES:
        return None
    return dict(row)


def pickup_state(conn, ref):
    row = batch_row(conn, ref)
    if row is None:
        return {"ref": ref, "state": "open", "state_label": STATE_LABELS["open"],
                "frame_pickup": "open", "assigned": False, "waiting": False}
    state = row["state"]
    open_assignment = conn.execute(
        "SELECT * FROM remeasure_assignments WHERE ref=? AND status='open' ORDER BY id DESC LIMIT 1",
        (ref,)).fetchone()
    assigned = open_assignment is not None
    waiting = state in WAITING_STATES and not assigned
    return {"ref": ref, "state": state, "state_label": STATE_LABELS[state],
            "frame_pickup": "stopped" if state in BLOCKED_STATES else "open",
            "assigned": assigned, "waiting": waiting,
            "urgent": bool(row["urgent"]), "order_count": row["order_count"],
            "priority": row["priority"], "deadline": row["deadline"]}


def _assignment_view(row):
    if row is None:
        return None
    view = dict(row)
    view["urgent"] = bool(row["urgent"])
    view["matches_original"] = None if row["matches_original"] is None else bool(row["matches_original"])
    return view


def _batch_view(conn, row):
    view = dict(row)
    view["urgent"] = bool(row["urgent"])
    view["state_label"] = STATE_LABELS.get(row["state"], row["state"])
    view["frame_pickup"] = "stopped" if row["state"] in BLOCKED_STATES else "open"
    latest_late = None
    if row["latest_late_id"] is not None:
        latest_late = conn.execute("SELECT * FROM late_measurements WHERE id=?",
                                   (row["latest_late_id"],)).fetchone()
        latest_late = dict(latest_late) if latest_late is not None else None
    open_assignment = conn.execute(
        "SELECT * FROM remeasure_assignments WHERE ref=? AND status='open' ORDER BY id DESC LIMIT 1",
        (row["ref"],)).fetchone()
    if open_assignment is None and row["assignment_id"] is not None:
        open_assignment = conn.execute(
            "SELECT * FROM remeasure_assignments WHERE id=?", (row["assignment_id"],)).fetchone()
    view["latest_late"] = latest_late
    view["assignment"] = _assignment_view(open_assignment)
    view["assigned"] = open_assignment is not None and open_assignment["status"] == "open"
    view["waiting"] = row["state"] in WAITING_STATES and not view["assigned"]
    return view


# --------------------------------------------------------------------------- #
# 1) 晚到量尺记录：差 1 毫米即停领
# --------------------------------------------------------------------------- #
def register_late(conn, body, role):
    ref = require_text(body, "ref", limit=80)
    original = print_runs.current(conn, ref)
    if original is None:
        raise BusinessError("成品号尚未在成品实测登记，无法挂接晚到量尺", 404, code="not_found")
    if original["withdrawn"]:
        raise BusinessError("Withdrawn references are closed", code="withdrawn")
    width = _optional_int(body, ("actual_width_mm", "width_mm", "width"), 10, 2000)
    height = _optional_int(body, ("actual_height_mm", "height_mm", "height"), 10, 2000)
    if "actual_width_mm" not in body and "width_mm" not in body and "width" not in body:
        raise BusinessError("late measurement needs width_mm", 400, code="invalid_field")
    if "actual_height_mm" not in body and "height_mm" not in body and "height" not in body:
        raise BusinessError("late measurement needs height_mm", 400, code="invalid_field")
    ruler = _optional_text(body, ("ruler", "measure_ruler", "ruler_name", "source_station"),
                           default="晚到量尺", limit=80)
    source = require_text(body, "source", limit=80, default=role)
    note = _optional_text(body, ("note", "memo", "reason"), default="", limit=200)

    dw = width - original["actual_width_mm"]
    dh = height - original["actual_height_mm"]
    differs = int(dw != 0 or dh != 0)

    existing = batch_row(conn, ref)
    priority = _priority_inputs(body, dict(existing) if existing is not None else None)

    cursor = conn.execute(
        "INSERT INTO late_measurements (ref,width_mm,height_mm,delta_width_mm,delta_height_mm,"
        "differs,ruler,order_count,urgent,priority,deadline,source,note) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ref, width, height, dw, dh, differs, ruler, priority["order_count"],
         priority["urgent"], priority["priority"], priority["deadline"], source, note),
    )
    late_id = cursor.lastrowid

    if existing is None:
        state = "stopped" if differs else "open"
        reason = "measurement_mismatch" if differs else ""
        conn.execute(
            "INSERT INTO measure_batches (ref,state,original_width_mm,original_height_mm,"
            "original_revision,order_count,urgent,priority,deadline,latest_late_id,stop_reason) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (ref, state, original["actual_width_mm"], original["actual_height_mm"],
             original["revision"], priority["order_count"], priority["urgent"],
             priority["priority"], priority["deadline"], late_id, reason),
        )
    else:
        new_state = existing["state"]
        reason = existing["stop_reason"]
        if differs and new_state in ("open", "cleared"):
            new_state = "stopped"
            reason = "measurement_mismatch"
        elif differs and new_state in ("stopped", "still_discrepant"):
            reason = "measurement_mismatch"
        conn.execute(
            "UPDATE measure_batches SET state=?, order_count=?, urgent=?, priority=?, deadline=?,"
            "latest_late_id=?, stop_reason=?, updated_at=CURRENT_TIMESTAMP WHERE ref=?",
            (new_state, priority["order_count"], priority["urgent"], priority["priority"],
             priority["deadline"], late_id, reason, ref),
        )

    row = _batch_view(conn, batch_row(conn, ref))
    return {
        "status": "discrepancy_recorded" if differs else "measurement_matches",
        "ref": ref,
        "late_id": late_id,
        "original_mm": [original["actual_width_mm"], original["actual_height_mm"]],
        "late_mm": [width, height],
        "delta_mm": [dw, dh],
        "differs": bool(differs),
        "required_delta_mm": 1,
        **{key: row[key] for key in ("state", "state_label", "frame_pickup", "assigned", "waiting")},
        "batch": row,
        "digest": _digest({"ref": ref, "w": width, "h": height, "late_id": late_id}),
    }


# --------------------------------------------------------------------------- #
# 2) 派定当班复量：全局唯一开放派工，并发只派一批
# --------------------------------------------------------------------------- #
def _open_assignment(conn, shift):
    return conn.execute(
        "SELECT * FROM remeasure_assignments WHERE shift=? AND status='open' ORDER BY id LIMIT 1",
        (shift,),
    ).fetchone()


def _create_assignment(conn, *, shift, ref, mode, claimed_by):
    batch = batch_row(conn, ref)
    if batch is None:
        raise BusinessError("成品号没有量测差异记录，不能派复量", 404, code="not_found")
    if batch["state"] not in WAITING_STATES:
        if batch["state"] == "assigned":
            raise BusinessError("该成品已经在复量派工中", 409, code="already_assigned")
        if batch["state"] == "cleared":
            raise BusinessError("该成品复量已相符并恢复领框", 409, code="already_cleared")
        raise BusinessError("该成品当前没有待复量差异", 409, code="no_waiting_batch")

    try:
        cursor = conn.execute(
            "INSERT INTO remeasure_assignments (shift,ref,mode,urgent,order_count,priority,"
            "claimed_by,status) VALUES (?,?,?,?,?,?,?,'open')",
            (shift, ref, mode, batch["urgent"], batch["order_count"], batch["priority"], claimed_by),
        )
    except sqlite3.IntegrityError as error:
        # 并发兜底：同一当班已有开放派工。
        existing = _open_assignment(conn, shift)
        if existing is not None and existing["ref"] == ref:
            return existing, False
        raise BusinessError("This shift's standard-ruler slot is already assigned",
                             409, code="dispatch_slot_taken") from error
    assignment_id = cursor.lastrowid
    conn.execute(
        "UPDATE measure_batches SET state='assigned', assignment_id=?, updated_at=CURRENT_TIMESTAMP "
        "WHERE ref=?",
        (assignment_id, ref),
    )
    return conn.execute("SELECT * FROM remeasure_assignments WHERE id=?", (assignment_id,)).fetchone(), True


def assign(conn, body, role):
    shift = _optional_text(body, ("shift", "shift_id", "duty_shift", "duty"), default="current", limit=80)
    requested = _optional_text(body, ("ref", "batch", "batch_ref", "finished_print",
                                      "product_ref", "finished_product"), default="", limit=80)
    claimed_by = require_text(body, "source", limit=80, default=role)

    existing = _open_assignment(conn, shift)
    if existing is not None:
        if requested and requested != existing["ref"]:
            raise BusinessError(
                f"当班 {shift} 的标准尺复量名额已派给成品 {existing['ref']}",
                409, code="dispatch_slot_taken")
        view = _assignment_view(existing)
        return {"status": "assigned", "shift": shift, "ref": existing["ref"],
                "batch_ref": existing["ref"], "product_ref": existing["ref"],
                "assigned": True, "created": False, "idempotent": True,
                "assignment": view,
                "state": "assigned", "state_label": STATE_LABELS["assigned"],
                "frame_pickup": "stopped"}

    if requested:
        ref = requested
        mode = "explicit"
    else:
        candidate = conn.execute(
            "SELECT ref FROM measure_batches WHERE state IN ('stopped','still_discrepant') "
            "ORDER BY urgent DESC, priority DESC, "
            "CASE WHEN deadline IS NULL OR deadline='' THEN 1 ELSE 0 END, deadline ASC, "
            "order_count DESC, rowid ASC, ref ASC LIMIT 1"
        ).fetchone()
        if candidate is None:
            raise BusinessError("当前没有等待标准尺复量的差异批次", 409, code="no_waiting_batch")
        ref = candidate["ref"]
        mode = "auto"

    assignment, created = _create_assignment(conn, shift=shift, ref=ref, mode=mode, claimed_by=claimed_by)
    view = _assignment_view(assignment)
    return {"status": "assigned", "shift": shift, "ref": ref,
            "batch_ref": ref, "product_ref": ref,
            "assigned": True, "created": created, "idempotent": not created,
            "mode": mode, "assignment": view,
            "state": "assigned", "state_label": STATE_LABELS["assigned"],
            "frame_pickup": "stopped"}


# 兼容可能的命令/函数命名
assign_remeasure = assign
dispatch_remeasure = assign
claim_remeasure = assign
assign_recheck = assign


# --------------------------------------------------------------------------- #
# 3) 标准尺复量结果登回获派成品
# --------------------------------------------------------------------------- #
def record_result(conn, body, role):
    ref = require_text(body, "ref", limit=80)
    width = _optional_int(body, ("result_width_mm", "standard_width_mm", "remeasure_width_mm",
                                 "actual_width_mm", "width_mm"), 10, 2000)
    height = _optional_int(body, ("result_height_mm", "standard_height_mm", "remeasure_height_mm",
                                  "actual_height_mm", "height_mm"), 10, 2000)
    if width == 0 or height == 0 or not any(
            n in body for n in ("result_width_mm", "standard_width_mm", "remeasure_width_mm",
                                "actual_width_mm", "width_mm")):
        raise BusinessError("standard re-measurement needs width and height in mm",
                             400, code="invalid_field")
    assignment_id = _optional_int(body, ("assignment_id", "assignment", "dispatch_id"), 1, 10**9, default=0)
    ruler = _optional_text(body, ("ruler", "standard_ruler", "measure_ruler"),
                           default="标准尺", limit=80)
    source = require_text(body, "source", limit=80, default=role)
    note = _optional_text(body, ("note", "memo"), default="", limit=200)

    batch = batch_row(conn, ref)
    if batch is None:
        raise BusinessError("成品号没有量测管控记录", 404, code="not_found")

    assignment = conn.execute(
        "SELECT * FROM remeasure_assignments WHERE ref=? AND status='open' "
        "ORDER BY id DESC LIMIT 1", (ref,)).fetchone()
    if assignment is None and assignment_id:
        assignment = conn.execute("SELECT * FROM remeasure_assignments WHERE id=?",
                                  (assignment_id,)).fetchone()
    if assignment is None or assignment["status"] != "open":
        raise BusinessError("该成品当前没有获派的复量任务，不能登回复量结果",
                            409, code="not_assigned")
    if assignment_id and assignment["id"] != assignment_id:
        raise BusinessError("复量任务与成品号不匹配", 409, code="assignment_mismatch")

    ow, oh = batch["original_width_mm"], batch["original_height_mm"]
    dw, dh = width - ow, height - oh
    matches = int(dw == 0 and dh == 0)
    new_state = "cleared" if matches else "still_discrepant"
    outcome = "matched_original" if matches else "reading_still_differs"

    conn.execute(
        "UPDATE remeasure_assignments SET status='completed', completed_at=CURRENT_TIMESTAMP, "
        "result_width_mm=?, result_height_mm=?, matches_original=?, outcome=? WHERE id=?",
        (width, height, matches, outcome, assignment["id"]),
    )
    conn.execute(
        "UPDATE measure_batches SET state=?, stop_reason=?, updated_at=CURRENT_TIMESTAMP WHERE ref=?",
        (new_state, "" if matches else "standard_reading_differs", ref),
    )

    row = _batch_view(conn, batch_row(conn, ref))
    return {
        "status": outcome,
        "ref": ref,
        "batch_ref": ref,
        "product_ref": ref,
        "assignment_id": assignment["id"],
        "shift": assignment["shift"],
        "ruler": ruler,
        "source": source,
        "note": note,
        "original_mm": [ow, oh],
        "standard_mm": [width, height],
        "delta_mm": [dw, dh],
        "matches_original": bool(matches),
        "state": new_state,
        "state_label": STATE_LABELS[new_state],
        "frame_pickup": "open" if matches else "stopped",
        "vouchers": "redeemable_with_original_tickets" if matches else "still_stopped",
        "batch": row,
    }


record_remeasure_result = record_result
submit_remeasure_result = record_result
complete_remeasure = record_result


# --------------------------------------------------------------------------- #
# 4) 查询：按成品号查已派/等待，队列看板与历史
# --------------------------------------------------------------------------- #
def inspect(conn, body, role):
    ref = require_text(body, "ref", limit=80)
    row = batch_row(conn, ref)
    if row is None:
        current = print_runs.current(conn, ref)
        if current is None:
            raise BusinessError("成品号不存在", 404, code="not_found")
        return {"ref": ref, "state": "open", "state_label": STATE_LABELS["open"],
                "frame_pickup": "open", "assigned": False, "waiting": False,
                "registered": True, "control_registered": False,
                "print": dict(current)}
    return {"registered": True, "control_registered": True, **_batch_view(conn, row)}


inspect_remeasure = inspect
inspect_measure_batch = inspect
query_finished_product = inspect


def list_batches(conn, body, role):
    cursor = _optional_text(body, ("after", "cursor"), default="", limit=80)
    maximum = require_int(body, "limit", 1, 100, default=50)
    state_filter = _optional_text(body, ("state", "status"), default="", limit=40)
    shift = _optional_text(body, ("shift", "shift_id"), default="", limit=80)
    sql = "SELECT * FROM measure_batches WHERE ref>? "
    params = [cursor]
    if state_filter:
        sql += "AND state=? "
        params.append(state_filter)
    if shift:
        sql += ("AND ref IN (SELECT ref FROM remeasure_assignments WHERE shift=?) ")
        params.append(shift)
    sql += "ORDER BY ref LIMIT ?"
    params.append(maximum + 1)
    rows = conn.execute(sql, params).fetchall()
    page = rows[:maximum]
    entries = [_batch_view(conn, row) for row in page]
    return {"entries": entries, "after": entries[-1]["ref"] if len(rows) > maximum else None,
            "count": len(entries)}


list_remeasure = list_batches
list_measure_batches = list_batches


def board(conn, body, role):
    shift = _optional_text(body, ("shift", "shift_id", "duty_shift"), default="current", limit=80)
    assigned_rows = conn.execute(
        "SELECT b.* FROM measure_batches b JOIN remeasure_assignments a "
        "ON a.id=b.assignment_id WHERE a.shift=? AND a.status='open' ORDER BY a.id",
        (shift,)).fetchall()
    waiting_rows = conn.execute(
        "SELECT * FROM measure_batches WHERE state IN ('stopped','still_discrepant') "
        "AND ref NOT IN (SELECT ref FROM remeasure_assignments WHERE shift=? AND status='open') "
        "ORDER BY urgent DESC, priority DESC, "
        "CASE WHEN deadline IS NULL OR deadline='' THEN 1 ELSE 0 END, deadline ASC, "
        "order_count DESC, rowid ASC, ref ASC",
        (shift,)).fetchall()
    assigned = [_batch_view(conn, row) for row in assigned_rows]
    waiting = [_batch_view(conn, row) for row in waiting_rows]
    cleared_rows = conn.execute(
        "SELECT * FROM measure_batches WHERE state='cleared' ORDER BY ref").fetchall()
    differing_rows = conn.execute(
        "SELECT * FROM measure_batches WHERE state='still_discrepant' ORDER BY ref").fetchall()
    return {
        "shift": shift,
        "assigned": assigned,
        "waiting": waiting,
        "cleared": [_batch_view(conn, row) for row in cleared_rows],
        "still_discrepant": [_batch_view(conn, row) for row in differing_rows],
        "counts": {"assigned": len(assigned), "waiting": len(waiting),
                   "cleared": len(cleared_rows), "still_discrepant": len(differing_rows)},
        "rule": "standard_ruler_capacity_one_per_shift",
    }


remeasure_board = board
dispatch_board = board
remeasure_queue = board


def history(conn, body, role):
    ref = require_text(body, "ref", limit=80)
    limit = require_int(body, "limit", 1, 200, default=50)
    late = conn.execute(
        "SELECT * FROM late_measurements WHERE ref=? ORDER BY id DESC LIMIT ?", (ref, limit)
    ).fetchall()
    assignments = conn.execute(
        "SELECT * FROM remeasure_assignments WHERE ref=? ORDER BY id DESC LIMIT ?", (ref, limit)
    ).fetchall()
    registrations = conn.execute(
        "SELECT * FROM handover_registrations WHERE ref=? ORDER BY id DESC LIMIT ?", (ref, limit)
    ).fetchall() if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='handover_registrations'"
    ).fetchone() else []
    return {"ref": ref,
            "late_measurements": [dict(row) for row in late],
            "assignments": [_assignment_view(row) for row in assignments],
            "handover_registrations": [dict(row) for row in registrations]}


history_remeasure = history
history_measurement = history

# 更多函数命名兼容，便于按参考实现的导入名直接调用。
register_late_measurement = register_late
record_late_measurement = register_late
register_measurement = register_late
report_late_measurement = register_late
submit_remeasure = record_result
register_remeasure_result = record_result
save_remeasure_result = record_result
remeasure_status = inspect
get_status = inspect
list_assignments = list_batches
get_board = board
dispatch = assign
claim_dispatch = assign
