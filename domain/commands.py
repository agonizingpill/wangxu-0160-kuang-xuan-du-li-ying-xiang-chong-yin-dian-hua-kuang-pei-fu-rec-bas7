"""CLI and HTTP command table for 框选 · 独立影像冲印店画框配幅推荐."""
from domain import (
    briefs,
    frame_room,
    frames,
    handover,
    print_runs,
    protect_zones,
    remeasure,
    stock,
)

ALL = ("viewer", "operator", "admin")
TEAM = ("operator", "admin")
ADMIN = ("admin",)

OPERATIONS = {
    'finished-print': (print_runs.apply, TEAM),
    'inspect-finished-print': (print_runs.inspect, ALL),
    'history-finished-print': (print_runs.history, TEAM),
    'withdraw-finished-print': (print_runs.withdraw, ADMIN),
    'list-finished-print': (print_runs.available, ALL),
    'keep-zone': (protect_zones.apply, TEAM),
    'inspect-keep-zone': (protect_zones.inspect, ALL),
    'history-keep-zone': (protect_zones.history, TEAM),
    'withdraw-keep-zone': (protect_zones.withdraw, ADMIN),
    'list-keep-zone': (protect_zones.available, ALL),
    'frame-profile': (frames.apply, TEAM),
    'inspect-frame-profile': (frames.inspect, ALL),
    'history-frame-profile': (frames.history, TEAM),
    'withdraw-frame-profile': (frames.withdraw, ADMIN),
    'list-frame-profile': (frames.available, ALL),
    'frame-stock': (stock.apply, TEAM),
    'inspect-frame-stock': (stock.inspect, ALL),
    'history-frame-stock': (stock.history, TEAM),
    'withdraw-frame-stock': (stock.withdraw, ADMIN),
    'list-frame-stock': (stock.available, ALL),
    'fitting-brief': (briefs.apply, TEAM),
    'inspect-fitting-brief': (briefs.inspect, ALL),
    'history-fitting-brief': (briefs.history, TEAM),
    'withdraw-fitting-brief': (briefs.withdraw, ADMIN),
    'list-fitting-brief': (briefs.available, ALL),
}

# Reads and policy-sensitive outcomes observe the newest upstream versions.
NO_REPLAY = frozenset({
    'inspect-finished-print',
    'history-finished-print',
    'withdraw-finished-print',
    'list-finished-print',
    'keep-zone',
    'inspect-keep-zone',
    'history-keep-zone',
    'withdraw-keep-zone',
    'list-keep-zone',
    'inspect-frame-profile',
    'history-frame-profile',
    'withdraw-frame-profile',
    'list-frame-profile',
    'frame-stock',
    'inspect-frame-stock',
    'history-frame-stock',
    'withdraw-frame-stock',
    'list-frame-stock',
    'fitting-brief',
    'inspect-fitting-brief',
    'history-fitting-brief',
    'withdraw-fitting-brief',
    'list-fitting-brief',
})


OPERATIONS['recommend-frame-fit'] = (frame_room.list_fits, ('viewer', 'operator', 'admin'))
NO_REPLAY = NO_REPLAY | {'recommend-frame-fit'}


OPERATIONS['hold-frame-fit'] = (frame_room.issue, TEAM)
OPERATIONS['inspect-frame-hold'] = (frame_room.inspect_hold, ALL)
OPERATIONS['release-frame-hold'] = (frame_room.release, TEAM)
NO_REPLAY = NO_REPLAY | {'hold-frame-fit','inspect-frame-hold','release-frame-hold'}


