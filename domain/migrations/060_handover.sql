-- 交班照原数补登：事实不变时只留补登回执，不新增成品修订，原领框凭证继续有效。
CREATE TABLE handover_registrations (
    id INTEGER PRIMARY KEY,
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    shift TEXT NOT NULL DEFAULT 'current' CHECK(length(shift) BETWEEN 1 AND 80),
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 80),
    revision INTEGER NOT NULL CHECK(revision > 0),
    photo_count INTEGER NOT NULL DEFAULT 0 CHECK(photo_count BETWEEN 0 AND 1000000),
    content_digest TEXT NOT NULL CHECK(length(content_digest) = 64),
    outcome TEXT NOT NULL CHECK(outcome IN ('unchanged')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX handover_registrations_by_ref ON handover_registrations(ref, id);
