"""Music leveling: measured loudness becomes a per-track gain that equalizes perceived volume."""
import asyncio
import math
import shutil
import subprocess

import pytest
import sqlalchemy as sa

from soundhub_api.config import Settings
from soundhub_api.media import ASSETS, MAX_BOOST_DB, PEAK_CEILING_DB, MediaLibrary, normalization_gain


def db(gain):
    return 20 * math.log10(gain)


def test_gain_moves_loudness_to_target_and_caps_boost_and_peak():
    assert db(normalization_gain(-16, -10, -3)) == pytest.approx(-6)  # loud track is attenuated
    assert db(normalization_gain(-16, -20, -15)) == pytest.approx(4)  # quiet track is lifted
    assert db(normalization_gain(-16, -40, -30)) == pytest.approx(MAX_BOOST_DB)  # never lifted beyond the cap
    assert db(normalization_gain(-16, -20, -2)) == pytest.approx(PEAK_CEILING_DB + 2)  # peak ceiling wins over the target
    assert normalization_gain(None, -20, -5) == 1.0  # leveling disabled
    assert normalization_gain(-16, None, None) == 1.0  # not measured yet
    assert normalization_gain(-16, float('-inf'), -5) == 1.0


def test_loudness_target_setting_accepts_off_and_rejects_out_of_range(tmp_path):
    assert Settings(loudness_target_lufs="off", _env_file=None).loudness_target_lufs is None
    assert Settings(loudness_target_lufs="-18", _env_file=None).loudness_target_lufs == -18
    assert Settings(_env_file=None).loudness_target_lufs == -16
    with pytest.raises(ValueError):
        Settings(loudness_target_lufs="5", _env_file=None)


@pytest.fixture
def tools():
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('ffmpeg tools unavailable')


def tone(path, volume):
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=4:sample_rate=48000',
                    '-af', f'volume={volume}', str(path)], check=True)


def test_background_analysis_levels_loud_and_quiet_tracks_to_the_same_loudness(tools, tmp_path):
    root = tmp_path / 'music'
    root.mkdir()
    tone(root / 'loud.wav', 4)
    tone(root / 'quiet.wav', 1.26)
    library = MediaLibrary(tmp_path / 'data', root, loudness_target=-16)
    library.initialize()
    try:
        async def scan():
            library.start_scan()
            await library.scan_task
        asyncio.run(scan())
        assert library.scan_state['status'] == 'completed'
        library.analysis_thread.join(60)
        assert library.loudness_pending() == 0
        with library.engine.connect() as connection:
            rows = {row['relative_path']: row for row in connection.execute(sa.select(ASSETS)).mappings()}
        assert {row['loudness_status'] for row in rows.values()} == {'done'}
        loud, quiet = rows['loud.wav'], rows['quiet.wav']
        assert loud['loudness_lufs'] - quiet['loudness_lufs'] > 8
        leveled = [row['loudness_lufs'] + db(normalization_gain(-16, row['loudness_lufs'], row['true_peak_db'])) for row in (loud, quiet)]
        assert leveled[0] == pytest.approx(leveled[1], abs=0.5)
        loud_stream, quiet_stream = library.open_music(loud['id']), library.open_music(quiet['id'])
        try:
            assert loud_stream.normalization_gain < 1 < quiet_stream.normalization_gain
        finally:
            # Decoder slots are process-wide: release them so other tests keep their capacity.
            loud_stream.close()
            quiet_stream.close()
            for stream in (loud_stream, quiet_stream):
                stream.thread.join(3)
    finally:
        library.close()


def test_changed_files_are_measured_again(tools, tmp_path):
    root = tmp_path / 'music'
    root.mkdir()
    tone(root / 'song.wav', 1)
    library = MediaLibrary(tmp_path / 'data', root, loudness_target=-16)
    library.initialize()
    try:
        async def scan():
            library.start_scan()
            await library.scan_task
        asyncio.run(scan())
        library.analysis_thread.join(60)
        with library.engine.connect() as connection:
            before = connection.execute(sa.select(ASSETS.c.loudness_lufs)).scalar_one()
        tone(root / 'song.wav', 4)
        asyncio.run(scan())
        library.analysis_thread.join(60)
        with library.engine.connect() as connection:
            after = connection.execute(sa.select(ASSETS.c.loudness_lufs)).scalar_one()
        assert after - before > 8
    finally:
        library.close()
