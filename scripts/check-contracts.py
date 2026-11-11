"""Validate shared fixtures using the standard JSON Schema implementation."""
import copy
import json
from pathlib import Path
from jsonschema import Draft202012Validator

root = Path(__file__).resolve().parents[1] / "contracts" / "v1"
schema = json.loads((root / "schema.json").read_text())
fixtures = json.loads((root / "fixtures.json").read_text())
Draft202012Validator.check_schema(schema)
assert set(fixtures) == set(schema["$defs"]), "Every definition needs a fixture"
for name, fixture in fixtures.items():
    validator = Draft202012Validator({**schema, "$ref": "#/$defs/" + name})
    validator.validate(fixture)
    invalid = copy.deepcopy(fixture)
    invalid["unexpected_field"] = True
    assert not validator.is_valid(invalid), name
result_validator = Draft202012Validator({**schema, "$ref": "#/$defs/CommandResult"})
for status in ["accepted", "applied", "rejected", "failed", "uncertain"]:
    result_validator.validate({**fixtures["CommandResult"], "status": status})
command_validator = Draft202012Validator({**schema, "$ref": "#/$defs/Command"})
scene_validator = Draft202012Validator({**schema, "$ref": "#/$defs/Scene"})
scene = fixtures["Scene"]
scene_validator.validate(scene)
activation = {**fixtures["Command"], "type": "activate_scene", "payload": {"scene": scene, "entries": fixtures["Playlist"]["entries"]}}
command_validator.validate(activation)
for field, value in [("layers", [fixtures["Layer"]] * 3), ("bindings", [fixtures["Binding"]] * 9), ("transition_ms", 10001), ("receiver_overrides", [fixtures["ReceiverVolume"]])]:
    assert not scene_validator.is_valid({**scene, field: value}), field
assert not command_validator.is_valid({**activation, "payload": {"scene": scene}}), "Resolved entries are explicit"
invalid_scene = copy.deepcopy(scene)
invalid_scene["music"]["crossfade_seconds"] = 10.01
assert not scene_validator.is_valid(invalid_scene), "Bounded scene crossfade"
for mode in ("off", "track", "playlist"):
    scene_validator.validate({**scene, "music": {**scene["music"], "loop_mode": mode}})
legacy_scene = copy.deepcopy(scene)
legacy_scene["music"].pop("loop_mode", None)
scene_validator.validate(legacy_scene)
assert not scene_validator.is_valid({**scene, "music": {**scene["music"], "loop_mode": "all"}}), "Invalid scene loop mode"
play = {**fixtures["Command"], "type": "play_asset", "payload": {"asset_id": "asset-first-play"}}
command_validator.validate(play)
for payload in [{}, {"asset_id": ""}, {"asset_id": "asset", "path": "/tmp/audio"}]:
    assert not command_validator.is_valid({**play, "payload": payload}), "Play requires only an asset ID"
invalid = copy.deepcopy(fixtures["Command"])
invalid["payload"] = {"gain": 1}
assert not command_validator.is_valid(invalid), "Mismatched payload must fail"
device_validator = Draft202012Validator({**schema, "$ref": "#/$defs/Device"})
invalid = copy.deepcopy(fixtures["Device"])
invalid["capabilities"]["volume"] = False
assert not device_validator.is_valid(invalid), "Unsupported volume intent must fail"
invalid["configured_volume_percent"] = None
device_validator.validate(invalid)
snapshot_validator = Draft202012Validator({**schema, "$ref": "#/$defs/Snapshot"})
invalid = copy.deepcopy(fixtures["Snapshot"])
invalid["last_sequence"] = -1
assert not snapshot_validator.is_valid(invalid), "Sequence recovery cannot be negative"
invalid.pop("last_sequence")
assert not snapshot_validator.is_valid(invalid), "Snapshots require sequence recovery metadata"
entries = fixtures["Playlist"]["entries"]
assert entries[0]["asset_id"] == entries[1]["asset_id"]
assert entries[0]["id"] != entries[1]["id"]
print(f"Validated {len(fixtures)} fixtures, command outcomes and negative cases")
for kind, payload in {
    "trigger_effect": {"asset_id": "asset-rain", "gain": 0.7},
    "start_ambience": {"asset_id": "asset-rain", "gain": 0.5},
    "stop_ambience": {"layer_id": "asset-rain", "fade_ms": 5000},
    "stop_effects": {"fade_ms": 0},
    "set_mix": {"master_gain": 1, "music_gain": 0.5, "effects_gain": 0.5, "ambience_gain": 0.5, "fade_ms": 100},
    "set_queue": {"entries": fixtures["Playlist"]["entries"], "current_entry_id": "entry-1"},
    "next_music": {}, "previous_music": {}, "seek_music": {"position_seconds": 1.25},
    "set_playback_options": {"loop": "playlist", "shuffle": True, "crossfade_seconds": 2.5},
}.items():
    command_validator.validate({**play, "type": kind, "payload": payload})
for kind, payload in [
    ("trigger_effect", {"binding_id": "legacy-binding"}),
    ("trigger_effect", {"asset_id": "asset", "gain": 1.01}),
    ("start_ambience", {"asset_id": "asset", "gain": -0.01}),
    ("stop_ambience", {"layer_id": "layer", "fade_ms": 5001}),
    ("stop_session", {"fade_ms": 5001}),
    ("set_mix", {"master_gain": 1, "fade_ms": 100}),
    ("set_queue", {"entries": [fixtures["PlaylistEntry"]] * 257, "current_entry_id": None}),
    ("seek_music", {"position_seconds": -1}),
    ("set_playback_options", {"loop": "all", "shuffle": False, "crossfade_seconds": 0}),
    ("set_playback_options", {"loop": "off", "shuffle": False, "crossfade_seconds": 10.01}),
]:
    assert not command_validator.is_valid({**play, "type": kind, "payload": payload}), kind
