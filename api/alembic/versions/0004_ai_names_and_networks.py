"""The name of a connected app with where it is, and which network registered it."""
import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_clients", sa.Column("network", sa.String(64), nullable=False, server_default=""))
    op.create_index("ix_ai_clients_network", "ai_clients", ["network"])
    with op.batch_alter_table("ai_connections") as table:
        table.alter_column("app_name", existing_type=sa.String(80), type_=sa.String(200), existing_nullable=False)
    # The pages take a bare "Claude" for the real one, so an app that gave itself that name must not keep it bare.
    op.execute("UPDATE ai_connections SET app_name = substr(app_name || ' (' || returns_to || ')', 1, 200) "
               "WHERE kind = 'other'")


def downgrade() -> None:
    op.execute("UPDATE ai_connections SET app_name = substr(app_name, 1, 80)")
    with op.batch_alter_table("ai_connections") as table:
        table.alter_column("app_name", existing_type=sa.String(200), type_=sa.String(80), existing_nullable=False)
    op.drop_index("ix_ai_clients_network", "ai_clients")
    op.drop_column("ai_clients", "network")
