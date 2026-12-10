"""任务 0160 场景回归：交班补登保票、64 票 250ms 复核、1mm 差异停领、
当班一批复量的并发独占派工、按成品号查询、标准尺结果放行/继续停领。"""
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from domain import briefs, frame_room, frames, handover, print_runs, protect_zones, remeasure, stock
from domain.seed import seed, samples
from runtime import dispatch
from runtime.storage import transaction
from tests.support import BusinessCase


def build_chain(conn, ref, order_ref, unit_count=1):
    """为一个成品号补齐 实测→保护区域→框规→库存→配幅，返回该批的凭证票号。"""
    print_runs.apply(conn, {
        "ref": ref, "order_ref": order_ref, "actual_width_mm": 200,
        "actual_height_mm": 300, "coated_surface": "lustre",
        "measure_station": "尾台尺规"}, "operator")
    protect_zones.apply(conn, {
        "ref": f"zone-{ref}", "left_bp": 1500, "top_bp": 2000,
        "right_bp": 8500, "bottom_bp": 8500, "subject": "题名与人数区域",
        "print_runs": ref}, "operator")
    sku = f"FRM-{ref.replace('-', '').upper()[:24]}"
    frames.apply(conn, {
        "ref": f"profile-{ref}", "sku": sku, "visible_width_mm": 192,
        "visible_height_mm": 282, "bed_width_mm": 198, "bed_height_mm": 292,
        "finish": "oak", "allow_turn": True, "price_cents": 11900}, "admin")
    stock.apply(conn, {
        "ref": f"stock-{ref}", "lot_sku": sku, "bin_code": "B-09",
        "counted": max(unit_count, 1), "damaged": 0, "on_sale": True,
        "frames": f"profile-{ref}"}, "admin")
    briefs.apply(conn, {
        "ref": f"fit-{ref}", "margin_mm": 5, "mat_limit_mm": 20,
        "crop_limit_bp": 1300, "copies": 1, "allow_rotation": True,
        "protect_zones": f"zone-{ref}"}, "operator")
    offers = frame_room.list_fits(conn, {"fitting": f"fit-{ref}"}, "viewer")["fits"]
    offer = next(item for item in offers if item["profile"] == f"profile-{ref}")
    tickets = []
    for index in range(unit_count):
        held = frame_room.issue(conn, {
            "request": f"{ref}-order-{index}", "fitting": f"fit-{ref}",
            "lot": offer["lot"], "revisions": offer["revisions"]}, "operator")
        tickets.append(held["ticket"])
    return tickets


