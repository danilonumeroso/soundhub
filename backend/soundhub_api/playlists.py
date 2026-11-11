"""Persistent playlist definitions; ordering and repeated assets are explicit."""
from uuid import uuid4
import sqlalchemy as sa
from .media import ASSETS, MediaError

metadata = sa.MetaData()
PLAYLISTS = sa.Table('playlists', metadata, sa.Column('id', sa.String, primary_key=True), sa.Column('name', sa.String, nullable=False))
ENTRIES = sa.Table('playlist_entries', metadata, sa.Column('id', sa.String, primary_key=True), sa.Column('playlist_id', sa.String, nullable=False), sa.Column('asset_id', sa.String, nullable=False), sa.Column('position', sa.Integer, nullable=False))


class PlaylistStore:
    def __init__(self, engine):
        self.engine = engine

    def list(self):
        with self.engine.connect() as connection:
            return [self._read(connection, row.id, row.name) for row in connection.execute(sa.select(PLAYLISTS).order_by(PLAYLISTS.c.name, PLAYLISTS.c.id))]

    def _read(self, connection, identifier, name):
        rows = connection.execute(sa.select(ENTRIES).where(ENTRIES.c.playlist_id == identifier).order_by(ENTRIES.c.position))
        return dict(id=identifier, name=name, entries=[dict(id=row.id, asset_id=row.asset_id) for row in rows])

    def save(self, body, identifier=None):
        if not isinstance(body, dict) or set(body) != {'name', 'entries'} or not isinstance(body['name'], str) or not body['name'].strip() or len(body['name']) > 200 or not isinstance(body['entries'], list) or len(body['entries']) > 256:
            raise MediaError('invalid_playlist')
        entries = []
        for entry in body['entries']:
            if not isinstance(entry, dict) or not {'asset_id'} <= set(entry) <= {'id', 'asset_id'} or not isinstance(entry['asset_id'], str) or not entry['asset_id'] or ('id' in entry and (not isinstance(entry['id'], str) or not entry['id'] or len(entry['id']) > 128)):
                raise MediaError('invalid_playlist')
            entries.append(dict(id=entry.get('id', str(uuid4())), asset_id=entry['asset_id']))
        if len({entry['id'] for entry in entries}) != len(entries):
            raise MediaError('duplicate_entry_id')
        with self.engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE')
            if identifier is not None and not connection.execute(sa.select(PLAYLISTS.c.id).where(PLAYLISTS.c.id == identifier)).first():
                raise MediaError('playlist_not_found', 404)
            identifier = identifier or str(uuid4())
            asset_ids = {entry['asset_id'] for entry in entries}
            existing = set(connection.execute(sa.select(ASSETS.c.id).where(ASSETS.c.id.in_(asset_ids))).scalars())
            if existing != asset_ids:
                raise MediaError('asset_not_found', 404)
            conflict = connection.execute(sa.select(ENTRIES.c.id).where(ENTRIES.c.id.in_([e['id'] for e in entries]), ENTRIES.c.playlist_id != identifier)).first()
            if conflict:
                raise MediaError('entry_id_conflict', 409)
            connection.execute(sa.delete(ENTRIES).where(ENTRIES.c.playlist_id == identifier))
            connection.execute(sa.delete(PLAYLISTS).where(PLAYLISTS.c.id == identifier))
            connection.execute(PLAYLISTS.insert().values(id=identifier, name=body['name'].strip()))
            if entries:
                connection.execute(ENTRIES.insert(), [entry | dict(playlist_id=identifier, position=index) for index, entry in enumerate(entries)])
            return dict(id=identifier, name=body['name'].strip(), entries=entries)

    def delete(self, identifier):
        with self.engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE')
            if not connection.execute(sa.select(PLAYLISTS.c.id).where(PLAYLISTS.c.id == identifier)).first():
                raise MediaError('playlist_not_found', 404)
            from .scenes import SCENES
            import json
            for value in connection.execute(sa.select(SCENES.c.definition)).scalars():
                scene = json.loads(value)
                if scene['music'] and scene['music']['source_kind'] == 'playlist' and scene['music']['source_id'] == identifier:
                    raise MediaError('playlist_referenced_by_scene', 409)
            connection.execute(sa.delete(ENTRIES).where(ENTRIES.c.playlist_id == identifier))
            connection.execute(sa.delete(PLAYLISTS).where(PLAYLISTS.c.id == identifier))
