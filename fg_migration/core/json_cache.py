"""Small JSON cache for source listings and migration checkpoints."""
import dataclasses
import hashlib
import json
import os
import sys
import time
import types
import typing


class JsonCache:
    def __init__(
        self,
        cache_dir: str,
        identity: str,
        max_age_hours: float = 24,
        refresh: bool = False,
    ):
        self.cache_dir = cache_dir
        self.identity = identity
        self.max_age_seconds = max_age_hours * 3600
        self.refresh = refresh
        os.makedirs(cache_dir, exist_ok=True)

    def path(self, key: str) -> str:
        safe_key = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return os.path.join(self.cache_dir, f"{safe_key}.json")

    def get(self, key: str):
        if self.refresh:
            return None
        path = self.path(key)
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if payload.get("identity") != self.identity:
                return None
            if time.time() - payload["saved_at"] > self.max_age_seconds:
                return None
            return payload["value"]
        except (OSError, json.JSONDecodeError, KeyError, TypeError):
            return None

    def put(self, key: str, value) -> None:
        path = self.path(key)
        payload = {
            "identity": self.identity,
            "saved_at": time.time(),
            "value": dataclass_to_dict(value),
        }
        temporary = f"{path}.tmp"
        try:
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
            os.replace(temporary, path)
        except (OSError, TypeError, ValueError):
            if os.path.exists(temporary):
                os.remove(temporary)

    def delete(self, key: str) -> None:
        path = self.path(key)
        if os.path.exists(path):
            os.remove(path)


def dataclass_to_dict(value):
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    if isinstance(value, list):
        return [dataclass_to_dict(item) for item in value]
    if isinstance(value, dict):
        return {key: dataclass_to_dict(item) for key, item in value.items()}
    return value


def dataclass_from_dict(value, cls):
    if value is None:
        return None
    if dataclasses.is_dataclass(cls):
        try:
            resolved_types = typing.get_type_hints(
                cls,
                globalns=vars(sys.modules[cls.__module__]),
                localns=None,
            )
        except (NameError, TypeError):
            resolved_types = {}
        return cls(**{
            field.name: _decode_field(
                value.get(field.name),
                resolved_types.get(field.name, field.type),
            )
            for field in dataclasses.fields(cls)
        })
    return value


def _decode_field(value, field_type):
    if value is None:
        return None
    origin = typing.get_origin(field_type)
    args = typing.get_args(field_type)

    if origin in (list, typing.List) and isinstance(value, list):
        item_type = args[0] if args else type(value[0]) if value else object
        return [_decode_field(item, item_type) for item in value]
    if origin in (dict, typing.Dict) and isinstance(value, dict):
        key_type = args[0] if len(args) > 0 else str
        value_type = args[1] if len(args) > 1 else object
        return {
            _decode_field(key, key_type): _decode_field(item, value_type)
            for key, item in value.items()
        }
    if isinstance(field_type, types.UnionType):
        non_none = [item for item in args if item is not type(None)]
        if non_none:
            return _decode_field(value, non_none[0])
    if dataclasses.is_dataclass(field_type):
        return dataclass_from_dict(value, field_type)
    return value