class HandoverVoucherTests(BusinessCase):
    kind = "print_runs"

    def issue_sixty_four_tickets(self):
        source = samples()["stock"]
        stock.apply(self.conn, {**source, "expected_revision": 1,
                                 "counted": 65, "damaged": 1}, "admin")
        offer = frame_room.list_fits(self.conn, {"fitting": "fit-coast"}, "viewer")["fits"][0]
        tickets = []
        for index in range(64):
            held = frame_room.issue(self.conn, {
                "request": f"counter-ticket-{index:03d}", "fitting": "fit-coast",
                "lot": offer["lot"], "revisions": offer["revisions"]}, "operator")
            tickets.append(held["ticket"])
        return tickets

    def test_three_reregistrations_keep_all_original_tickets_and_250ms_pass(self):
        payload = self.payload  # 200x300 @ 尾台尺规，与故事一致
        tickets = self.issue_sixty_four_tickets()
        self.assertEqual(len(tickets), 64)

        for turn in range(3):
            receipt = handover.reregister(self.conn, {**payload, "photo_count": 64,
                                                     "shift": "交班"}, "operator")
            self.assertEqual(receipt["status"], "handover_registered")
            self.assertFalse(receipt["revised"])
            self.assertEqual(receipt["revision"], 1)
            self.assertTrue(receipt["same_facts"])

        revisions = print_runs.history(self.conn, {"ref": payload["ref"], "limit": 10}, "operator")["revisions"]
        self.assertEqual([row["revision"] for row in revisions], [1])

        # 逐张复核 64 张原票（同一连接的热路径）必须在 250ms 内查完。
        started = time.perf_counter()
        statuses = [frame_room.inspect_hold(self.conn, {"ticket": ticket}, "viewer")["status"]
                    for ticket in tickets]
        loop_ms = (time.perf_counter() - started) * 1000
        self.assertEqual(set(statuses), {"held"})
        self.assertLess(loop_ms, 250, f"64 ticket loop took {loop_ms:.1f}ms")

        # 柜台一遍批量复核：一次调用返回 64 张结果。
        started = time.perf_counter()
        report = frame_room.verify_tickets(self.conn, {"tickets": tickets}, "operator")
        wall_ms = (time.perf_counter() - started) * 1000
        self.assertEqual(report["checked"], 64)
        self.assertEqual(report["redeemable"], 64)
        self.assertTrue(report["all_redeemable"])
        self.assertTrue(report["within_250_ms"])
        self.assertLess(wall_ms, 250)
        by_ref = frame_room.verify_tickets(self.conn, {"ref": payload["ref"]}, "operator")
        self.assertEqual((by_ref["checked"], by_ref["redeemable"]), (64, 64))

    def test_changed_facts_at_handover_are_not_silently_reregistered(self):
        with self.assertRaises(Exception) as failure:
            handover.reregister(self.conn, {**self.payload, "actual_width_mm": 201}, "operator")
        self.assertEqual(failure.exception.code, "handover_facts_changed")
        self.assertEqual(print_runs.current(self.conn, self.payload["ref"])["revision"], 1)

    def test_handover_flag_on_finished_print_and_batch_mode_of_inspect_hold(self):
        tickets = self.issue_sixty_four_tickets()
        flagged = print_runs.apply(self.conn, {**self.payload, "handover": True}, "operator")
        self.assertEqual(flagged["revision"], 1)
        self.assertEqual(print_runs.current(self.conn, self.payload["ref"])["revision"], 1)
        batch_via_inspect = frame_room.inspect_hold(
            self.conn, {"tickets": tickets}, "operator")
        self.assertEqual((batch_via_inspect["checked"], batch_via_inspect["redeemable"]),
                         (64, 64))


