"""Initial schema."""
import sqlalchemy as sa

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

MOMENT = sa.DateTime(timezone=True)


def _owned(name: str, *columns: sa.Column, key: str = "id") -> None:
    """A table whose rows belong to one user and disappear with them."""
    op.create_table(
        name, sa.Column("user_id", sa.String(36), nullable=False), *columns, sa.PrimaryKeyConstraint("user_id", key),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"))


def _id() -> sa.Column:
    return sa.Column("id", sa.String(64), nullable=False)


def _doc() -> sa.Column:
    return sa.Column("doc", sa.JSON(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("hevy_user_id", sa.String(128), unique=True),
        sa.Column("username", sa.String(255)),
        sa.Column("profile_pic", sa.Text()),
        sa.Column("units", sa.String(16), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("body_measurements_consent", sa.Boolean(), nullable=False),
        sa.Column("last_sync_at", MOMENT),
        sa.Column("events_since", MOMENT),
        sa.Column("templates_synced_at", MOMENT),
        sa.Column("history_partial", sa.Boolean(), nullable=False),
        sa.Column("created_at", MOMENT, nullable=False),
        sa.Column("expires_at", MOMENT),
    )
    op.create_index("ix_users_expires_at", "users", ["expires_at"])
    op.create_table(
        "oauth_tokens",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("access_token", sa.Text(), nullable=False),
        sa.Column("refresh_token", sa.Text(), nullable=False),
        sa.Column("expires_at", MOMENT, nullable=False),
    )
    op.create_table(
        "browser_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", MOMENT, nullable=False),
        sa.Column("expires_at", MOMENT, nullable=False),
    )
    op.create_index("ix_browser_sessions_user_id", "browser_sessions", ["user_id"])
    op.create_index("ix_browser_sessions_expires_at", "browser_sessions", ["expires_at"])
    _owned("workouts", _id(), sa.Column("start_time", MOMENT, nullable=False), _doc())
    op.create_index("ix_workouts_user_start", "workouts", ["user_id", "start_time"])
    _owned("exercise_templates", _id(), _doc())
    _owned("routines", _id(), sa.Column("position", sa.Integer(), nullable=False), _doc())
    _owned("body_weights", sa.Column("day", sa.Date(), nullable=False),
           sa.Column("weight_kg", sa.Float(), nullable=False), key="day")
    _owned("analyses", _id(), sa.Column("created_at", MOMENT, nullable=False),
           sa.Column("lift", sa.String(16), nullable=False), _doc())
    op.create_index("ix_analyses_user_created", "analyses", ["user_id", "created_at"])
    _owned("experiments", _id(), sa.Column("created_at", MOMENT, nullable=False), _doc())
    _owned("proposals", _id(), sa.Column("created_at", MOMENT, nullable=False), _doc())


def downgrade() -> None:
    for table in ("proposals", "experiments", "analyses", "body_weights", "routines", "exercise_templates", "workouts",
                  "browser_sessions", "oauth_tokens", "users"):
        op.drop_table(table)