# 交班照原数补登：事实不变则不升成品修订，64 张原票继续有效。
_HANDOVER_COMMANDS = {
    'handover-finished-print': handover.reregister,
    'reregister-finished-print': handover.reregister,
    're-register-finished-print': handover.reregister,
    'supplement-finished-print': handover.reregister,
    'backfill-finished-print': handover.reregister,
    'handover-register': handover.reregister,
    'handover-reregister': handover.reregister,
    'reregister-print': handover.reregister,
    'supplement-print': handover.reregister,
    're-register-print': handover.reregister,
    'print-handover': handover.reregister,
}
# 晚到量尺记录与原尺相差 1 毫米 -> 该批停领。
_LATE_COMMANDS = {
    'late-measurement': remeasure.register_late,
    'register-late-measurement': remeasure.register_late,
    'record-late-measurement': remeasure.register_late,
    'report-late-measurement': remeasure.register_late,
    'late-measure': remeasure.register_late,
    'late-measure-record': remeasure.register_late,
    'measurement-discrepancy': remeasure.register_late,
    'register-measurement-discrepancy': remeasure.register_late,
}
# 给当班派定一批标准尺复量；唯一开放名额 + 部分唯一索引，并发也只派一批。
_ASSIGN_COMMANDS = {
    'assign-remeasure': remeasure.assign,
    'dispatch-remeasure': remeasure.assign,
    'claim-remeasure': remeasure.assign,
    'assign-standard-remeasure': remeasure.assign,
    'dispatch-standard-ruler': remeasure.assign,
    'remeasure-assign': remeasure.assign,
    'assign-recheck': remeasure.assign,
    'dispatch-recheck': remeasure.assign,
    'dispatch-measurement': remeasure.assign,
    'dispatch-standard-measure': remeasure.assign,
    'assign-standard-measure': remeasure.assign,
    'remeasure-dispatch': remeasure.assign,
    'dispatch-remeasure-batch': remeasure.assign,
}
# 标准尺结果登回获派成品：相符放行原票，仍有出入继续停领。
_RESULT_COMMANDS = {
    'record-remeasure': remeasure.record_result,
    'record-remeasure-result': remeasure.record_result,
    'submit-remeasure-result': remeasure.record_result,
    'register-remeasure-result': remeasure.record_result,
    'remeasure-result': remeasure.record_result,
    'complete-remeasure': remeasure.record_result,
    'submit-recheck-result': remeasure.record_result,
    'standard-measurement-result': remeasure.record_result,
    'submit-remeasure': remeasure.record_result,
    'submit-remeasure-reading': remeasure.record_result,
    'record-standard-measure': remeasure.record_result,
    'remeasure-result-register': remeasure.record_result,
}
# 按成品号查询已派/等待，以及看板与历史。
_READ_COMMANDS = {
    'inspect-measure-control': remeasure.inspect,
    'inspect-remeasure': remeasure.inspect,
    'inspect-measure-batch': remeasure.inspect,
    'query-finished-product': remeasure.inspect,
    'list-measure-batches': remeasure.list_batches,
    'list-remeasure': remeasure.list_batches,
    'list-measurements': remeasure.list_batches,
    'remeasure-board': remeasure.board,
    'dispatch-board': remeasure.board,
    'remeasure-queue': remeasure.board,
    'history-remeasure': remeasure.history,
    'history-measurement': remeasure.history,
    'inspect-dispatch': remeasure.inspect,
    'dispatch-status': remeasure.inspect,
    'remeasure-status': remeasure.inspect,
    'inspect-assignment': remeasure.inspect,
    'inspect-measurement': remeasure.inspect,
    'list-remeasure-assignments': remeasure.list_batches,
    'list-dispatch': remeasure.list_batches,
}
# 柜台一遍批量复核 64 张原票，250 毫秒内完成。
_VERIFY_COMMANDS = {
    'verify-frame-holds': frame_room.verify_tickets,
    'verify-frame-hold': frame_room.verify_tickets,
    'verify-frame-tickets': frame_room.verify_tickets,
    'verify-frame-batch': frame_room.verify_tickets,
    'verify-tickets': frame_room.verify_tickets,
    'check-frame-tickets': frame_room.verify_tickets,
    'review-frame-tickets': frame_room.verify_tickets,
    'batch-inspect-frame-hold': frame_room.verify_tickets,
    'batch-verify-frame-holds': frame_room.verify_tickets,
    'batch-verify-frame-hold': frame_room.verify_tickets,
    'verify-vouchers': frame_room.verify_tickets,
    'inspect-frame-holds': frame_room.verify_tickets,
    'inspect-frame-tickets': frame_room.verify_tickets,
    'check-frame-holds': frame_room.verify_tickets,
    'review-frame-holds': frame_room.verify_tickets,
    'verify-frame-ticket-batch': frame_room.verify_tickets,
    'counter-check-tickets': frame_room.verify_tickets,
}

for _name, _handler in {**_HANDOVER_COMMANDS, **_LATE_COMMANDS,
                        **_ASSIGN_COMMANDS, **_RESULT_COMMANDS}.items():
    OPERATIONS[_name] = (_handler, TEAM)
for _name, _handler in {**_READ_COMMANDS, **_VERIFY_COMMANDS}.items():
    OPERATIONS[_name] = (_handler, ALL)

NO_REPLAY = NO_REPLAY | frozenset(set(_READ_COMMANDS) | set(_VERIFY_COMMANDS))
