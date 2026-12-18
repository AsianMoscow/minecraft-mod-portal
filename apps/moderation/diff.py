"""Детерминированное сравнение «было/стало» для предложений модерации.

Модуль не обращается к БД и сетевым ресурсам: на вход подаются JSON-совместимые
снимки полей, на выходе — кортеж типизированных изменений, совместимых с
``FieldDiff``. Скаляры сравниваются после нормализации, даты — в UTC, списки
модов — как множества с учётом версий.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

ADD = "add"
REMOVE = "remove"
REPLACE = "replace"
CHANGE_TYPES = frozenset({ADD, REMOVE, REPLACE})
MOD_LIST_KIND = "mods"
DATE_KIND = "date"
SCALAR_KIND = "scalar"
SUPPORTED_KINDS = frozenset({SCALAR_KIND, DATE_KIND, MOD_LIST_KIND})


@dataclass(frozen=True, slots=True)
class DiffEntry:
    """Одно типизированное изменение поля."""

    field_path: str
    change_type: str
    before_value: Any = None
    after_value: Any = None

    def __post_init__(self) -> None:
        if self.change_type not in CHANGE_TYPES:
            raise ValueError(f"Неизвестный тип изменения: {self.change_type!r}")
        if self.change_type == ADD and (self.before_value is not None or self.after_value is None):
            raise ValueError("add требует before_value=None и заданный after_value.")
        if self.change_type == REMOVE and (
            self.before_value is None or self.after_value is not None
        ):
            raise ValueError("remove требует заданный before_value и after_value=None.")
        if self.change_type == REPLACE and (
            self.before_value is None or self.after_value is None
        ):
            raise ValueError("replace требует оба значения.")


@dataclass(frozen=True, slots=True)
class NormalizedMod:
    """Мод в каноническом виде: нормализованное имя и необязательная версия."""

    name: str
    version: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {"name": self.name, "version": self.version}


def _normalize_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def normalize_mod_name(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Имя мода должно быть строкой.")
    normalized = _normalize_text(value)
    if not normalized:
        raise ValueError("Имя мода не может быть пустым.")
    return normalized


def _normalize_version(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Версия мода должна быть строкой или None.")
    normalized = unicodedata.normalize("NFKC", value).strip()
    normalized = " ".join(normalized.split())
    return normalized or None


def normalize_mod_item(item: Any) -> NormalizedMod:
    """Принять строку, mapping ``{name, version?}`` или пару ``(name, version)``."""
    if isinstance(item, str):
        return NormalizedMod(name=normalize_mod_name(item))
    if isinstance(item, Mapping):
        unknown = set(item) - {"name", "version"}
        if unknown or "name" not in item:
            raise ValueError("Мод должен содержать name и необязательную version.")
        return NormalizedMod(
            name=normalize_mod_name(item["name"]),
            version=_normalize_version(item.get("version")),
        )
    if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
        return NormalizedMod(
            name=normalize_mod_name(item[0]),
            version=_normalize_version(item[1]),
        )
    raise ValueError("Мод должен быть строкой, парой или объектом name/version.")


def normalize_mod_list(value: Any) -> dict[str, NormalizedMod]:
    """Нормализовать список модов в словарь по имени; порядок не важен."""
    if value is None:
        return {}
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise ValueError("Список модов должен быть перечислением.")
    result: dict[str, NormalizedMod] = {}
    for raw_item in value:
        item = normalize_mod_item(raw_item)
        existing = result.get(item.name)
        if existing is not None and existing.version != item.version:
            raise ValueError(
                f"Противоречивые версии мода {item.name!r}: "
                f"{existing.version!r} и {item.version!r}."
            )
        result[item.name] = item
    return result


def normalize_date(value: Any) -> str | None:
    """Нормализовать необязательную дату: date → ISO, aware datetime → UTC ISO."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Дата-время должна быть timezone-aware.")
        return value.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if "T" in raw or " " in raw:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError("Строка даты-времени должна содержать часовой пояс.")
            return parsed.astimezone(UTC).isoformat()
        return date.fromisoformat(raw).isoformat()
    raise ValueError("Некорректное значение даты.")


