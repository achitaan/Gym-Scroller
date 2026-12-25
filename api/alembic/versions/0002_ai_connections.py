"""The user's own AI apps: registrations, connections, tokens, and the notes they leave."""
import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

MOMENT = sa.DateTime(timezone=True)


def _ref(name: str, target: str, length: int) -> sa.Column:
    return sa.Column(name, sa.String(length), sa.ForeignKey(target, ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "coach_notes",
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("created_at", MOMENT, nullable=False),
        sa.Column("doc", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_table(
        "ai_clients",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("doc", sa.Text(), nullable=False),
        sa.Column("created_at", MOMENT, nullable=False),
    )
    op.create_index("ix_ai_clients_created_at", "ai_clients", ["created_at"])
    op.create_table(
        "ai_requests",
        sa.Column("id_hash", sa.String(64), primary_key=True),
        _ref("client_id", "ai_clients.id", 64),
        sa.Column("doc", sa.JSON(), nullable=False),
        sa.Column("expires_at", MOMENT, nullable=False),
    )
    op.create_index("ix_ai_requests_client_id", "ai_requests", ["client_id"])
    op.create_index("ix_ai_requests_expires_at", "ai_requests", ["expires_at"])
    op.create_table(
        "ai_connections",
        sa.Column("id", sa.String(36), primary_key=True),
        _ref("user_id", "users.id", 36),
        _ref("client_id", "ai_clients.id", 64),
        sa.Column("app_name", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("returns_to", sa.String(255), nullable=False),
        sa.Column("shares_training", sa.Boolean(), nullable=False),
        sa.Column("created_at", MOMENT, nullable=False),
        sa.Column("last_used_at", MOMENT),
    )
    op.create_index("ix_ai_connections_user_id_client_id", "ai_connections", ["user_id", "client_id"], unique=True)
    op.create_index("ix_ai_connections_client_id", "ai_connections", ["client_id"])
    op.create_table(
        "ai_tokens",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        _ref("user_id", "users.id", 36),
        _ref("connection_id", "ai_connections.id", 36),
        sa.Column("purpose", sa.String(8), nullable=False),
        sa.Column("doc", sa.JSON(), nullable=False),
        sa.Column("expires_at", MOMENT, nullable=False),
        sa.Column("used_at", MOMENT),
    )
    op.create_index("ix_ai_tokens_user_id", "ai_tokens", ["user_id"])
    op.create_index("ix_ai_tokens_connection_id", "ai_tokens", ["connection_id"])
    op.create_index("ix_ai_tokens_expires_at", "ai_tokens", ["expires_at"])


def downgrade() -> None:
    for table in ("ai_tokens", "ai_connections", "ai_requests", "ai_clients", "coach_notes"):
        op.drop_table(table)
