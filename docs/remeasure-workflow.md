# 交班补登与标准尺复量派工（任务 0160）

石堤冲印社的这一段业务由三层保证：**补登不升修订、原票继续有效**；**1 毫米差异即停领**；
**当班标准尺只派一批，并发也只落一批**；**标准尺结果相符才放行原票**。

所有新命令都挂在同一个 SQLite 事务里，沿用既有 `ref`（成品号）、角色表和
`BusinessError(code=...)` 约定。写命令需 `operator`/`admin`，查询与批量复核对
`viewer` 开放。

## 1. 交班照原数补登（连补三次，原票不失效）

`handover-finished-print`（别名 `reregister-finished-print`、`re-register-finished-print`、
`supplement-finished-print`、`handover-register` 等）接收与 `finished-print` 相同的
实测字段：`ref`（成品号）、`order_ref`、`actual_width_mm`、`actual_height_mm`、
`coated_surface`、`measure_station`，可选 `shift`、`photo_count`、`source`、`note`。

- 成品号必须已在 `print_runs` 登记且未撤回。
- 尺寸、纸面、工位等事实与当前修订**完全一致**时，只写一条 `handover_registrations`
  回执，**不新增 `print_runs_revisions` 修订**，返回 `revision`（原修订号）、
  `revised: false`、`same_facts: true`。
- 因此 64 张 `fitting_holds` 票证里的五段版本向量仍然匹配，`inspect-frame-hold`
  继续返回 `held`，连补三次结果相同。
- 若补登数据与原尺/纸面不一致，返回 409 `handover_facts_changed`，要求走带
  `expected_revision` 的正常修订，绝不静默改尺。
- `finished-print` 携带 `handover`/`reregister`/`supplement` 真值标记时也走同一补登逻辑。

## 2. 柜台一遍复核 64 张原票（250 毫秒）

`verify-frame-holds`（别名 `verify-frame-tickets`、`verify-tickets`、
`batch-inspect-frame-hold`、`inspect-frame-holds`、`check-frame-tickets`、
`verify-vouchers` 等）一次扫完整批票证：

```json
{"tickets": ["<ticket>", "...64 张"]}
```

也可用成品号选择整批：`{"ref": "print-coast"}`（同样接受 `batch`/`finished_print`），
或 `{"fitting": "fit-coast"}`，或空体复核全部未作废票。

返回 `checked`、`redeemable`、`stopped`、`needs_requote`、`unavailable`、
`all_redeemable`、`elapsed_ms`、`within_250_ms` 与每张票的 `results[]`
（`status` 为 `held`/`stopped`/`needs_requote`/`unavailable`，`redeemable` 为布尔）。
实现对每个 `fitting` 只重算一次配幅与保留库存；本机 64 票单连接复核约 1 毫秒，
经 `dispatch.invoke` 新开连接的完整一次调用约 19 毫秒，循环调用 64 次
`inspect-frame-hold` 也从约 205ms 降到约 11ms。

`inspect-frame-hold` 在收到 `tickets` 列表或批次选择器时自动转入该批量核对。

## 3. 晚到量尺差 1 毫米 → 停领

`late-measurement`（别名 `register-late-measurement`、`record-late-measurement`、
`measurement-discrepancy` 等）：

```json
{"ref": "batch-urgent", "width_mm": 201, "height_mm": 300,
 "urgent": true, "order_count": 1}
```

字段名同时接受 `actual_width_mm`/`actual_height_mm`。系统以该成品号当前原尺为基准
计算 `delta_mm`；任一轴差非零（题述为恰好 1 毫米）即：

- 写 `late_measurements`；
- `measure_batches.state` 置为 `stopped`，`frame_pickup = "stopped"`；
- 该批票证经 `inspect-frame-hold` / `verify-frame-*` 返回
  `status: "stopped", reason: "measurement_discrepancy"`；
- 为该配幅新开 `hold-frame-fit` 凭证会被拒绝（409 `batch_stopped`）。

优先级字段 `urgent`（布尔）、`priority`（整数，急单默认 1）、`order_count`、
`deadline` 一并登记，供派工排序。

## 4. 当班派定一批复量（并发只派一批）

`assign-remeasure`（别名 `dispatch-remeasure`、`claim-remeasure`、
`assign-standard-remeasure`、`remeasure-dispatch` 等）：

- 自动派工：不带 `ref` 时，在所有 `stopped`/`still_discrepant` 批次中按
  `urgent DESC, priority DESC, deadline ASC, order_count DESC, rowid/ref ASC`
  选第一批——题中 1 张赶末班车的急单批优先于 8 张普通单批。
- 指定派工：`{"ref": "batch-urgent", "shift": "current"}` 派指定成品。
- 每个 `shift` 同一时刻至多一个 `open` 派工，由事务级 `BEGIN IMMEDIATE` 与
  部分唯一索引 `one_open_remeasure_per_shift` 双重保证；两个提交并发时只有一批落成。
  同一当班重复/并发提交同一批返回既有派工（`created: false, idempotent: true`）；
  抢另一个批次返回 409 `dispatch_slot_taken`。
- 派工后批次状态 `assigned`，查询可见 `assigned: true`。

查询：

- `inspect-remeasure`（别名 `inspect-measure-control`、`query-finished-product`、
  `dispatch-status`、`remeasure-status`）按成品号返回状态、原尺/晚到读数、
  当前派工与最新差异；
- `remeasure-board`（别名 `dispatch-board`、`remeasure-queue`）返回
  `assigned`（已派）与 `waiting`（还在等）分组及计数；
- `list-remeasure` 分页列出全部批次；`history-remeasure` 汇总晚到记录、派工与补登回执。

## 5. 标准尺结果登回获派成品

`record-remeasure`（别名 `record-remeasure-result`、`submit-remeasure-result`、
`complete-remeasure`、`submit-remeasure` 等）：

```json
{"ref": "batch-urgent", "width_mm": 200, "height_mm": 300}
```

读数字段接受 `width_mm`/`result_width_mm`/`standard_width_mm`/`actual_width_mm`
等命名。仅当该成品存在 `open` 派工时可登记（否则 409 `not_assigned`）：

- 与原尺相符（两轴差均为 0）：派工 `completed/outcome=matched_original`，
  批次转 `cleared`，`frame_pickup = "open"`；原票无需重新报价，
  `inspect-frame-hold` 立即恢复 `held`，可持原票领原来的框。
- 读数仍有出入：批次转 `still_discrepant`，继续停领，原票复核仍为 `stopped`；
  该批可在后续当班再次派工复量。
- 从未获派的批次始终是 `stopped/waiting`，继续停领。

## 数据对象

迁移 `domain/migrations/060_handover.sql` 与 `070_measure_control.sql` 新增：
`handover_registrations`、`late_measurements`、`remeasure_assignments`
（含当班开放派工部分唯一索引）、`measure_batches`（每成品号一行状态机）。
状态机：`open → stopped → assigned → cleared`（相符）或
`open/stopped → stopped → assigned → still_discrepant → assigned …`（仍有出入可再派）。

## 验证

```sh
python3 -m unittest discover -s tests -v
pytest -q
python3 -m app demo
python3 -m app call handover-finished-print --role operator \
  --body '{"ref":"print-coast","order_ref":"CST-082","actual_width_mm":200,"actual_height_mm":300,"coated_surface":"lustre","measure_station":"尾台尺规"}'
```

`tests/test_scenario_0160.py` 完整回放题述场景，含 64 票 250ms 预算、三次补登、
双批 1mm 差异、双线程并发抢派与结果放行/继续停领。
