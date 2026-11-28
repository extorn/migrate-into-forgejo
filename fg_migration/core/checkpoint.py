"""Persist the item where migration steps stop."""
from .json_cache import JsonCache
from fg_migration.utils import fg_print


class Checkpoint:
    def __init__(self, cache: JsonCache | None, step: str, from_start: bool = False):
        self.cache = cache
        self.step = step
        self.from_start = from_start
        self.key = f"checkpoint/{step}"

    def resume_index(self, keys: list[str]) -> int:
        if self.cache is None or self.from_start:
            if self.cache is not None and self.from_start:
                self.cache.delete(self.key)
            return 0
        payload = self.cache.get(self.key)
        if payload is None:
            return 0
        key = payload.get("key")
        if key not in keys:
            label = payload.get("label") or key
            fg_print.warning(
                f"The {self.step} step stopped at {label}, but that item is "
                "no longer in the list. Restarting from the beginning; use "
                "--from-start to intentionally repeat all items."
            )
            return 0
        index = keys.index(key)
        label = payload.get("label") or key
        fg_print.warning(
            f"Resuming the {self.step} step at {index + 1}/{len(keys)} "
            f"({label}), where the last run stopped. Skipping the {index} "
            "earlier items; use --from-start to process them again."
        )
        return index

    def mark(self, key: str, label: str | None = None) -> None:
        if self.cache is not None:
            self.cache.put(self.key, {"key": key, "label": label or key})

    def finish(self) -> None:
        if self.cache is not None:
            self.cache.delete(self.key)
