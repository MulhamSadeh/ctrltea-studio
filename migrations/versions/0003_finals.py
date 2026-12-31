"""Manually uploaded final revisions, isolated like the owning lecture."""
from alembic import op

revision = "0003_finals"
down_revision = "0002_accounts"


def upgrade():
    op.execute("""
CREATE TABLE IF NOT EXISTS final_lectures(
 workspace_id TEXT NOT NULL DEFAULT current_setting('ctrltea.workspace_id',true),
 course_id TEXT NOT NULL, lecture_id TEXT NOT NULL,
 FOREIGN KEY(workspace_id, lecture_id) REFERENCES lectures(workspace_id,id) ON DELETE CASCADE,
 revision INTEGER NOT NULL, position INTEGER NOT NULL, title TEXT NOT NULL,
 filename TEXT NOT NULL, digest TEXT NOT NULL, original BYTEA NOT NULL,
 approved_by TEXT NOT NULL, approved_at TEXT NOT NULL, active INTEGER NOT NULL,
 extraction TEXT NOT NULL, warning TEXT NOT NULL, passages TEXT NOT NULL,
 index_state TEXT NOT NULL DEFAULT 'pending', ideas TEXT NOT NULL DEFAULT '[]',
 PRIMARY KEY(workspace_id,lecture_id,revision));
CREATE UNIQUE INDEX IF NOT EXISTS single_final ON final_lectures(workspace_id,lecture_id) WHERE active=1;
CREATE UNIQUE INDEX IF NOT EXISTS single_position ON final_lectures(workspace_id,course_id,position) WHERE active=1;

ALTER TABLE final_lectures ENABLE ROW LEVEL SECURITY;
ALTER TABLE final_lectures FORCE ROW LEVEL SECURITY;
CREATE POLICY private_workspace ON final_lectures USING (workspace_id=current_setting('ctrltea.workspace_id',true));
""")


def downgrade():
    raise RuntimeError("Restore a verified backup to preserve final uploads")
