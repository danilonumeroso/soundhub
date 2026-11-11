"""Track complete scan generations without an in-memory path set."""
from alembic import op
import sqlalchemy as sa

revision = '0003_scan_generation'
down_revision = '0002_local_sources'
branch_labels = depends_on = None


def upgrade():
    op.add_column('assets', sa.Column('scan_token', sa.String))


def downgrade():
    raise RuntimeError('Scan generation metadata must not be discarded automatically')
