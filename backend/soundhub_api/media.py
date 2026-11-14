"""Bounded media preparation and SQLite metadata, outside the render loop."""
import asyncio
from array import array
import json
import importlib.util
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from uuid import UUID, uuid4
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

MAX_UPLOAD_BYTES = 100_000_000  # 100 MB, in decimal bytes.
MAX_SECONDS = 120
MAX_PCM_BYTES = MAX_SECONDS * 48000 * 8
MAX_LIBRARY_BYTES = 1_000_000_000  # Original sources and legacy PCM share this quota.
ASSETS = sa.Table('assets', sa.MetaData(), sa.Column('id', sa.String, primary_key=True),
    sa.Column('name', sa.String), sa.Column('duration_seconds', sa.Float), sa.Column('frames', sa.Integer),
    sa.Column('source_type', sa.String), sa.Column('source_root', sa.String),
    sa.Column('relative_path', sa.String), sa.Column('source_size', sa.Integer),
    sa.Column('source_mtime_ns', sa.Integer), sa.Column('availability', sa.String), sa.Column('scan_token', sa.String),
    sa.Column('loudness_lufs', sa.Float), sa.Column('true_peak_db', sa.Float), sa.Column('loudness_status', sa.String))
MAX_BOOST_DB = 12.0  # Never lift a quiet track by more than this.
PEAK_CEILING_DB = -1.0  # Leveling must not push the true peak above this.


def normalization_gain(target_lufs, loudness_lufs, true_peak_db):
    """Linear gain that brings a measured track to the target loudness without clipping."""
    if target_lufs is None or loudness_lufs is None or not math.isfinite(loudness_lufs):
        return 1.0
    gain_db = target_lufs - loudness_lufs
    if true_peak_db is not None and math.isfinite(true_peak_db):
        gain_db = min(gain_db, PEAK_CEILING_DB - true_peak_db)
    return 10 ** (min(gain_db, MAX_BOOST_DB) / 20)



class MediaError(Exception):
    def __init__(self, code, status_code=422):
        self.code, self.status_code = code, status_code
        super().__init__(code)

