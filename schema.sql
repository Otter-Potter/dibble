PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS projects (
    slug TEXT PRIMARY KEY, name TEXT NOT NULL, repo TEXT NOT NULL, target TEXT NOT NULL,
    keyhash TEXT UNIQUE, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS builds (
    id INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(slug), version TEXT NOT NULL,
    title TEXT NOT NULL, revision TEXT NOT NULL, notes TEXT NOT NULL, created INTEGER NOT NULL,
    released INTEGER, archived INTEGER DEFAULT 0, github TEXT, UNIQUE(project, revision)
);
CREATE TABLE IF NOT EXISTS features (
    id INTEGER PRIMARY KEY, build INTEGER NOT NULL REFERENCES builds(id),
    title TEXT NOT NULL, summary TEXT NOT NULL, target TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS images (
    id INTEGER PRIMARY KEY, feature INTEGER NOT NULL REFERENCES features(id),
    label TEXT NOT NULL, prior INTEGER NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
    content BLOB NOT NULL, UNIQUE(feature,label,prior)
);
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY, feature INTEGER NOT NULL REFERENCES features(id), image INTEGER REFERENCES images(id),
    mark TEXT, message TEXT NOT NULL, created INTEGER NOT NULL, resolved INTEGER
);
CREATE TABLE IF NOT EXISTS comment_edits (
    comment INTEGER NOT NULL REFERENCES comments(id) ON DELETE CASCADE,
    version INTEGER NOT NULL, message TEXT NOT NULL, edited INTEGER NOT NULL,
    PRIMARY KEY(comment,version)
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY, feature INTEGER NOT NULL REFERENCES features(id), status TEXT NOT NULL,
    message TEXT NOT NULL, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (digest TEXT PRIMARY KEY, expiry INTEGER NOT NULL, kind TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS builds_by_project ON builds(project,id);
CREATE INDEX IF NOT EXISTS feature_build ON features(build);
CREATE INDEX IF NOT EXISTS comment_feature ON comments(feature);
CREATE INDEX IF NOT EXISTS decision_feature ON decisions(feature);

-- Registrations do not grant access. Every connection requires reviewer consent.
CREATE TABLE IF NOT EXISTS agent_clients (
    id TEXT PRIMARY KEY, metadata TEXT NOT NULL, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_pending (
    ticket TEXT PRIMARY KEY, client TEXT NOT NULL REFERENCES agent_clients(id),
    params TEXT NOT NULL, expiry INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL REFERENCES projects(slug),
    client TEXT NOT NULL REFERENCES agent_clients(id), label TEXT NOT NULL,
    callback TEXT NOT NULL, publish INTEGER NOT NULL, created INTEGER NOT NULL,
    request TEXT, code TEXT UNIQUE, access TEXT UNIQUE, refresh TEXT UNIQUE,
    expiry INTEGER NOT NULL, refresh_expiry INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS connections_by_project ON agent_connections(project);

CREATE TABLE IF NOT EXISTS pr_exports (
    build INTEGER NOT NULL REFERENCES builds(id), repo TEXT NOT NULL, number INTEGER NOT NULL,
    snapshot TEXT NOT NULL, comment INTEGER NOT NULL, PRIMARY KEY(build, repo, number)
);

-- Existing connections retain their primary project. Extra grants are opt-in.
CREATE TABLE IF NOT EXISTS agent_extra_projects (
    connection INTEGER NOT NULL REFERENCES agent_connections(id) ON DELETE CASCADE,
    project TEXT NOT NULL REFERENCES projects(slug),
    PRIMARY KEY(connection, project)
);
CREATE TABLE IF NOT EXISTS agent_all_projects (
    connection INTEGER PRIMARY KEY REFERENCES agent_connections(id) ON DELETE CASCADE
);

-- Delivery state only. Review content stays in the project and is read under its current grant.
CREATE TABLE IF NOT EXISTS agent_shares (
    connection INTEGER NOT NULL REFERENCES agent_connections(id) ON DELETE CASCADE,
    build INTEGER NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
    shared_at INTEGER NOT NULL, fetched_at INTEGER,
    PRIMARY KEY (connection, build)
);
CREATE INDEX IF NOT EXISTS shares_by_build ON agent_shares(build);
CREATE TRIGGER IF NOT EXISTS invalidate_decision_share AFTER INSERT ON decisions BEGIN
    DELETE FROM agent_shares WHERE build=(SELECT build FROM features WHERE id=NEW.feature);
END;
CREATE TRIGGER IF NOT EXISTS invalidate_new_note_share AFTER INSERT ON comments BEGIN
    DELETE FROM agent_shares WHERE build=(SELECT build FROM features WHERE id=NEW.feature);
END;
CREATE TRIGGER IF NOT EXISTS invalidate_note_share AFTER UPDATE ON comments BEGIN
    DELETE FROM agent_shares WHERE build=(SELECT build FROM features WHERE id=NEW.feature);
END;

-- Opt-in belongs to the reviewer, never to a submitted build or project key.
CREATE TABLE IF NOT EXISTS deployment_settings (
    project TEXT PRIMARY KEY REFERENCES projects(slug) ON DELETE CASCADE,
    repo TEXT NOT NULL, workflow TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deployment_merges (
    build INTEGER PRIMARY KEY REFERENCES builds(id) ON DELETE CASCADE,
    repo TEXT NOT NULL, workflow TEXT NOT NULL, number INTEGER NOT NULL,
    sha TEXT NOT NULL, created INTEGER NOT NULL
);

-- A receipt can disappear when an agent disconnects. Keep the review state
-- separately, including a NULL for a deliberate reopen after a PR export.
CREATE TABLE IF NOT EXISTS review_submissions (
    build INTEGER PRIMARY KEY REFERENCES builds(id) ON DELETE CASCADE,
    via TEXT CHECK (via IN ('agent', 'pull'))
);
INSERT OR IGNORE INTO review_submissions SELECT build, 'agent' FROM agent_shares;

CREATE VIEW IF NOT EXISTS reviewer_builds AS
    SELECT b.*, s.via AS submitted, m.build IS NOT NULL AS merged
    FROM builds b LEFT JOIN review_submissions s ON s.build=b.id
    LEFT JOIN deployment_merges m ON m.build=b.id;
