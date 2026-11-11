"""Ordered playlist definitions independent of the live session."""
from alembic import op
import sqlalchemy as sa

revision = '0004_playlists'
down_revision = '0003_scan_generation'

def upgrade():
    op.create_table('playlists', sa.Column('id', sa.String, primary_key=True), sa.Column('name', sa.String, nullable=False))
    op.create_table('playlist_entries', sa.Column('id', sa.String, primary_key=True), sa.Column('playlist_id', sa.String, nullable=False), sa.Column('asset_id', sa.String, nullable=False), sa.Column('position', sa.Integer, nullable=False))
    op.create_index('playlist_entry_order', 'playlist_entries', ['playlist_id', 'position'], unique=True)

def downgrade():
    op.drop_table('playlist_entries')
    op.drop_table('playlists')