class MediaLibrary:
    def __init__(self, data_dir, media_root=None, loudness_target=None):
        # Target integrated loudness in LUFS for music leveling; None disables it.
        self.loudness_target = loudness_target
        self.analysis_thread = None
        self.analysis_stop = threading.Event()
        self.analysis_lock = threading.Lock()
        self.root = Path(data_dir).resolve()
        self.audio_dir = self.root / 'prepared'
        self.engine = None
        self.import_lock = asyncio.Lock()
        self.media_root = Path(media_root or Path.home() / 'Music' / 'SoundHub').expanduser().absolute()
        self.scan_cancel = threading.Event()
        self.scan_task = None
        self.scan_state = dict(status='idle', scanned=0, code=None)

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.audio_dir.mkdir(mode=0o700, exist_ok=True)
        self.engine = sa.create_engine(sa.URL.create('sqlite', database=str(self.root / 'soundhub.sqlite3')))
        with self.engine.begin() as connection:
            # API and engine may start together; serialize revision discovery and DDL.
            connection.exec_driver_sql('BEGIN IMMEDIATE')
            context = MigrationContext.configure(connection)
            revision = context.get_current_revision()
            if revision is None:
                spec = importlib.util.spec_from_file_location('asset_migration', Path(__file__).parent / 'migrations/versions/0001_assets.py')
                migration = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(migration)
                with Operations.context(context):
                    migration.upgrade()
                    Operations(context).execute(sa.text('CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)'))
                    Operations(context).execute(sa.text("INSERT INTO alembic_version VALUES ('0001_assets')"))
                revision = '0001_assets'
            if revision == '0001_assets':
                spec = importlib.util.spec_from_file_location('local_migration', Path(__file__).parent / 'migrations/versions/0002_local_sources.py')
                migration = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(migration)
                with Operations.context(context):
                    migration.upgrade()
                    connection.execute(sa.text("UPDATE alembic_version SET version_num = '0002_local_sources'"))
                revision = '0002_local_sources'
            if revision == '0002_local_sources':
                spec = importlib.util.spec_from_file_location('scan_migration', Path(__file__).parent / 'migrations/versions/0003_scan_generation.py')
                migration = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(migration)
                with Operations.context(context):
                    migration.upgrade()
                    connection.execute(sa.text("UPDATE alembic_version SET version_num = '0003_scan_generation'"))
                revision = '0003_scan_generation'
            if revision == '0003_scan_generation':
                spec = importlib.util.spec_from_file_location('playlist_migration', Path(__file__).parent / 'migrations/versions/0004_playlists.py')
                migration = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(migration)
                with Operations.context(context):
                    migration.upgrade()
                    connection.execute(sa.text("UPDATE alembic_version SET version_num = '0004_playlists'"))
                revision = '0004_playlists'
            if revision == '0004_playlists':
                spec = importlib.util.spec_from_file_location('scene_migration', Path(__file__).parent / 'migrations/versions/0005_scenes.py')
                migration = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(migration)
                with Operations.context(context):
                    migration.upgrade()
                    connection.execute(sa.text("UPDATE alembic_version SET version_num = '0005_scenes'"))
                revision = '0005_scenes'
            if revision == '0005_scenes':
                spec = importlib.util.spec_from_file_location('loudness_migration', Path(__file__).parent / 'migrations/versions/0006_loudness.py')
                migration = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(migration)
                with Operations.context(context):
                    migration.upgrade()
                    connection.execute(sa.text("UPDATE alembic_version SET version_num = '0006_loudness'"))
            elif revision != '0006_loudness':
                raise MediaError('unsupported_database_revision', 503)

    def close(self):
        self.analysis_stop.set()
        thread = self.analysis_thread
        if thread is not None and thread.is_alive():
            thread.join(5)
        if self.engine is not None:
            self.engine.dispose()

    def loudness_pending(self):
        with self.engine.connect() as connection:
            return connection.execute(sa.select(sa.func.count()).select_from(ASSETS).where(
                ASSETS.c.availability == 'available', sa.or_(ASSETS.c.loudness_status == 'pending', ASSETS.c.loudness_status.is_(None)))).scalar_one()

    def start_analysis(self):
        """Measure loudness of unanalysed assets with one low-priority worker (API process only)."""
        if self.loudness_target is None or not shutil.which('ffmpeg'):
            return
        with self.analysis_lock:
            if self.analysis_thread is not None and self.analysis_thread.is_alive():
                return
            self.analysis_stop.clear()
            self.analysis_thread = threading.Thread(target=self._analyze_pending, daemon=True)
            self.analysis_thread.start()

    def _analyze_pending(self):
        attempted = set()
        while not self.analysis_stop.is_set():
            with self.engine.connect() as connection:
                row = connection.execute(sa.select(ASSETS).where(ASSETS.c.availability == 'available',
                    sa.or_(ASSETS.c.loudness_status == 'pending', ASSETS.c.loudness_status.is_(None)),
                    ASSETS.c.id.not_in(attempted) if attempted else sa.true()).limit(1)).mappings().first()
            if row is None:
                return
            attempted.add(row['id'])
            try:
                loudness, peak = self._measure(row)
                values = dict(loudness_lufs=loudness, true_peak_db=peak, loudness_status='done')
            except (MediaError, OSError, ValueError, KeyError, subprocess.SubprocessError):
                if self.analysis_stop.is_set():
                    return
                values = dict(loudness_status='failed')
            with self.engine.begin() as connection:
                connection.execute(ASSETS.update().where(ASSETS.c.id == row['id']).values(**values))

    def _measure(self, row):
        """Integrated loudness (LUFS) and true peak (dBTP) via ffmpeg loudnorm; needs a full decode."""
        descriptor = None
        args = ['ffmpeg', '-v', 'info', '-nostdin', '-protocol_whitelist', 'file,pipe']
        try:
            if row['source_type'] == 'local':
                descriptor = self._open_local(row)
                args += ['-format_whitelist', 'wav,mp3,flac,ogg,mov,matroska,aac,asf,aiff', '-i', f'/dev/fd/{descriptor}']
            else:
                source = self.audio_dir / (row['id'] + '.source')
                if source.is_file():
                    args += ['-format_whitelist', 'wav,mp3,flac,ogg,mov,matroska,aac,asf,aiff', '-i', str(source)]
                else:
                    args += ['-f', 'f32le', '-ar', '48000', '-ac', '2', '-i', str(self.audio_dir / (row['id'] + '.f32'))]
            args += ['-map', '0:a:0', '-vn', '-af', 'loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json', '-f', 'null', '-']
            process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                       pass_fds=() if descriptor is None else (descriptor,),
                                       preexec_fn=lambda: os.nice(19))  # Never compete with live playback.
            try:
                import time
                deadline = time.monotonic() + 900
                while True:
                    if self.analysis_stop.is_set() or time.monotonic() > deadline:
                        raise MediaError('analysis_cancelled')
                    try:
                        _, error_output = process.communicate(timeout=.5)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
            if process.returncode:
                raise MediaError('analysis_failed')
            start = error_output.rindex('{')
            report = json.loads(error_output[start:error_output.index('}', start) + 1])
            loudness, peak = float(report['input_i']), float(report['input_tp'])
            if not math.isfinite(loudness) or not math.isfinite(peak):
                raise MediaError('analysis_failed')  # Silent files report -inf.
            return loudness, peak
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def _public(self, row):
        return dict(id=row['id'], name=row['name'], duration_seconds=row['duration_seconds'],
            status='ready' if row['availability'] == 'available' else 'unavailable',
            source_type=row['source_type'], availability=row['availability'], sample_rate=48000, channels=2)

    def library_status(self):
        return dict(root=str(self.media_root), root_available=self._root_available(),
                    upload_enabled=False, scan=dict(self.scan_state), assets=self.list_assets(),
                    loudness_pending=self.loudness_pending() if self.loudness_target is not None else 0)

    def _root_available(self):
        return self.media_root.is_dir() and not self.media_root.is_symlink() and self.media_root.resolve() == self.media_root

    def start_scan(self):
        if self.scan_task is not None and not self.scan_task.done():
            raise MediaError('scan_busy', 409)
        self.scan_cancel.clear()
        self.scan_state = dict(status='running', scanned=0, code=None)
        self.scan_task = asyncio.create_task(asyncio.to_thread(self._scan))
        return dict(self.scan_state)

    def cancel_scan(self):
        self.scan_cancel.set()
        return dict(self.scan_state)

    async def stop_scan(self):
        self.scan_cancel.set()
        if self.scan_task is not None:
            await self.scan_task

    def _open_local(self, row, check_signature=True):
        """Open each component without following links; the decoder owns the final fd."""
        if row['source_root'] != str(self.media_root) or not self._root_available():
            raise MediaError('asset_unavailable')
        parts = Path(row['relative_path']).parts
        if not parts or any(part in {'.', '..', ''} for part in parts) or Path(row['relative_path']).is_absolute():
            raise MediaError('asset_unavailable')
        descriptor = None
        try:
            descriptor = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
            for part in self.media_root.parts[1:]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            for index, part in enumerate(parts):
                flags = os.O_RDONLY | os.O_NOFOLLOW
                if index < len(parts) - 1:
                    flags |= os.O_DIRECTORY
                child = os.open(part, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            import stat
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise MediaError('asset_unavailable')
            if check_signature and (info.st_size != row['source_size'] or info.st_mtime_ns != row['source_mtime_ns']):
                raise MediaError('asset_changed')
            result, descriptor = descriptor, None
            return result
        except OSError as error:
            raise MediaError('asset_unavailable') from error
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def _scan(self):
        """A single bounded probe worker; never invoked by the audio render loop."""
        token = str(uuid4())
        try:
            if not self._root_available():
                self.scan_state.update(status='failed', code='library_root_unavailable')
                return
            root_info = self.media_root.stat()
            if not shutil.which('ffprobe'):
                self.scan_state.update(status='failed', code='decoder_unavailable')
                return
            extensions = {'.wav', '.mp3', '.flac', '.ogg', '.opus', '.m4a', '.aac', '.mp4', '.aiff', '.aif', '.wma'}
            traversal_errors = []
            for folder, directories, filenames in os.walk(self.media_root, followlinks=False, onerror=traversal_errors.append):
                directories[:] = [name for name in directories if not (Path(folder) / name).is_symlink()]
                for filename in filenames:
                    if self.scan_cancel.is_set():
                        self.scan_state.update(status='cancelled')
                        return
                    path = Path(folder) / filename
                    if path.suffix.lower() not in extensions or path.is_symlink():
                        continue
                    relative = str(path.relative_to(self.media_root))
                    self.scan_state['scanned'] += 1
                    with self.engine.connect() as connection:
                        row = connection.execute(sa.select(ASSETS).where(ASSETS.c.source_root == str(self.media_root), ASSETS.c.relative_path == relative)).mappings().first()
                    values = dict(source_type='local', source_root=str(self.media_root), relative_path=relative, scan_token=token)
                    descriptor = None
                    try:
                        descriptor = self._open_local(values, check_signature=False)
                        info = os.fstat(descriptor)
                        if row and row['availability'] == 'available' and (row['source_size'], row['source_mtime_ns']) == (info.st_size, info.st_mtime_ns):
                            with self.engine.begin() as connection:
                                connection.execute(ASSETS.update().where(ASSETS.c.id == row['id']).values(scan_token=token))
                            continue
                        probe = subprocess.Popen(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe',
                            '-format_whitelist', 'wav,mp3,flac,ogg,mov,matroska,aac,asf,aiff',
                            '-select_streams', 'a:0', '-show_entries', 'stream=codec_type:format=duration',
                            '-of', 'json', f'/dev/fd/{descriptor}'], pass_fds=(descriptor,), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                        import time
                        deadline = time.monotonic() + 15
                        try:
                            while True:
                                if self.scan_cancel.is_set() or time.monotonic() > deadline:
                                    raise MediaError('scan_cancelled' if self.scan_cancel.is_set() else 'invalid_audio')
                                try:
                                    output, _ = probe.communicate(timeout=.1)
                                    break
                                except subprocess.TimeoutExpired:
                                    continue
                            metadata = json.loads(output)
                            duration = float(metadata['format']['duration'])
                            if probe.returncode or not math.isfinite(duration) or duration <= 0 or duration * 48000 >= 2 ** 63 or not metadata.get('streams'):
                                raise MediaError('invalid_audio')
                            after = os.fstat(descriptor)
                            if (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                                raise MediaError('asset_changed')
                            values.update(duration_seconds=duration, frames=round(duration * 48000), availability='available',
                                loudness_lufs=None, true_peak_db=None, loudness_status='pending')
                        finally:
                            if probe.poll() is None:
                                probe.kill()
                            probe.communicate()
                    except (MediaError, OSError, ValueError, KeyError, TypeError) as error:
                        if self.scan_cancel.is_set():
                            self.scan_state.update(status='cancelled')
                            return
                        values.update(duration_seconds=row['duration_seconds'] if row else 0,
                            frames=row['frames'] if row else 0,
                            availability='changed' if isinstance(error, MediaError) and error.code == 'asset_changed' else 'invalid')
                    finally:
                        if descriptor is not None:
                            info = os.fstat(descriptor)
                            os.close(descriptor)
                            values.update(source_size=info.st_size, source_mtime_ns=info.st_mtime_ns)
                    values['name'] = row['name'] if row else filename
                    with self.engine.begin() as connection:
                        if row:
                            connection.execute(ASSETS.update().where(ASSETS.c.id == row['id']).values(**values))
                        else:
                            connection.execute(ASSETS.insert().values(id=str(uuid4()), **values))
            if self.scan_cancel.is_set():
                self.scan_state.update(status='cancelled')
                return
            final_root_info = self.media_root.stat() if self._root_available() else None
            if (traversal_errors or final_root_info is None or
                    (root_info.st_dev, root_info.st_ino) != (final_root_info.st_dev, final_root_info.st_ino)):
                self.scan_state.update(status='failed', code='library_root_unavailable')
                return
            with self.engine.begin() as connection:
                statement = ASSETS.update().where(ASSETS.c.source_root == str(self.media_root),
                    sa.or_(ASSETS.c.scan_token != token, ASSETS.c.scan_token.is_(None)))
                connection.execute(statement.values(availability='missing'))
            self.scan_state.update(status='completed')
            self.start_analysis()
        except Exception:
            self.scan_state.update(status='failed', code='scan_failed')

    def list_assets(self):
        with self.engine.connect() as connection:
            return [self._public(row) for row in connection.execute(sa.select(ASSETS)).mappings()]

    def get_asset(self, asset_id):
        with self.engine.connect() as connection:
            row = connection.execute(sa.select(ASSETS).where(ASSETS.c.id == asset_id)).mappings().first()
        if row is None:
            raise MediaError('asset_not_found', 404)
        return self._public(row)

    def validate_effect_source(self, asset_id):
        """Validate cached PCM against its current local source signature."""
        with self.engine.connect() as connection:
            row = connection.execute(sa.select(ASSETS).where(ASSETS.c.id == asset_id)).mappings().first()
        if row is None or row['availability'] != 'available':
            raise MediaError('asset_unavailable')
        if row['source_type'] == 'local':
            os.close(self._open_local(row))
        return (row['source_size'], row['source_mtime_ns'])

    def load_samples(self, asset_id, max_seconds=MAX_SECONDS):
        try:
            if str(UUID(asset_id)) != asset_id:
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise MediaError('asset_not_ready') from None
        self.get_asset(asset_id)
        if self.get_asset(asset_id)['source_type'] == 'local' or (self.audio_dir / (asset_id + '.source')).is_file():
            # Short effect preparation remains bounded and outside the mixer.
            if self.get_asset(asset_id)['duration_seconds'] > max_seconds:
                raise MediaError('effect_too_long')
            import time
            decoder = self.open_music(asset_id)
            samples = array('f')
            deadline = time.monotonic() + 30
            try:
                while not decoder.exhausted:
                    if time.monotonic() > deadline:
                        raise MediaError('asset_not_ready')
                    block = decoder.read(960)
                    samples.extend(block)
                    if len(samples) > max_seconds * 48000 * 2:
                        raise MediaError('effect_too_long')
                    if not block:
                        time.sleep(.001)
                if decoder.error or not samples:
                    raise MediaError('asset_not_ready')
                return samples
            finally:
                decoder.close()
        try:
            samples = array('f')
            with (self.audio_dir / (asset_id + '.f32')).open('rb') as stream:
                if os.fstat(stream.fileno()).st_size > MAX_PCM_BYTES:
                    raise MediaError('asset_not_ready')
                samples.frombytes(stream.read(MAX_PCM_BYTES + 1))
            if not samples or len(samples) % 2 or len(samples) * 4 > MAX_PCM_BYTES:
                raise MediaError('asset_not_ready')
            if len(samples) > max_seconds * 48000 * 2:
                raise MediaError('effect_too_long')
            if sys.byteorder != 'little':
                samples.byteswap()
            if any(not math.isfinite(value) for value in samples):
                raise MediaError('asset_not_ready')
            return samples
        except (OSError, ValueError) as error:
            raise MediaError('asset_not_ready') from error

    def _leveled(self, stream, row, loop):
        """Attach the per-track leveling gain; looping ambience keeps its own volume untouched."""
        if not loop and row['loudness_status'] == 'done':
            stream.normalization_gain = normalization_gain(self.loudness_target, row['loudness_lufs'], row['true_peak_db'])
        return stream

    def open_music(self, asset_id, position_seconds=0, loop=False):
        from .engine.music import MusicStream
        try:
            if str(UUID(asset_id)) != asset_id:
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise MediaError('asset_not_ready') from None
        self.get_asset(asset_id)
        with self.engine.connect() as connection:
            row = connection.execute(sa.select(ASSETS).where(ASSETS.c.id == asset_id)).mappings().one()
        if row['availability'] != 'available':
            raise MediaError('asset_unavailable')
        if row['source_type'] == 'local':
            descriptor = self._open_local(row)
            try:
                return self._leveled(MusicStream(f'/dev/fd/{descriptor}', descriptor=descriptor, position_seconds=position_seconds, loop=loop, duration_seconds=row['duration_seconds']).prepare(), row, loop)
            except RuntimeError as error:
                raise MediaError(str(error)) from error
        source = self.audio_dir / (asset_id + '.source')
        raw = not source.is_file()
        if raw:
            source = self.audio_dir / (asset_id + '.f32')
        try:
            return self._leveled(MusicStream(source, raw=raw, position_seconds=position_seconds, loop=loop, duration_seconds=row['duration_seconds']).prepare(), row, loop)
        except RuntimeError as error:
            raise MediaError(str(error)) from error

    async def import_stream(self, filename, chunks):
        if (not filename or not filename.strip() or len(filename) > 255 or '/' in filename
                or '\\' in filename or any(ord(c) < 32 for c in filename) or filename in {'.', '..'}):
            raise MediaError('invalid_filename')
        if self.import_lock.locked():
            raise MediaError('import_busy', 429)
        async with self.import_lock:
            if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
                raise MediaError('decoder_unavailable', 503)
            try:
                with tempfile.TemporaryDirectory(prefix='import-', dir=self.root) as folder:
                    source = Path(folder) / 'source'
                    size = 0
                    with source.open('wb') as stream:
                        async for chunk in chunks:
                            size += len(chunk)
                            if size > MAX_UPLOAD_BYTES:
                                raise MediaError('upload_too_large', 413)
                            stream.write(chunk)
                    if size == 0:
                        raise MediaError('invalid_audio')
                    worker = asyncio.create_task(asyncio.to_thread(self._prepare, filename, source, Path(folder)))
                    try:
                        return await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        # Keep the one-worker reservation and private files until
                        # subprocess completion, even if the browser disconnects.
                        await worker
                        raise
            except OSError as error:
                raise MediaError('storage_unavailable', 503) from error

    def _prepare(self, filename, source, folder):
        published = None
        safe_input = ['-protocol_whitelist', 'file,pipe', '-format_whitelist', 'wav,mp3,flac,ogg,mov,matroska,aac']
        try:
            probe = subprocess.run(['ffprobe', '-v', 'error', *safe_input,
                '-select_streams', 'a:0', '-show_entries', 'stream=codec_type:format=duration', '-of', 'json', str(source)],
                capture_output=True, timeout=15, check=True)
            metadata = json.loads(probe.stdout)
            duration = float(metadata['format']['duration'])
            if not math.isfinite(duration) or duration <= 0 or duration * 48000 >= 2 ** 63:
                raise MediaError('invalid_audio')
            if not any(s.get('codec_type') == 'audio' for s in metadata['streams']):
                raise MediaError('invalid_audio')
            # Validate decoding without expanding a long compressed source on disk.
            subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', *safe_input, '-i', str(source),
                '-map', '0:a:0', '-vn', '-t', '0.1', '-f', 'null', '-'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=True)
            size = source.stat().st_size
            if sum(path.stat().st_size for path in self.audio_dir.iterdir() if path.is_file()) + size > MAX_LIBRARY_BYTES:
                raise MediaError('library_storage_limit', 413)
            asset_id = str(uuid4())
            published = self.audio_dir / (asset_id + '.source')
            os.replace(source, published)
            with self.engine.begin() as connection:
                connection.execute(ASSETS.insert().values(id=asset_id, name=filename,
                    duration_seconds=duration, frames=round(duration * 48000), source_type='imported', availability='available'))
            return self.get_asset(asset_id)
        except (MediaError, subprocess.SubprocessError, ValueError, KeyError, TypeError, OSError, sa.exc.SQLAlchemyError) as error:
            if published is not None:
                published.unlink(missing_ok=True)
            if isinstance(error, MediaError):
                raise
            if isinstance(error, (OSError, sa.exc.SQLAlchemyError)):
                raise MediaError('storage_unavailable', 503) from error
            raise MediaError('invalid_audio') from error
