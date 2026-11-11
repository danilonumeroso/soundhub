"""Queue semantics and progressive transitions without physical output hardware."""
import asyncio
from array import array
import random
import sqlalchemy as sa
import pytest

from soundhub_api.engine.audio import AudioPipeline
from soundhub_api.engine.core import Engine
from soundhub_api.engine.player import Player
from soundhub_api.media import ASSETS, MediaError, MediaLibrary
from soundhub_api.playlists import PlaylistStore


class Sink:
    status = 'ready'
    def start(self, *args): pass
    def discard(self): pass
    def service(self): pass
    def submit(self, *args): pass
    def close(self): pass


class Stream:
    def __init__(self, value=.5, frames=1920):
        self.samples = array('f', [value]) * (frames * 2)
        self.closed = False
        self.error = None
    def read(self, count):
        result = self.samples[:count]
        del self.samples[:count]
        return result
    @property
    def exhausted(self): return not self.samples
    def close(self): self.closed = True


class Library:
    def __init__(self):
        self.opened = []
        self.missing = set()
    def get_asset(self, identifier):
        if identifier in self.missing:
            raise MediaError('asset_unavailable')
        return dict(duration_seconds=.04)
    def open_music(self, identifier, position=0):
        stream = Stream(frames=max(1, 1920 - int(position * 48000)))
        self.opened.append((identifier, position, stream))
        return stream


async def until(predicate):
    for _ in range(200):
        if predicate(): return
        await asyncio.sleep(.005)
    raise AssertionError('player did not reach expected state')


def setup_player():
    pipeline = AudioPipeline(Sink())
    engine = Engine(pipeline=pipeline)
    library = Library()
    engine.player = player = Player(engine, library, random.Random(42))
    return engine, player, library, pipeline


def test_playlist_atomic_order_duplicates_references_and_restart(tmp_path):
    library = MediaLibrary(tmp_path)
    library.initialize()
    with library.engine.begin() as connection:
        connection.execute(ASSETS.insert().values(id='asset', name='Track', availability='available', duration_seconds=1, frames=48000))
    store = PlaylistStore(library.engine)
    first = store.save(dict(name='Set', entries=[dict(asset_id='asset'), dict(asset_id='asset')]))
    assert len({e['id'] for e in first['entries']}) == 2
    reordered = store.save(dict(name='Renamed', entries=list(reversed(first['entries']))), first['id'])
    with pytest.raises(MediaError, match='asset_not_found'):
        store.save(dict(name='Broken', entries=[dict(asset_id='missing')]), first['id'])
    assert store.list() == [reordered]
    library.close()
    library.initialize()
    assert PlaylistStore(library.engine).list() == [reordered]
    store.delete(first['id'])
    assert store.list() == []
    library.close()


def test_queue_eof_previous_seek_pause_loop_and_deferred_terminal():
    async def run():
        engine, player, library, pipeline = setup_player()
        task = asyncio.create_task(player.run())
        try:
            command = dict(protocol_version=1, command_id='start', sequence=1, type='set_queue', payload=dict(entries=[dict(id=i, asset_id=i) for i in 'abc'], current_entry_id='a'))
            engine.admit(command)
            assert len(engine.step()) == 1
            assert engine.recent['start'][1]['status'] == 'accepted'
            player.intended_paused = True  # Pause while asynchronous prepare runs.
            await until(lambda: player.pending is None)
            assert pipeline.music_paused
            assert engine.recent['start'][1]['status'] == 'applied'
            pipeline.resume_music()
            player.intended_paused = False
            for _ in range(4): pipeline.render()
            await until(lambda: engine.session['current_queue_entry_id'] == 'b')
            player.navigate()
            await until(lambda: engine.session['current_queue_entry_id'] == 'c')
            player.navigate(previous=True)
            await until(lambda: engine.session['current_queue_entry_id'] == 'b')
            player.navigate(previous=True)
            await until(lambda: engine.session['current_queue_entry_id'] == 'a')
            player.request('a', .02, paused=True)
            await until(lambda: player.pending is None)
            assert pipeline.music_paused and pipeline.music_cursor == 1920
            assert library.opened[-1][1] == .02
            player.options(dict(loop='track', shuffle=False, crossfade_seconds=0))
            assert player.next_id(automatic=True) == 'a'
            assert player.next_id() == 'b'
            player.options(dict(loop='playlist', shuffle=False, crossfade_seconds=0))
            engine.session['current_queue_entry_id'] = 'c'
            assert player.next_id(automatic=True) == 'a'
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            pipeline.close()
    asyncio.run(run())


