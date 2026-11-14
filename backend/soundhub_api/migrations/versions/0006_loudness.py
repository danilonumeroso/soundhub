"""Measured loudness per asset, used to level music volume during playback."""
from alembic import op
import sqlalchemy as sa

revision = '0006_loudness'
down_revision = '0005_scenes'
branch_labels = depends_on = None


def upgrade():
    op.add_column('assets', sa.Column('loudness_lufs', sa.Float))
    op.add_column('assets', sa.Column('true_peak_db', sa.Float))
    op.add_column('assets', sa.Column('loudness_status', sa.String, server_default='pending'))


def downgrade():
    raise RuntimeError('Loudness measurements are regenerable but must not be dropped automatically')
