"""Initial first-play asset metadata."""
from alembic import op
import sqlalchemy as sa

revision = '0001_assets'
down_revision = None
branch_labels = depends_on = None


def upgrade():
    op.create_table('assets', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('duration_seconds', sa.Float, nullable=False),
        sa.Column('frames', sa.Integer, nullable=False))


def downgrade():
    op.drop_table('assets')
