"""Strict shared-contract validation and bounded NDJSON framing."""
import json
from jsonschema import Draft202012Validator


class InvalidFrame(ValueError):
    def __init__(self, code, command=None):
        self.code, self.command = code, command


class Protocol:
    def __init__(self, schema, limit):
        self.limit = limit
        self.validator = Draft202012Validator({'$ref': '#/$defs/Command', '$defs': schema['$defs']})

    def decode(self, frame):
        command = None
        try:
            if len(frame) > self.limit or not frame.endswith(b'\n'):
                raise ValueError()
            command = json.loads(frame, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            if not isinstance(command, dict):
                raise ValueError()
            if command.get('protocol_version') != 1:
                raise InvalidFrame('unsupported_version', recover(command))
            if not self.validator.is_valid(command):
                raise ValueError()
            return command
        except InvalidFrame:
            raise
        except (ValueError, UnicodeError, RecursionError):
            raise InvalidFrame('invalid_payload', recover(command)) from None


def recover(command):
    if (isinstance(command, dict) and isinstance(command.get('command_id'), str)
        and command['command_id'] and type(command.get('sequence')) is int
        and command['sequence'] > 0):
        return command
    return None


def encode(message):
    return (json.dumps(message, separators=(',', ':'), allow_nan=False) + '\n').encode()
