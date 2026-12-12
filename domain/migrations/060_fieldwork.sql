CREATE TABLE inspections_revisions (
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    revision INTEGER NOT NULL CHECK(revision > 0),
    withdrawn INTEGER NOT NULL DEFAULT 0 CHECK(withdrawn IN (0,1)),
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 80),
    prior INTEGER,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    task TEXT NOT NULL CHECK(length(task) BETWEEN 1 AND 80),
    task_revision INTEGER NOT NULL,
    change_ref TEXT NOT NULL CHECK(length(change_ref) BETWEEN 1 AND 80),
    change_revision INTEGER NOT NULL,
    region TEXT NOT NULL CHECK(length(region) BETWEEN 1 AND 400),
    scale INTEGER NOT NULL CHECK(scale BETWEEN 100 AND 100000),
    vertices INTEGER NOT NULL CHECK(vertices BETWEEN 3 AND 10000),
    outcome TEXT NOT NULL CHECK(outcome IN ('verified','rework')),
    PRIMARY KEY (ref, revision),
    CHECK (prior IS NULL OR prior = revision - 1),
    FOREIGN KEY (ref, prior) REFERENCES inspections_revisions (ref, revision),
    FOREIGN KEY (task, task_revision) REFERENCES surveys_revisions (ref, revision),
    FOREIGN KEY (change_ref, change_revision) REFERENCES changes_revisions (ref, revision)
);
CREATE INDEX inspections_unwithdrawn_reference ON inspections_revisions (ref, revision DESC)
    WHERE withdrawn=0;
CREATE INDEX inspections_by_scope ON inspections_revisions (scale, region, vertices, outcome);
CREATE VIEW inspections_current AS
    SELECT r.* FROM inspections_revisions AS r
    WHERE r.revision = (
        SELECT MAX(v.revision) FROM inspections_revisions AS v WHERE v.ref=r.ref
    );

CREATE TABLE signoffs_revisions (
    ref TEXT NOT NULL CHECK(length(ref) BETWEEN 1 AND 80),
    revision INTEGER NOT NULL CHECK(revision > 0),
    withdrawn INTEGER NOT NULL DEFAULT 0 CHECK(withdrawn IN (0,1)),
    source TEXT NOT NULL CHECK(length(source) BETWEEN 1 AND 80),
    prior INTEGER,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    task TEXT NOT NULL CHECK(length(task) BETWEEN 1 AND 80),
    task_revision INTEGER NOT NULL,
    region TEXT NOT NULL CHECK(length(region) BETWEEN 1 AND 400),
    scale INTEGER NOT NULL CHECK(scale BETWEEN 100 AND 100000),
    vertices INTEGER NOT NULL CHECK(vertices BETWEEN 3 AND 10000),
    opinion TEXT NOT NULL CHECK(opinion IN ('免测','复测')),
    verified INTEGER NOT NULL CHECK(verified >= 0),
    rework INTEGER NOT NULL CHECK(rework >= 0),
    missed_rework INTEGER NOT NULL CHECK(missed_rework BETWEEN 0 AND 2),
    wasted_trips INTEGER NOT NULL CHECK(wasted_trips BETWEEN 0 AND 3),
    evidence_count INTEGER NOT NULL CHECK(evidence_count >= 0),
    evidence_digest TEXT NOT NULL CHECK(length(evidence_digest)=64),
    PRIMARY KEY (ref, revision),
    CHECK (prior IS NULL OR prior = revision - 1),
    FOREIGN KEY (ref, prior) REFERENCES signoffs_revisions (ref, revision),
    FOREIGN KEY (task, task_revision) REFERENCES surveys_revisions (ref, revision)
);
CREATE INDEX signoffs_unwithdrawn_reference ON signoffs_revisions (ref, revision DESC)
    WHERE withdrawn=0;
CREATE INDEX signoffs_by_task ON signoffs_revisions (task, revision DESC);
CREATE VIEW signoffs_current AS
    SELECT r.* FROM signoffs_revisions AS r
    WHERE r.revision = (
        SELECT MAX(v.revision) FROM signoffs_revisions AS v WHERE v.ref=r.ref
    );