class RemeasureWorkflowTests(BusinessCase):
    kind = "print_runs"

    def setUp(self):
        super().setUp()
        self.urgent_tickets = build_chain(self.conn, "batch-urgent", "URG-LAST-BUS", 1)
        self.ordinary_tickets = build_chain(self.conn, "batch-ordinary", "ORD-EIGHT", 8)
        remeasure.register_late(self.conn, {
            "ref": "batch-urgent", "actual_width_mm": 201, "actual_height_mm": 300,
            "urgent": True, "order_count": 1}, "operator")
        remeasure.register_late(self.conn, {
            "ref": "batch-ordinary", "actual_width_mm": 201, "actual_height_mm": 300,
            "urgent": False, "order_count": 8}, "operator")

    def test_one_mm_difference_stops_both_batches_and_tickets(self):
        for ref, tickets in (("batch-urgent", self.urgent_tickets),
                              ("batch-ordinary", self.ordinary_tickets)):
            view = remeasure.inspect(self.conn, {"ref": ref}, "viewer")
            self.assertEqual(view["state"], "stopped")
            self.assertEqual(view["frame_pickup"], "stopped")
            report = frame_room.verify_tickets(self.conn, {"tickets": tickets}, "operator")
            self.assertEqual(report["redeemable"], 0)
            self.assertEqual(report["stopped"], len(tickets))
            self.assertTrue(all(item["reason"] == "measurement_discrepancy"
                                for item in report["results"]))
            for ticket in tickets:
                checked = frame_room.inspect_hold(self.conn, {"ticket": ticket}, "viewer")
                self.assertEqual(checked["status"], "stopped")
                self.assertEqual(checked["reason"], "measurement_discrepancy")

    def test_auto_dispatch_picks_urgent_batch_and_query_shows_assigned_vs_waiting(self):
        result = remeasure.assign(self.conn, {"shift": "current"}, "operator")
        self.assertEqual(result["ref"], "batch-urgent")
        self.assertEqual(result["mode"], "auto")
        self.assertTrue(result["created"])

        urgent = remeasure.inspect(self.conn, {"ref": "batch-urgent"}, "viewer")
        ordinary = remeasure.inspect(self.conn, {"ref": "batch-ordinary"}, "viewer")
        self.assertEqual(urgent["state"], "assigned")
        self.assertTrue(urgent["assigned"])
        self.assertEqual(ordinary["state"], "stopped")
        self.assertTrue(ordinary["waiting"])

        board = remeasure.board(self.conn, {"shift": "current"}, "operator")
        self.assertEqual([b["ref"] for b in board["assigned"]], ["batch-urgent"])
        self.assertEqual([b["ref"] for b in board["waiting"]], ["batch-ordinary"])

        # 同一当班的第二次派工（哪怕另一个人提交）只返回已派的这一批。
        again = remeasure.assign(self.conn, {"shift": "current"}, "operator")
        self.assertEqual(again["ref"], "batch-urgent")
        self.assertFalse(again["created"])
        with self.assertRaises(Exception) as conflict:
            remeasure.assign(self.conn, {"shift": "current", "ref": "batch-ordinary"}, "operator")
        self.assertEqual(conflict.exception.code, "dispatch_slot_taken")

    def test_matching_standard_reading_restores_original_tickets(self):
        remeasure.assign(self.conn, {"ref": "batch-urgent"}, "operator")
        result = remeasure.record_result(self.conn, {
            "ref": "batch-urgent", "width_mm": 200, "height_mm": 300,
            "ruler": "标准尺"}, "operator")
        self.assertTrue(result["matches_original"])
        self.assertEqual(result["state"], "cleared")
        self.assertEqual(result["frame_pickup"], "open")

        report = frame_room.verify_tickets(self.conn, {"tickets": self.urgent_tickets}, "operator")
        self.assertEqual((report["checked"], report["redeemable"]), (1, 1))
        checked = frame_room.inspect_hold(self.conn, {"ticket": self.urgent_tickets[0]}, "viewer")
        self.assertEqual(checked["status"], "held")

        # 还没轮到复量的八张普通单继续停领，且不能登结果。
        ordinary = remeasure.inspect(self.conn, {"ref": "batch-ordinary"}, "viewer")
        self.assertTrue(ordinary["waiting"])
        with self.assertRaises(Exception) as no_assignment:
            remeasure.record_result(self.conn, {"ref": "batch-ordinary",
                                                "width_mm": 200, "height_mm": 300}, "operator")
        self.assertEqual(no_assignment.exception.code, "not_assigned")
        report = frame_room.verify_tickets(self.conn, {"tickets": self.ordinary_tickets}, "operator")
        self.assertEqual(report["redeemable"], 0)
        self.assertEqual(report["stopped"], 8)

    def test_still_differing_standard_reading_keeps_batch_stopped(self):
        remeasure.assign(self.conn, {"ref": "batch-urgent"}, "operator")
        result = remeasure.record_result(self.conn, {
            "ref": "batch-urgent", "width_mm": 201, "height_mm": 300}, "operator")
        self.assertFalse(result["matches_original"])
        self.assertEqual(result["state"], "still_discrepant")
        self.assertEqual(result["frame_pickup"], "stopped")
        report = frame_room.verify_tickets(self.conn, {"tickets": self.urgent_tickets}, "operator")
        self.assertEqual(report["redeemable"], 0)
        self.assertEqual(report["stopped"], 1)

    def test_new_voucher_issuance_is_blocked_while_batch_stopped(self):
        offer = frame_room.list_fits(self.conn, {"fitting": "fit-batch-urgent"}, "viewer")["fits"][0]
        with self.assertRaises(Exception) as blocked:
            frame_room.issue(self.conn, {
                "request": "new-urgent-ticket", "fitting": "fit-batch-urgent",
                "lot": offer["lot"], "revisions": offer["revisions"]}, "operator")
        self.assertEqual(blocked.exception.code, "batch_stopped")

    def test_command_aliases_are_registered_to_same_handlers(self):
        from domain import commands
        # 派工别名在同一连接上执行（与 BusinessCase 的未提交事务共用连接）。
        outcome = commands.OPERATIONS["dispatch-remeasure"][0](
            self.conn, {"shift": "alias-shift"}, "operator")
        self.assertEqual(outcome["ref"], "batch-urgent")
        queried = commands.OPERATIONS["query-finished-product"][0](
            self.conn, {"ref": "batch-ordinary"}, "viewer")
        self.assertEqual(queried["state"], "stopped")
        checked = commands.OPERATIONS["verify-frame-tickets"][0](
            self.conn, {"tickets": self.ordinary_tickets}, "viewer")
        self.assertEqual(checked["stopped"], 8)
        # 角色表：写命令仅班组，读/复核命令全员。
        self.assertIn("operator", commands.OPERATIONS["assign-remeasure"][1])
        self.assertNotIn("viewer", commands.OPERATIONS["assign-remeasure"][1])
        self.assertIn("viewer", commands.OPERATIONS["verify-frame-holds"][1])
        self.assertIn("viewer", commands.OPERATIONS["inspect-remeasure"][1])


