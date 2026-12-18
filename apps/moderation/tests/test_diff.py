from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from apps.moderation.diff import (
    ADD,
    REMOVE,
    REPLACE,
    DiffEntry,
    compute_field_diffs,
    diff_field,
    normalize_mod_list,
)


def test_scalar_add_remove_replace_and_unchanged():
    assert diff_field("modpack.loader", None, "Fabric") == (
        DiffEntry("modpack.loader", ADD, None, "Fabric"),
    )
    assert diff_field("modpack.loader", "Fabric", None) == (
        DiffEntry("modpack.loader", REMOVE, "Fabric", None),
    )
    assert diff_field("modpack.loader", "Fabric", "Forge") == (
        DiffEntry("modpack.loader", REPLACE, "Fabric", "Forge"),
    )
    assert diff_field("modpack.loader", "Fabric", "Fabric") == ()
    assert diff_field("description", None, None) == ()
    assert diff_field("empty", "", None) == (
        DiffEntry("empty", REMOVE, "", None),
    )


def test_compute_field_diffs_is_independent_of_snapshot_key_order():
    before = {"wipe.last": None, "mods.list": ["Mekanism"], "name": "Old"}
    after = {"name": "New", "wipe.last": "2026-12-16", "mods.list": ["Mekanism"]}
    entries = compute_field_diffs(before, after)
    assert [entry.field_path for entry in entries] == ["name", "wipe.last"]
    assert entries[0] == DiffEntry("name", REPLACE, "Old", "New")
    assert entries[1] == DiffEntry("wipe.last", ADD, None, "2026-12-16")


def test_nullable_dates_add_remove_and_same_instant():
    assert diff_field("wipe.last", None, date(2026, 12, 16)) == (
        DiffEntry("wipe.last", ADD, None, "2026-12-16"),
    )
    assert diff_field("wipe.last", date(2026, 12, 16), None) == (
        DiffEntry("wipe.last", REMOVE, "2026-12-16", None),
    )
    assert diff_field("wipe.last", None, "") == ()
    plus = datetime(2026, 12, 16, 15, 0, tzinfo=timezone(timedelta(hours=3)))
    utc = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    assert diff_field("wipe.occurred_at", plus, utc) == ()
    assert diff_field("wipe.occurred_at", "2026-12-16T15:00:00+03:00", utc) == ()
    assert diff_field("wipe.occurred_at", utc, utc + timedelta(seconds=1)) == (
        DiffEntry(
            "wipe.occurred_at",
            REPLACE,
            "2026-12-16T12:00:00+00:00",
            "2026-12-16T12:00:01+00:00",
        ),
    )


def test_naive_datetime_and_invalid_date_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        diff_field("wipe.last", datetime(2026, 12, 16, 12, 0), None)
    with pytest.raises(ValueError, match="часовой пояс"):
        diff_field("wipe.last", "2026-12-16T12:00:00", None)
    with pytest.raises(ValueError):
        diff_field("wipe.last", "not-a-date", None)


def test_mods_order_and_unicode_case_whitespace_are_independent():
    before = ["  Thermal Expansion ", "Ｍｅｋａｎｉｓｍ", "Fabric  API"]
    after = ["fabric api", "mekanism", "thermal   expansion"]
    assert diff_field("mods.list", before, after) == ()


def test_mods_add_remove_version_replace_and_deterministic_order():
    before = [
        {"name": "Thermal Expansion", "version": "1.0"},
        {"name": "Mekanism", "version": None},
    ]
    after = [
        {"name": "Mekanism", "version": "10.4"},
        {"name": "JEI", "version": "15.2"},
    ]
    entries = diff_field("mods.list", before, after)
    assert entries == (
        DiffEntry("mods.list", ADD, None, {"name": "jei", "version": "15.2"}),
        DiffEntry(
            "mods.list",
            REPLACE,
            {"name": "mekanism", "version": None},
            {"name": "mekanism", "version": "10.4"},
        ),
        DiffEntry(
            "mods.list",
            REMOVE,
            {"name": "thermal expansion", "version": "1.0"},
            None,
        ),
    )
    reordered_before = list(reversed(before))
    reordered_after = list(reversed(after))
    assert diff_field("mods.list", reordered_before, reordered_after) == entries


def test_mods_duplicates_same_version_dedup_and_conflicting_versions_rejected():
    assert normalize_mod_list(
        ["Mekanism", {"name": "mekanism", "version": None}]
    ) == normalize_mod_list(["mekanism"])
    with pytest.raises(ValueError, match="Противоречивые версии"):
        normalize_mod_list(
            [{"name": "Mekanism", "version": "1"}, {"name": "mekanism", "version": "2"}]
        )


def test_invalid_inputs_rejected():
    with pytest.raises(ValueError, match="Путь поля"):
        diff_field("  ", "a", "b")
    with pytest.raises(ValueError, match="тип сравнения"):
        diff_field("name", "a", "b", kind="unknown")
    with pytest.raises(ValueError, match="mapping"):
        compute_field_diffs([], {})
    with pytest.raises(ValueError, match="перечислением"):
        diff_field("mods.list", "Mekanism", [])
    with pytest.raises(ValueError, match="name"):
        diff_field("mods.list", [{"version": "1"}], [])
    with pytest.raises(ValueError):
        DiffEntry("mods.list", ADD, "old", "new")
