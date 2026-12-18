import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import Mod, normalize_mod_name


def test_normalize_mod_name_nfkc_case_and_whitespace():
    assert normalize_mod_name("  ＪＥＩ\t  Плюс  ") == "jei плюс"
    assert normalize_mod_name("Ёжик") == "ёжик"
    with pytest.raises(ValidationError):
        normalize_mod_name(" \t ")


@pytest.mark.django_db
def test_create_mod_stores_normalized_name():
    mod = Mod.objects.create(canonical_name="  JourneyMap  ")
    mod.refresh_from_db()

    assert mod.canonical_name == "journeymap"
    assert str(mod) == "journeymap"
    assert mod.created_at is not None
    assert mod.updated_at is not None


@pytest.mark.django_db
def test_duplicate_normalized_name_rejected_by_validation_and_db():
    Mod.objects.create(canonical_name="JEI")

    duplicate = Mod(canonical_name="  jei  ")
    with pytest.raises(ValidationError):
        duplicate.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        Mod.objects.create(canonical_name="  Jei  ")

    assert Mod.objects.count() == 1


@pytest.mark.django_db
def test_blank_name_rejected_by_validation_save_and_db():
    with pytest.raises(ValidationError):
        Mod(canonical_name="   ").full_clean()
    with pytest.raises(ValidationError):
        Mod.objects.create(canonical_name="   ")
    mod = Mod.objects.create(canonical_name="Sodium")
    with pytest.raises(IntegrityError), transaction.atomic():
        Mod.objects.filter(pk=mod.pk).update(canonical_name="")
    assert Mod.objects.get(pk=mod.pk).canonical_name == "sodium"


@pytest.mark.django_db
def test_search_by_name_finds_expected_mod():
    sodium = Mod.objects.create(canonical_name="Sodium")
    Mod.objects.create(canonical_name="Железные сундуки")
    Mod.objects.create(canonical_name="JourneyMap")

    assert list(Mod.objects.search_by_name("  ＳＯＤＩＵＭ ")) == [sodium]
    assert list(Mod.objects.search_by_name("сундук")) == [
        Mod.objects.get(canonical_name="железные сундуки")
    ]
    assert list(Mod.objects.search_by_name("")) == []
    assert list(Mod.objects.search_by_name("   ")) == []
    assert list(Mod.objects.search_by_name("отсутствует")) == []
