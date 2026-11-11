"""Persistent scene definitions independent of runtime overrides."""
from alembic import op
import sqlalchemy as sa

revision = '0005_scenes'
down_revision = '0004_playlists'


def upgrade():
    op.create_table('scenes', sa.Column('id', sa.String, primary_key=True), sa.Column('definition', sa.Text, nullable=False))


def downgrade():
    op.drop_table('scenes')
