from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.catalog.models import Server, WipeEvent


def make_server(slug="wipe-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )


@pytest.mark.django_db
def test_unknown_wipe_has_no_invented_dates():
    server = make_server()

    event = WipeEvent.objects.create(server=server, wipe_type="", source_ref="")

    event.refresh_from_db()
    assert event.status == WipeEvent.Status.UNKNOWN
    assert event.wipe_type is None
    assert event.source_ref is None
    assert event.occurred_at is None
    assert event.announced_for is None
    assert event.note == ""
    assert list(server.wipe_events.all()) == [event]


@pytest.mark.django_db
def test_occurred_and_announced_events_keep_history_order():
    server = make_server()
    now = timezone.now()
    unknown = WipeEvent.objects.create(server=server)
    announced = WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.ANNOUNCED,
        announced_for=now + timedelta(days=3),
    )
    occurred = WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=now - timedelta(days=5),
        announced_for=now - timedelta(days=10),
        wipe_type="map",
        source_ref="https://example.org/wipe",
        note="Подтверждено администрацией.",
    )

    occurred.refresh_from_db()
    announced.refresh_from_db()
    assert occurred.status == WipeEvent.Status.OCCURRED
    assert occurred.occurred_at is not None
    assert occurred.announced_for is not None
    assert announced.occurred_at is None
    assert announced.announced_for is not None
    assert list(server.wipe_events.all()) == [occurred, announced, unknown]


@pytest.mark.django_db
def test_occurred_requires_occurred_at():
    server = make_server()
    event = WipeEvent(server=server, status=WipeEvent.Status.OCCURRED)

    with pytest.raises(ValidationError, match="дату"):
        event.full_clean()
    with pytest.raises(ValidationError, match="дату"):
        event.save()
    assert not WipeEvent.objects.exists()


@pytest.mark.django_db
def test_announced_requires_announced_for_and_no_occurred_at():
    server = make_server()
    missing = WipeEvent(server=server, status=WipeEvent.Status.ANNOUNCED)
    contradictory = WipeEvent(
        server=server,
        status=WipeEvent.Status.ANNOUNCED,
        announced_for=timezone.now() + timedelta(days=1),
        occurred_at=timezone.now(),
    )

    with pytest.raises(ValidationError, match="анонса"):
        missing.full_clean()
    with pytest.raises(ValidationError, match="анонса"):
        missing.save()
    with pytest.raises(ValidationError, match="даты проведения"):
        contradictory.full_clean()
    with pytest.raises(ValidationError, match="даты проведения"):
        contradictory.save()
    assert not WipeEvent.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("occurred_at", timezone.now()),
        ("announced_for", timezone.now() + timedelta(days=1)),
    ],
)
def test_unknown_rejects_any_date(field, value):
    server = make_server()
    event = WipeEvent(server=server, status=WipeEvent.Status.UNKNOWN, **{field: value})

    with pytest.raises(ValidationError, match="не должно быть дат"):
        event.full_clean()
    with pytest.raises(ValidationError, match="не должно быть дат"):
        event.save()
    assert not WipeEvent.objects.exists()


@pytest.mark.django_db
def test_status_validation_and_db_constraints_reject_inconsistent_rows():
    server = make_server()
    event = WipeEvent(server=server, status="planned")
    with pytest.raises(ValidationError):
        event.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        WipeEvent.objects.create(server=server, status="planned")

    valid = WipeEvent.objects.create(server=server)
    with pytest.raises(IntegrityError), transaction.atomic():
        WipeEvent.objects.filter(pk=valid.pk).update(status=WipeEvent.Status.OCCURRED)
    with pytest.raises(IntegrityError), transaction.atomic():
        WipeEvent.objects.filter(pk=valid.pk).update(occurred_at=timezone.now())
    with pytest.raises(IntegrityError), transaction.atomic():
        WipeEvent.objects.filter(pk=valid.pk).update(status=WipeEvent.Status.ANNOUNCED)
    assert WipeEvent.objects.filter(pk=valid.pk, status="unknown").exists()
