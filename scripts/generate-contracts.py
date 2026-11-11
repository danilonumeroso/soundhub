"""Generate version-one review artifacts; no application runtime dependency."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "contracts" / "v1"


def obj(properties):
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


def ref(name):
    return {"$ref": "#/$defs/" + name}


def array(value):
    return {"type": "array", "items": value}


def choice(*values):
    return {"enum": list(values)}


def nullable(value):
    return {"anyOf": [value, {"type": "null"}]}


text = {"type": "string", "minLength": 1}
count = {"type": "integer", "minimum": 0}
flag = {"type": "boolean"}
fade = {"type": "integer", "minimum": 0, "maximum": 5000}
gain = {"type": "number", "minimum": 0, "maximum": 1}
percent = {"type": "integer", "minimum": 0, "maximum": 100}
defs = {}
defs["Asset"] = obj(dict(id=text, title=text, kind=choice("music", "ambience", "effect"),
    original_filename=text, storage_key=text, checksum_sha256={"type": "string", "pattern": "^[0-9a-f]{64}$"},
    metadata={"type": "object", "additionalProperties": True}, tags=array(text),
    status=choice("pending", "processing", "ready", "failed"),
    variants=array(obj(dict(id=text, storage_key=text, format=choice("original", "pcm_f32le"), sample_rate=count, channels={"const": 2}))), error_code=nullable(text)))
defs["PlaylistEntry"] = obj(dict(id=text, asset_id=text))
defs["Playlist"] = obj(dict(id=text, name=text, entries={**array(ref("PlaylistEntry")), "maxItems": 256}))
defs["Layer"] = obj(dict(id=text, asset_id=text, role={"const": "ambience"}, gain=gain, loop={"const": True}, fade_in_ms={"const": 0}, fade_out_ms={"const": 0}))
defs["Binding"] = obj(dict(id=text, asset_id=text, label=text, gain=gain, retrigger=choice("overlap", "restart", "ignore_while_active")))
defs["ReceiverVolume"] = obj(dict(device_id=text, volume_percent=percent, muted=flag))
defs["Mix"] = obj(dict(master_gain=gain, music_gain=gain, effects_gain=gain, ambience_gain=gain))
defs["Scene"] = obj(dict(id=text, title=text, tags=array(text), music=nullable(obj(dict(source_kind=choice("asset", "playlist"), source_id=text, gain=gain, loop=flag, shuffle=flag, crossfade_seconds={"type": "number", "minimum": 0, "maximum": 10}))), layers={**array(ref("Layer")), "maxItems": 2}, bindings={**array(ref("Binding")), "maxItems": 8}, transition_ms={"type": "integer", "minimum": 0, "maximum": 10000}, receiver_overrides={**array(ref("ReceiverVolume")), "maxItems": 0}, mix=ref("Mix")))
defs["Scene"]["properties"]["music"]["anyOf"][0]["properties"]["loop_mode"] = choice("off", "track", "playlist")
defs["Binding"]["properties"]["retrigger"] = {"const": "overlap"}
defs["Capabilities"] = obj(dict(volume=flag, mute=flag, grouping=flag, synchronized_playback=flag, sample_formats=array(text), latency_reporting=choice("none", "estimated", "measured")))
defs["Device"] = obj(dict(id=text, adapter_id=text, title=text, zone_id=nullable(text), capabilities=ref("Capabilities"), configured_volume_percent=nullable(percent), configured_muted=nullable(flag)))
defs["Device"]["allOf"] = [
    {"if": {"properties": {"capabilities": {"properties": {capability: {"const": False}}}}},
     "then": {"properties": {field: {"type": "null"}}}}
    for capability, field in [("volume", "configured_volume_percent"), ("mute", "configured_muted")]
]
defs["Zone"] = obj(dict(id=text, title=text))
defs["ImportJob"] = obj(dict(id=text, asset_id=nullable(text), status=choice("pending", "running", "ready", "failed"), error_code=nullable(text), attempt=count))
payloads = {
    "play_asset": obj(dict(asset_id=text)),
    "set_queue": obj(dict(entries={**array(ref("PlaylistEntry")), "maxItems": 256}, current_entry_id=nullable(text))),
    "next_music": obj({}), "previous_music": obj({}),
    "seek_music": obj(dict(position_seconds={"type": "number", "minimum": 0})),
    "set_playback_options": obj(dict(loop=choice("off", "track", "playlist"), shuffle=flag,
        crossfade_seconds={"type": "number", "minimum": 0, "maximum": 10})),
    "pause_music": obj({}), "stop_music": obj({}), "stop_effects": obj(dict(fade_ms=fade)),
    "stop_session": obj(dict(fade_ms=fade)), "resume_session": obj({}),
    "activate_scene": obj(dict(scene=ref("Scene"), entries={**array(ref("PlaylistEntry")), "maxItems": 256})),
    "trigger_effect": obj(dict(asset_id=text, gain=gain)),
    "start_ambience": obj(dict(asset_id=text, gain=gain)),
    "stop_ambience": obj(dict(layer_id=text, fade_ms=fade)),
    "set_mix": obj(dict(master_gain=gain, music_gain=gain, effects_gain=gain, ambience_gain=gain, fade_ms=fade)),
    "set_master_gain": obj(dict(gain=gain)), "request_snapshot": obj({}),
}
defs["Command"] = {"oneOf": [obj(dict(protocol_version={"const": 1}, command_id=text, sequence={"type": "integer", "minimum": 1}, type={"const": kind}, payload=payload)) for kind, payload in payloads.items()]}
defs["CommandResult"] = obj(dict(protocol_version={"const": 1}, engine_instance_id=text, revision=count, command_id=text, sequence={"type": "integer", "minimum": 1}, status=choice("accepted", "applied", "rejected", "failed", "uncertain"), code=nullable(text), sample_position=nullable(count)))
defs["Session"] = obj(dict(id=text, selected_scene_id=nullable(text), dirty=flag, status=choice("idle", "playing", "paused", "degraded"), music_entry_id=nullable(text), music_position_samples=count, master_gain=gain, layers=array(ref("Layer")), bindings=array(ref("Binding")), active_effect_ids=array(text), pending_scene_command_id=nullable(text)))
defs["Snapshot"] = obj(dict(protocol_version={"const": 1}, engine_instance_id=text, revision=count, last_sequence=count, sample_position=count, session=ref("Session"), transport_status=choice("unavailable", "ready", "degraded"), device_states=array(obj(dict(device_id=text, online=flag, observed_volume_percent=nullable(percent), observed_muted=nullable(flag))))))
player_fields = dict(music_source_gain=gain, music_queue={**array(ref("PlaylistEntry")), "maxItems": 256},
    current_queue_entry_id=nullable(text), loop=choice("off", "track", "playlist"), shuffle=flag,
    crossfade_seconds={"type": "number", "minimum": 0, "maximum": 10}, music_error=nullable(text),
    mix=obj(dict(master_gain=gain, music_gain=gain, effects_gain=gain, ambience_gain=gain)),
    mix_peak={"type": "number", "minimum": 0}, mix_error=nullable(text))
defs["Session"]["properties"].update(player_fields)
defs["Session"]["required"].extend(player_fields)
defs["Session"]["properties"]["status"] = choice("idle", "buffering", "playing", "paused", "degraded")
schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "https://soundhub.local/contracts/v1/schema.json", "$defs": defs}
ROOT.mkdir(parents=True, exist_ok=True)
(ROOT / "schema.json").write_text(json.dumps(schema, indent=2) + "\n")
examples = json.loads((ROOT / "fixtures.json").read_text())
def response(name):
    return {"description": name, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/" + name}, "example": examples[name]}}}
components = json.loads(json.dumps(defs).replace("#/$defs/", "#/components/schemas/"))
api = {"openapi": "3.1.0", "info": {"title": "SoundHub planned API contract", "version": "1.0.0"}, "paths": {
    "/api/v1/snapshot": {"get": {"responses": {"200": response("Snapshot"), "503": {"description": "Engine unavailable; no fabricated current state"}}}},
    "/api/v1/commands": {"post": {"description": "Authenticated coordinator admission. Client supplies command_id/type/payload; coordinator assigns sequence. Accepted is not audible playback.", "requestBody": {"required": True, "content": {"application/json": {"schema": {"oneOf": [obj(dict(command_id=text, type={"const": k}, payload=json.loads(json.dumps(v).replace("#/$defs/", "#/components/schemas/")))) for k,v in payloads.items()]}, "example": {k:v for k,v in examples["Command"].items() if k in ("command_id", "type", "payload")}}}}, "responses": {"202": response("CommandResult"), "400": {"description": "Invalid payload"}, "401": {"description": "Authentication required"}, "409": {"description": "Conflict or unsupported capability; stable error code"}, "503": {"description": "Engine unavailable or bounded queue full"}}}},
    "/api/v1/imports/{import_id}": {"get": {"parameters": [{"name":"import_id","in":"path","required":True,"schema":text}], "responses": {"200": response("ImportJob"), "404": {"description":"Unknown import"}}}},
    "/api/v1/scenes/{scene_id}": {"get": {"parameters": [{"name":"scene_id","in":"path","required":True,"schema":text}], "responses": {"200": response("Scene"), "404": {"description":"Unknown scene"}}}}
}, "components": {"schemas": components, "securitySchemes": {"localSession": {"type":"apiKey","in":"cookie","name":"soundhub_session"}}}, "security": [{"localSession": []}]}
api["paths"].pop("/api/v1/scenes/{scene_id}")
for plural, name in [("assets", "Asset"), ("playlists", "Playlist"), ("scenes", "Scene"), ("zones", "Zone"), ("devices", "Device")]:
    resource = "/api/v1/" + plural
    api["paths"][resource] = {"get": {"responses": {"200": {"description": "Ordered definitions", "content": {"application/json": {"schema": array({"$ref":"#/components/schemas/" + name})}}}}}}
    # Uploads/imports create assets; discovery creates devices. Saved definitions have explicit writes.
    if name in ("Playlist", "Scene", "Zone"):
        api["paths"][resource]["post"] = {"requestBody": {"required":True,"content":{"application/json":{"schema":{"$ref":"#/components/schemas/"+name}}}},"responses":{"201":response(name),"409":{"description":"Duplicate ID or invalid reference"}}}
    api["paths"][resource + "/{id}"] = {"parameters":[{"name":"id","in":"path","required":True,"schema":text}],"get":{"responses":{"200":response(name),"404":{"description":"Unknown resource"}}},"delete":{"responses":{"204":{"description":"Deleted definition; does not stop active pinned media"},"409":{"description":"reference_conflict with referencing resource IDs"}}}}
    if name in ("Playlist", "Scene", "Zone", "Device"):
        api["paths"][resource + "/{id}"]["put"] = {"description":"Explicit full saved-definition update; path and body IDs must match. Does not overwrite live session.","requestBody":{"required":True,"content":{"application/json":{"schema":{"$ref":"#/components/schemas/"+name}}}},"responses":{"200":response(name),"409":{"description":"Invalid references or unsupported capability"}}}
# Playlist IDs are assigned by persistence; stable entry IDs are optional on input.
playlist_entry_input = obj(dict(id=text, asset_id=text))
playlist_entry_input["required"] = ["asset_id"]
playlist_input = obj(dict(name=text, entries={**array(playlist_entry_input), "maxItems": 256}))
api["paths"]["/api/v1/playlists"]["get"]["responses"]["200"]["content"]["application/json"]["schema"] = obj(dict(playlists=array({"$ref": "#/components/schemas/Playlist"})))
for route, method in [("/api/v1/playlists", "post"), ("/api/v1/playlists/{id}", "put")]:
    api["paths"][route][method]["requestBody"]["content"]["application/json"]["schema"] = playlist_input
api["paths"]["/api/v1/playlists/{id}"]["put"]["description"] = "Replace saved name and ordered entries; runtime queue remains a separate copy."
scene_input = json.loads(json.dumps(defs["Scene"]))
scene_input["properties"].pop("id")
scene_input["required"].remove("id")
api["paths"]["/api/v1/scenes"]["get"]["responses"]["200"]["content"]["application/json"]["schema"] = obj(dict(scenes=array({"$ref": "#/components/schemas/Scene"})))
for route, method in [("/api/v1/scenes", "post"), ("/api/v1/scenes/{id}", "put")]:
    api["paths"][route][method]["requestBody"]["content"]["application/json"]["schema"] = json.loads(json.dumps(scene_input).replace("#/$defs/", "#/components/schemas/"))
api["paths"]["/api/v1/scenes/{id}"]["put"]["description"] = "Explicit saved-definition replacement; does not alter the live session."
api["paths"]["/api/v1/scenes/{id}"]["delete"]["responses"] = {"200": {"description": "Deleted saved definition; live session remains independent", "content": {"application/json": {"schema": obj(dict(status={"const": "deleted"}))}}}, "404": {"description": "Unknown scene"}}
api["paths"]["/api/v1/scenes/save-session"] = {"post": {"description": "Explicitly save the current runtime as a new definition.", "requestBody": {"required": True, "content": {"application/json": {"schema": obj(dict(title=text, tags=array(text)))}}}, "responses": {"201": response("Scene"), "409": {"description": "Runtime cannot be represented as a saved scene"}}}}
api["paths"]["/api/v1/scenes/{id}/activate"] = {"post": {"parameters": [{"name": "id", "in": "path", "required": True, "schema": text}], "description": "Resolve a saved definition and admit a new scene command. Preparation failure preserves the prior live session.", "responses": {"202": response("CommandResult"), "404": {"description": "Unknown scene or referenced source"}, "409": {"description": "Scene reference or resource capacity error"}, "503": {"description": "Engine unavailable"}}}}
(ROOT / "openapi.json").write_text(json.dumps(api, indent=2) + "\n")