def _normalize_scalar(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Mapping):
        normalized = {}
        for key in sorted(value, key=lambda item: str(item)):
            if not isinstance(key, str):
                raise ValueError("Ключ скалярного объекта должен быть строкой.")
            normalized[key] = _normalize_scalar(value[key])
        return normalized
    if isinstance(value, (list, tuple)):
        return [_normalize_scalar(item) for item in value]
    raise ValueError(f"Неподдерживаемый тип значения: {type(value).__name__}.")


def _diff_scalar(field_path: str, before: Any, after: Any) -> DiffEntry | None:
    normalized_before = _normalize_scalar(before)
    normalized_after = _normalize_scalar(after)
    if normalized_before == normalized_after:
        return None
    if normalized_before is None:
        return DiffEntry(field_path, ADD, None, normalized_after)
    if normalized_after is None:
        return DiffEntry(field_path, REMOVE, normalized_before, None)
    return DiffEntry(field_path, REPLACE, normalized_before, normalized_after)


def _diff_date(field_path: str, before: Any, after: Any) -> DiffEntry | None:
    normalized_before = normalize_date(before)
    normalized_after = normalize_date(after)
    if normalized_before == normalized_after:
        return None
    if normalized_before is None:
        return DiffEntry(field_path, ADD, None, normalized_after)
    if normalized_after is None:
        return DiffEntry(field_path, REMOVE, normalized_before, None)
    return DiffEntry(field_path, REPLACE, normalized_before, normalized_after)


def _diff_mods(field_path: str, before: Any, after: Any) -> tuple[DiffEntry, ...]:
    old_mods = normalize_mod_list(before)
    new_mods = normalize_mod_list(after)
    entries: list[DiffEntry] = []
    for name in sorted(set(old_mods) | set(new_mods)):
        old = old_mods.get(name)
        new = new_mods.get(name)
        if old is None:
            entries.append(DiffEntry(field_path, ADD, None, new.as_dict()))
        elif new is None:
            entries.append(DiffEntry(field_path, REMOVE, old.as_dict(), None))
        elif old.version != new.version:
            entries.append(DiffEntry(field_path, REPLACE, old.as_dict(), new.as_dict()))
    return tuple(entries)


def infer_kind(field_path: str, before: Any, after: Any) -> str:
    """Определить тип сравнения: mods для списка модов, date для дат, иначе scalar."""
    normalized_path = field_path.strip().casefold()
    if normalized_path in {"mods.list", "mods", "mod_list"} or normalized_path.endswith(".mods"):
        return MOD_LIST_KIND
    if (
        normalized_path.startswith("wipe.")
        or "date" in normalized_path
        or "at" == normalized_path.rsplit(".", 1)[-1]
        or isinstance(before, (date, datetime))
        or isinstance(after, (date, datetime))
    ):
        return DATE_KIND
    return SCALAR_KIND


def diff_field(
    field_path: str,
    before: Any,
    after: Any,
    *,
    kind: str | None = None,
) -> tuple[DiffEntry, ...]:
    """Сравнить одно поле и вернуть кортеж изменений в детерминированном порядке."""
    if not isinstance(field_path, str) or not field_path.strip():
        raise ValueError("Путь поля не может быть пустым.")
    path = field_path.strip()
    selected_kind = kind or infer_kind(path, before, after)
    if selected_kind not in SUPPORTED_KINDS:
        raise ValueError(f"Неподдерживаемый тип сравнения: {selected_kind!r}")
    if selected_kind == MOD_LIST_KIND:
        return _diff_mods(path, before, after)
    if selected_kind == DATE_KIND:
        entry = _diff_date(path, before, after)
    else:
        entry = _diff_scalar(path, before, after)
    return () if entry is None else (entry,)


def compute_field_diffs(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    field_kinds: Mapping[str, str] | None = None,
) -> tuple[DiffEntry, ...]:
    """Сравнить снимки полей; результат не зависит от порядка ключей и списков модов."""
    if not isinstance(before, Mapping) or not isinstance(after, Mapping):
        raise ValueError("Снимки полей должны быть mapping.")
    kinds = field_kinds or {}
    entries: list[DiffEntry] = []
    for field_path in sorted(set(before) | set(after)):
        if not isinstance(field_path, str):
            raise ValueError("Имена полей должны быть строками.")
        entries.extend(
            diff_field(
                field_path,
                before.get(field_path),
                after.get(field_path),
                kind=kinds.get(field_path),
            )
        )
    return tuple(entries)
