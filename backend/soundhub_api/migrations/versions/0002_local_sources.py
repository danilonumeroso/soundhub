"""Retain imported assets and add references to external library sources."""
from alembic import op
import sqlalchemy as sa

revision = '0002_local_sources'
down_revision = '0001_assets'
branch_labels = depends_on = None


def upgrade():
    for column in [sa.Column('source_type', sa.String, nullable=False, server_default='imported'),
                   sa.Column('source_root', sa.String), sa.Column('relative_path', sa.String),
                   sa.Column('source_size', sa.Integer), sa.Column('source_mtime_ns', sa.Integer),
                   sa.Column('availability', sa.String, nullable=False, server_default='available')]:
        op.add_column('assets', column)
    op.create_index('assets_local_path', 'assets', ['source_root', 'relative_path'], unique=True)


def downgrade():
    raise RuntimeError('Local source metadata must not be discarded automatically')
