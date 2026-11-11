"""Scene preparation owns staged resources until the audio boundary commits."""
import asyncio
from copy import deepcopy


class PreparedScene:
    def __init__(self, payload):
        self.scene = deepcopy(payload['scene'])
        self.entries = deepcopy(payload['entries'])
        self.music = None
        self.layers = []
        self.effects = {}
        self.duration = None

    def close(self):
        if self.music is not None:
            self.music.close()
            self.music = None
        for _, stream, _ in self.layers:
            stream.close()
        self.layers.clear()
        self.effects.clear()


async def prepare_scene(library, payload):
    prepared = PreparedScene(payload)
    music = prepared.scene['music']
    if (len({entry['id'] for entry in prepared.entries}) != len(prepared.entries)
            or (music is None and prepared.entries)
            or (music is not None and not prepared.entries)
            or (music and music['source_kind'] == 'asset' and (len(prepared.entries) != 1 or prepared.entries[0]['asset_id'] != music['source_id']))
            or any(len({item['id'] for item in prepared.scene[key]}) != len(prepared.scene[key]) for key in ('layers', 'bindings'))):
        raise RuntimeError('invalid_payload')

    async def worker(function, *args, **kwargs):
        task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                result = await task
                if hasattr(result, 'close'):
                    result.close()
            except Exception:
                pass
            raise

    async def open_stream(identifier, **kwargs):
        deadline = asyncio.get_running_loop().time() + 3
        while True:
            try:
                return await worker(library.open_music, identifier, **kwargs)
            except Exception as error:
                if getattr(error, 'code', str(error)) != 'decoder_capacity' or asyncio.get_running_loop().time() >= deadline:
                    raise
                await asyncio.sleep(.01)

    try:
        # Validate every reference, including future playlist entries, first.
        for asset_id in {item['asset_id'] for item in prepared.entries + prepared.scene['layers'] + prepared.scene['bindings']}:
            asset = await worker(library.get_asset, asset_id)
            if asset.get('status') != 'ready' or asset.get('availability', 'available') != 'available':
                raise RuntimeError('asset_not_ready')
        for binding in prepared.scene['bindings']:
            signature = await worker(library.validate_effect_source, binding['asset_id'])
            prepared.effects[binding['asset_id']] = (signature, await worker(library.load_samples, binding['asset_id'], 10))
        if prepared.entries:
            if prepared.scene['music']['shuffle']:
                import random
                random.shuffle(prepared.entries)
            identifier = prepared.entries[0]['asset_id']
            prepared.duration = (await worker(library.get_asset, identifier))['duration_seconds']
            prepared.music = await open_stream(identifier)
        for layer in prepared.scene['layers']:
            stream = await open_stream(layer['asset_id'], loop=True)
            prepared.layers.append((layer['id'], stream, layer['gain']))
        return prepared
    except BaseException:
        prepared.close()
        raise
