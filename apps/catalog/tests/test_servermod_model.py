import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import Mod, Modpack, Server, ServerMod


def make_server(slug="servermod-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )


def make_pack(server, name="Сборка"):
    return Modpack.objects.create(server=server, name=name, loader="Fabric")


def make_mod(name="Sodium"):
    return Mod.objects.create(canonical_name=name)


@pytest.mark.django_db
def test_create_servermod_with_and_without_modpack():
    server = make_server()
    pack = make_pack(server)
    mod = make_mod()

    without_pack = ServerMod.objects.create(server=server, mod=mod)
    with_pack = ServerMod.objects.create(
        server=server,
        modpack=pack,
        mod=mod,
        mod_version="0.6.5",
    )

    without_pack.refresh_from_db()
    with_pack.refresh_from_db()
    assert without_pack.modpack is None
    assert without_pack.mod_version is None
    assert without_pack.verified_at is None
    assert with_pack.modpack == pack
    assert with_pack.mod_version == "0.6.5"
    assert set(server.server_mods.all()) == {without_pack, with_pack}
    assert list(pack.server_mods.all()) == [with_pack]
    assert set(mod.server_mods.all()) == {without_pack, with_pack}


@pytest.mark.django_db
def test_blank_mod_version_is_stored_as_unknown():
    server = make_server()
    mod = make_mod()

    link = ServerMod.objects.create(server=server, mod=mod, mod_version="")

    link.refresh_from_db()
    assert link.mod_version is None


@pytest.mark.django_db
def test_duplicate_assignment_rejected_with_and_without_modpack():
    server = make_server()
    pack = make_pack(server)
    mod = make_mod()
    ServerMod.objects.create(server=server, mod=mod)
    ServerMod.objects.create(server=server, modpack=pack, mod=mod)

    without_pack = ServerMod(server=server, mod=mod)
    with pytest.raises(ValidationError):
        without_pack.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        ServerMod.objects.create(server=server, mod=mod)

    with_pack = ServerMod(server=server, modpack=pack, mod=mod)
    with pytest.raises(ValidationError):
        with_pack.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        ServerMod.objects.create(server=server, modpack=pack, mod=mod)

    assert ServerMod.objects.count() == 2


@pytest.mark.django_db
def test_same_mod_allowed_in_other_modpack_or_server():
    first = make_server("first")
    second = make_server("second")
    mod = make_mod()
    first_pack = make_pack(first, "Первая")
    second_pack = make_pack(first, "Вторая")
    foreign_pack = make_pack(second, "Чужая")

    ServerMod.objects.create(server=first, modpack=first_pack, mod=mod)
    ServerMod.objects.create(server=first, modpack=second_pack, mod=mod)
    ServerMod.objects.create(server=first, mod=mod)
    ServerMod.objects.create(server=second, modpack=foreign_pack, mod=mod)

    assert ServerMod.objects.count() == 4


@pytest.mark.django_db
def test_modpack_of_another_server_rejected_by_validation_and_save():
    first = make_server("first")
    second = make_server("second")
    foreign_pack = make_pack(second, "Чужая")
    mod = make_mod()

    link = ServerMod(server=first, modpack=foreign_pack, mod=mod)
    with pytest.raises(ValidationError, match="тому же серверу"):
        link.full_clean()
    with pytest.raises(ValidationError, match="тому же серверу"):
        link.save()
    assert not ServerMod.objects.exists()


@pytest.mark.django_db
def test_deleting_assignment_keeps_mod_and_modpack():
    server = make_server()
    pack = make_pack(server)
    mod = make_mod()
    link = ServerMod.objects.create(server=server, modpack=pack, mod=mod)

    link.delete()

    assert not ServerMod.objects.exists()
    assert Mod.objects.filter(pk=mod.pk).exists()
    assert Modpack.objects.filter(pk=pack.pk).exists()
    assert Server.objects.filter(pk=server.pk).exists()