def test_shuffle_cycle_and_missing_sources_terminate():
    async def run():
        engine, player, library, pipeline = setup_player()
        library.missing = set('abc')
        player.options(dict(loop='playlist', shuffle=True, crossfade_seconds=0))
        player.set_queue([dict(id=i, asset_id=i) for i in 'abc'], None)
        assert len(set(player.order)) == 3
        reference = list(player.order)
        other_engine, other, _, other_pipeline = setup_player()
        other.options(dict(loop='playlist', shuffle=True, crossfade_seconds=0))
        other.set_queue([dict(id=i, asset_id=i) for i in 'abc'], None)
        assert other.order == reference
        task = asyncio.create_task(player.run())
        try:
            await until(lambda: not player.running)
            assert player.failed == set('abc')
            assert not pipeline.music
            assert engine.session['music_error'] == 'asset_unavailable'
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            pipeline.close()
            other_pipeline.close()
    asyncio.run(run())


def test_crossfade_progresses_with_complementary_nonclipping_gain():
    pipeline = AudioPipeline(Sink())
    old, new = Stream(1, 4800), Stream(.25, 4800)
    pipeline.play_music(old)
    pipeline.play_music(new, .02)
    first = pipeline.render()
    second = pipeline.render()
    assert first[0] == 1
    assert first[-1] > second[-1] > .249
    assert max(first + second) <= 1
    assert old.closed and pipeline.outgoing is None
    pipeline.close()
    assert new.closed


def test_player_warms_and_crossfades_before_outgoing_eof():
    async def run():
        engine, player, library, pipeline = setup_player()
        player.options(dict(loop='off', shuffle=False, crossfade_seconds=.02))
        player.set_queue([dict(id=i, asset_id=i) for i in 'ab'], 'a')
        task = asyncio.create_task(player.run())
        try:
            await until(lambda: player.warm is not None)
            outgoing = pipeline.music
            assert not outgoing.exhausted
            pipeline.render()
            pipeline.render()
            await until(lambda: engine.session['current_queue_entry_id'] == 'b')
            assert pipeline.outgoing is outgoing and not outgoing.exhausted
            assert len(library.opened) == 2
            first, second = pipeline.render(), pipeline.render()
            assert min(first + second) == .5  # No silent gap or doubled gain.
            assert outgoing.closed and pipeline.outgoing is None
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            pipeline.close()
        assert all(stream.closed for _, _, stream in library.opened)
    asyncio.run(run())


def test_shuffle_selected_entry_starts_full_permutation():
    engine, player, _, pipeline = setup_player()
    player.options(dict(loop='off', shuffle=True, crossfade_seconds=0))
    player.set_queue([dict(id=i, asset_id=i) for i in 'abcde'], 'c')
    assert player.order[0] == 'c'
    visited = ['c']
    engine.session['current_queue_entry_id'] = 'c'
    while (identifier := player.next_id()) is not None:
        visited.append(identifier)
        engine.session['current_queue_entry_id'] = identifier
    assert len(visited) == 5 and set(visited) == set('abcde')
    pipeline.close()


def test_decoder_capacity_retry_does_not_skip_valid_source():
    async def run():
        engine, player, library, pipeline = setup_player()
        player.set_queue([dict(id='a', asset_id='a')], 'a')
        original = library.open_music
        attempts = []
        def open_music(*args):
            attempts.append(args)
            if len(attempts) < 3:
                raise MediaError('decoder_capacity')
            return original(*args)
        library.open_music = open_music
        task = asyncio.create_task(player.run())
        try:
            await until(lambda: player.pending is None)
            assert len(attempts) == 3 and engine.session['current_queue_entry_id'] == 'a'
            assert not player.failed
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            pipeline.close()
    asyncio.run(run())


def test_late_decoder_failure_does_not_loop_corrupt_track_and_closes_warm():
    async def run():
        engine, player, library, pipeline = setup_player()
        original = library.open_music
        def corrupt(*args):
            stream = original(*args)
            stream.error = 'decoder_failed'
            return stream
        library.open_music = corrupt
        player.options(dict(loop='track', shuffle=False, crossfade_seconds=0))
        player.set_queue([dict(id='a', asset_id='a')], 'a')
        task = asyncio.create_task(player.run())
        try:
            await until(lambda: player.warm is not None)
            for _ in range(4): pipeline.render()
            await until(lambda: not player.running)
            assert player.failed == {'a'}
            assert engine.session['music_error'] == 'decoder_failed'
            assert len(library.opened) == 2
            assert all(stream.closed for _, _, stream in library.opened)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            pipeline.close()
    asyncio.run(run())
