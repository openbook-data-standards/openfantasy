"""Normalisation of Yahoo's JSON into plain dictionaries.

Yahoo's Fantasy JSON is a list-of-singletons soup: an entity is often an array of
objects that must be merged, and collections are objects keyed ``"0"``, ``"1"`` …
with a sibling ``"count"``. These helpers turn that into ordinary dicts/lists.

They are intentionally tolerant: :func:`collect` finds every object carrying a
given key at any depth, so a small change in Yahoo's nesting does not break the
provider. Callers should still keep the raw payload for debugging.
"""

from __future__ import annotations

from typing import Any, Iterable, Iterator, Mapping, Optional


def dig(node: Any, *keys: str, default: Any = None) -> Any:
    current = node
    for key in keys:
        if isinstance(current, Mapping) and key in current:
            current = current[key]
        else:
            return default
    return current


def merge(node: Any) -> dict[str, Any]:
    """Merge a list-of-dicts (at any depth) into one dict, dropping ``count``."""
    result: dict[str, Any] = {}
    _merge_into(node, result)
    result.pop("count", None)
    return result


def _merge_into(node: Any, into: dict[str, Any]) -> None:
    if isinstance(node, (list, tuple)):
        for item in node:
            _merge_into(item, into)
    elif isinstance(node, Mapping):
        for key, value in node.items():
            if key == "count":
                continue
            if (
                key in into
                and isinstance(into[key], Mapping)
                and isinstance(value, Mapping)
            ):
                merged = dict(into[key])
                merged.update(value)
                into[key] = merged
            else:
                into[key] = value


def collection(node: Any) -> list[Any]:
    """Turn a Yahoo collection (``{"0": ..., "1": ..., "count": n}``) into a list."""
    if node is None:
        return []
    if isinstance(node, list):
        return list(node)
    if not isinstance(node, Mapping):
        return [node]
    count = node.get("count")
    if isinstance(count, int):
        return [node[str(i)] for i in range(count) if str(i) in node]
    numeric = sorted((int(k), v) for k, v in node.items() if k.isdigit())
    if numeric:
        return [value for _, value in numeric]
    return [node]


def collect(node: Any, key: str) -> list[dict[str, Any]]:
    """Every merged object that contains ``key``, deduplicated by that key's value.

    Handles both ``{"league_key": "..."}`` sitting directly in an object and
    sitting inside a mergeable list.
    """
    found: dict[Any, dict[str, Any]] = {}

    def record(candidate: Mapping[str, Any]) -> None:
        identifier = candidate.get(key)
        if identifier is None:
            return
        if identifier not in found:
            found[identifier] = dict(candidate)

    def walk(current: Any) -> None:
        if isinstance(current, Mapping):
            if key in current:
                record(current)
            for value in current.values():
                walk(value)
        elif isinstance(current, (list, tuple)):
            merged = merge(current)
            if key in merged:
                record(merged)
            for value in current:
                walk(value)

    walk(node)
    return list(found.values())


def iter_named(node: Any, container_key: str) -> Iterator[dict[str, Any]]:
    """Yield merged objects from each ``node[container_key][i]`` entry."""
    container = dig(node, container_key)
    for entry in collection(container):
        if isinstance(entry, Mapping):
            yield merge(entry)
        elif isinstance(entry, list):
            yield merge(entry)


def text(value: Any) -> Optional[str]:
    """Coerce Yahoo's string-or-int scalars to clean text."""
    if value is None:
        return None
    if isinstance(value, Mapping):
        for key in ("full", "name", "value"):
            if key in value:
                return text(value[key])
        return None
    return str(value).strip()


def numbers(values: Iterable[Any]) -> list[int]:
    out: list[int] = []
    for value in values:
        try:
            out.append(int(value))
        except (TypeError, ValueError):
            continue
    return out


def first(node: Any, key: str, default: Any = None) -> Any:
    """Depth-first first scalar value for ``key`` anywhere in the tree."""
    if isinstance(node, Mapping):
        if key in node and not isinstance(node[key], (Mapping, list, tuple)):
            return node[key]
        for value in node.values():
            found = first(value, key)
            if found is not None:
                return found
    elif isinstance(node, (list, tuple)):
        for value in node:
            found = first(value, key)
            if found is not None:
                return found
    return default
