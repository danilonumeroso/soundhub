"""Explicit persistent scene definitions, separate from live engine sessions."""
from copy import deepcopy
import json
from uuid import uuid4
import sqlalchemy as sa
from .media import ASSETS, MediaError
from .playlists import PlaylistStore

metadata = sa.MetaData()
SCENES = sa.Table('scenes', metadata, sa.Column('id', sa.String, primary_key=True), sa.Column('definition', sa.Text, nullable=False))


class SceneStore:
    def __init__(self, engine, schema):
        self.engine, self.schema = engine, schema

    def list(self):
        with self.engine.connect() as connection:
            return sorted([json.loads(row.definition) for row in connection.execute(sa.select(SCENES))], key=lambda scene: (scene['title'], scene['id']))

    def get(self, identifier):
        with self.engine.connect() as connection:
            value = connection.execute(sa.select(SCENES.c.definition).where(SCENES.c.id == identifier)).scalar()
        if value is None:
            raise MediaError('scene_not_found', 404)
        return json.loads(value)

    def validate(self, body, identifier):
        from jsonschema import Draft202012Validator
        scene = deepcopy(body)
        if not isinstance(scene, dict) or 'id' in scene:
            raise MediaError('invalid_scene')
        scene['id'] = identifier
        validator = Draft202012Validator({'$ref': '#/$defs/Scene', '$defs': self.schema['$defs']})
        if not validator.is_valid(scene) or not scene['title'].strip():
            raise MediaError('invalid_scene')
        scene['title'] = scene['title'].strip()
        for key in ('layers', 'bindings'):
            if len({item['id'] for item in scene[key]}) != len(scene[key]):
                raise MediaError('duplicate_scene_item_id')
        return scene

    def references(self, scene, connection, ready=False):
        music = scene['music']
        entries = []
        if music:
            if music['source_kind'] == 'playlist':
                playlist = next((item for item in PlaylistStore(self.engine).list() if item['id'] == music['source_id']), None)
                if playlist is None:
                    raise MediaError('playlist_not_found', 404)
                entries = playlist['entries']
                if not entries:
                    raise MediaError('empty_playlist')
            else:
                entries = [dict(id=str(uuid4()), asset_id=music['source_id'])]
        asset_ids = {item['asset_id'] for item in scene['layers'] + scene['bindings'] + entries}
        rows = list(connection.execute(sa.select(ASSETS).where(ASSETS.c.id.in_(asset_ids))).mappings())
        if {row['id'] for row in rows} != asset_ids:
            raise MediaError('asset_not_found', 404)
        if ready and any(row['availability'] != 'available' for row in rows):
            raise MediaError('asset_unavailable', 409)
        return entries

    def save(self, body, identifier=None):
        updating = identifier is not None
        identifier = identifier or str(uuid4())
        scene = self.validate(body, identifier)
        with self.engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE')
            if updating and connection.execute(sa.select(SCENES.c.id).where(SCENES.c.id == identifier)).first() is None:
                raise MediaError('scene_not_found', 404)
            self.references(scene, connection)
            connection.execute(sa.delete(SCENES).where(SCENES.c.id == identifier))
            connection.execute(SCENES.insert().values(id=identifier, definition=json.dumps(scene, allow_nan=False)))
        return scene

    def resolve(self, identifier):
        scene = self.get(identifier)
        with self.engine.connect() as connection:
            entries = self.references(scene, connection, ready=True)
        return dict(scene=scene, entries=entries)

    def delete(self, identifier):
        with self.engine.begin() as connection:
            if connection.execute(sa.delete(SCENES).where(SCENES.c.id == identifier)).rowcount == 0:
                raise MediaError('scene_not_found', 404)
