-- 晚到的量尺记录：与原尺相差整数毫米（题述为 1 毫米）即登记差异并停领该批框。
CREATE TABLE late_measurements (
    id INTEGER PRIMARY KEY,
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    width_mm INTEGER NOT NULL CHECK(width_mm BETWEEN 10 AND 2000),
    height_mm INTEGER NOT NULL CHECK(height_mm BETWEEN 10 AND 2000),
    delta_width_mm INTEGER NOT NULL CHECK(delta_width_mm BETWEEN -1990 AND 1990),
    delta_height_mm INTEGER NOT NULL CHECK(delta_height_mm BETWEEN -1990 AND 1990),
    differs INTEGER NOT NULL CHECK(differs IN (0,1)),
    ruler TEXT NOT NULL CHECK(length(ruler) BETWEEN 1 AND 80),
    order_count INTEGER NOT NULL DEFAULT 0 CHECK(order_count BETWEEN 0 AND 100000),
    urgent INTEGER NOT NULL DEFAULT 0 CHECK(urgent IN (0,1)),
    priority INTEGER NOT NULL DEFAULT 0 CHECK(priority BETWEEN -100000 AND 100000),
    deadline TEXT,
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 80),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX late_measurements_by_ref ON late_measurements(ref, id);

-- 标准尺复量派工：每个当班（shift）同一时刻至多有一个未完成派工，并发提交也只派一批。
CREATE TABLE remeasure_assignments (
    id INTEGER PRIMARY KEY,
    shift TEXT NOT NULL DEFAULT 'current' CHECK(length(shift) BETWEEN 1 AND 80),
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    mode TEXT NOT NULL CHECK(mode IN ('auto','explicit')),
    urgent INTEGER NOT NULL DEFAULT 0 CHECK(urgent IN (0,1)),
    order_count INTEGER NOT NULL DEFAULT 0 CHECK(order_count BETWEEN 0 AND 100000),
    priority INTEGER NOT NULL DEFAULT 0 CHECK(priority BETWEEN -100000 AND 100000),
    claimed_by TEXT NOT NULL CHECK(length(claimed_by) BETWEEN 1 AND 80),
    status TEXT NOT NULL CHECK(status IN ('open','completed')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT,
    result_width_mm INTEGER CHECK(result_width_mm IS NULL OR result_width_mm BETWEEN 10 AND 2000),
    result_height_mm INTEGER CHECK(result_height_mm IS NULL OR result_height_mm BETWEEN 10 AND 2000),
    matches_original INTEGER CHECK(matches_original IS NULL OR matches_original IN (0,1)),
    outcome TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX one_open_remeasure_per_shift
    ON remeasure_assignments(shift) WHERE status = 'open';
CREATE INDEX remeasure_assignments_by_ref ON remeasure_assignments(ref, id);

-- 按成品号维护的批次量测管控状态：open 可领框；stopped 等待复量；assigned 已派复量；
-- cleared 标准尺与原尺相符、恢复领框；still_discrepant 复量读数仍有出入、继续停领。
CREATE TABLE measure_batches (
    ref TEXT PRIMARY KEY CHECK(length(ref) BETWEEN 1 AND 80),
    state TEXT NOT NULL CHECK(state IN ('open','stopped','assigned','cleared','still_discrepant')),
    original_width_mm INTEGER NOT NULL CHECK(original_width_mm BETWEEN 10 AND 2000),
    original_height_mm INTEGER NOT NULL CHECK(original_height_mm BETWEEN 10 AND 2000),
    original_revision INTEGER NOT NULL CHECK(original_revision > 0),
    order_count INTEGER NOT NULL DEFAULT 0 CHECK(order_count BETWEEN 0 AND 100000),
    urgent INTEGER NOT NULL DEFAULT 0 CHECK(urgent IN (0,1)),
    priority INTEGER NOT NULL DEFAULT 0 CHECK(priority BETWEEN -100000 AND 100000),
    deadline TEXT,
    latest_late_id INTEGER REFERENCES late_measurements(id),
    assignment_id INTEGER REFERENCES remeasure_assignments(id),
    stop_reason TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX measure_batches_state ON measure_batches(state, urgent DESC, priority DESC, ref);
