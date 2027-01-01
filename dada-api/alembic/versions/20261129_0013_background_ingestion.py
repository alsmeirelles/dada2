"""Persist queued image verification and its checkpoints."""

import sqlalchemy as sa

from alembic import op

revision = "20261129_0013"
down_revision = "20261124_0012"


def upgrade() -> None:
    op.add_column("upload_sessions", sa.Column("processing_actor_id", sa.String(36)))
    op.create_foreign_key(
        "fk_upload_processing_actor",
        "upload_sessions",
        "users",
        ["processing_actor_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("upload_sessions", sa.Column("total_files", sa.Integer()))
    op.add_column("upload_sessions", sa.Column("verified_files", sa.Integer()))
    op.add_column("upload_items", sa.Column("verified_width", sa.Integer()))
    op.add_column("upload_items", sa.Column("verified_height", sa.Integer()))
    op.create_index("ix_upload_sessions_status", "upload_sessions", ["status"])


def downgrade() -> None:
    op.drop_index("ix_upload_sessions_status", table_name="upload_sessions")
    op.drop_column("upload_items", "verified_height")
    op.drop_column("upload_items", "verified_width")
    op.drop_column("upload_sessions", "verified_files")
    op.drop_column("upload_sessions", "total_files")
    op.drop_constraint(
        "fk_upload_processing_actor", "upload_sessions", type_="foreignkey"
    )
    op.drop_column("upload_sessions", "processing_actor_id")