class ConcurrentDispatchTests(unittest.TestCase):
    """两个当班同时提交不同批次的派工，数据库层面也只能落成一批。"""

    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.path = str(Path(self.directory) / "concurrent.sqlite3")
        with transaction(self.path) as conn:
            seed(conn)
            self.ra_tickets = build_chain(conn, "ra", "order-a", 1)
            self.rb_tickets = build_chain(conn, "rb", "order-b", 8)
            remeasure.register_late(conn, {"ref": "ra", "actual_width_mm": 201,
                                           "actual_height_mm": 300, "urgent": True,
                                           "order_count": 1}, "operator")
            remeasure.register_late(conn, {"ref": "rb", "actual_width_mm": 201,
                                           "actual_height_mm": 300, "urgent": False,
                                           "order_count": 8}, "operator")

    def test_dispatch_aliases_and_batch_verify_over_connections(self):
        board = dispatch.invoke("remeasure-board", {"shift": "current"}, "viewer", self.path)
        self.assertEqual([item["ref"] for item in board["waiting"]], ["ra", "rb"])
        report = dispatch.invoke("verify-frame-holds", {"tickets": self.rb_tickets},
                                "operator", self.path)
        self.assertEqual((report["checked"], report["stopped"]), (8, 8))
        receipt = dispatch.invoke("handover-finished-print", {
            "ref": "print-coast", "order_ref": "CST-082", "actual_width_mm": 200,
            "actual_height_mm": 300, "coated_surface": "lustre",
            "measure_station": "尾台尺规"}, "operator", self.path)
        self.assertEqual(receipt["revision"], 1)
        self.assertFalse(receipt["revised"])

    def test_two_concurrent_explicit_claims_create_one_assignment(self):
        barrier = threading.Barrier(2)
        outcomes, errors = [], []

        def claim(ref):
            barrier.wait()
            try:
                outcomes.append(dispatch.invoke(
                    "assign-remeasure", {"shift": "day", "ref": ref}, "operator", self.path))
            except Exception as error:  # 两个并发请求只有一个能抢到唯一名额
                errors.append(getattr(error, "code", type(error).__name__))

        threads = [threading.Thread(target=claim, args=(ref,)) for ref in ("ra", "rb")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
            self.assertFalse(thread.is_alive())

        with transaction(self.path, write=False) as conn:
            rows = conn.execute(
                "SELECT ref, COUNT(*) FROM remeasure_assignments "
                "WHERE shift='day' AND status='open' GROUP BY ref").fetchall()
            total = conn.execute(
                "SELECT COUNT(*) FROM remeasure_assignments WHERE shift='day' AND status='open'"
            ).fetchone()[0]
        self.assertEqual(total, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(outcomes) + len(errors), 2)
        # 胜出者是其中一个显式批次；失败者收到名额冲突。
        if outcomes:
            self.assertIn(outcomes[0]["ref"], ("ra", "rb"))
        if errors:
            self.assertIn("dispatch_slot_taken", errors)

    def test_two_concurrent_auto_claims_return_the_same_single_batch(self):
        barrier = threading.Barrier(2)
        outcomes, errors = [], []

        def claim():
            barrier.wait()
            try:
                outcomes.append(dispatch.invoke(
                    "dispatch-remeasure", {"shift": "night"}, "operator", self.path))
            except Exception as error:
                errors.append(getattr(error, "code", type(error).__name__))

        threads = [threading.Thread(target=claim) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual({item["ref"] for item in outcomes}, {"ra"})  # 急单优先
        with transaction(self.path, write=False) as conn:
            total = conn.execute(
                "SELECT COUNT(*) FROM remeasure_assignments WHERE shift='night' AND status='open'"
            ).fetchone()[0]
        self.assertEqual(total, 1)


if __name__ == "__main__":
    unittest.main()
