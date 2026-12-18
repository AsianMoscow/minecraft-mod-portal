from datetime import UTC, datetime, timedelta

import pytest
from django.core.exceptions import ValidationError

from apps.audit.models import AuditEvent
from apps.audit.reader import (
    AuditFilters,
    AuditReader,
    NotFound,
    get_event,
    query_events,
)
from apps.audit.recorder import AuditRecorder


def make_event(
    verb="server.updated.v1",
    *,
    actor_id=1,
    target_type="server",
    target_id="1",
    created_at=None,
):
    event_id = AuditRecorder.record_event(
        actor_id,
        verb,
        target_type,
        target_id,
        f"req-{verb}-{actor_id}",
        metadata_safe={"field": "name"},
    )
    if created_at is not None:
        AuditEvent.objects.filter(pk=event_id).update(created_at=created_at)
    return AuditEvent.objects.get(pk=event_id)


@pytest.mark.django_db
def test_query_events_filters_and_ordering():
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    first = make_event(created_at=now - timedelta(hours=2))
    second = make_event(
        verb="moderation.decision.v1",
        actor_id=2,
        target_type="proposal",
        target_id="7",
        created_at=now - timedelta(hours=1),
    )

    page = query_events(AuditFilters(), page=1, page_size=10)
    assert [item.id for item in page.items] == [second.id, first.id]
    assert page.total == 2

    filtered = query_events(AuditFilters(verb="server.updated.v1"))
    assert [item.id for item in filtered.items] == [first.id]
    assert filtered.items[0].metadata == {"field": "name"}

    by_target = query_events(
        AuditFilters(target_type="proposal", target_id="7", actor_id=2)
    )
    assert [item.id for item in by_target.items] == [second.id]

    ranged = query_events(
        AuditFilters(
            date_from=now - timedelta(hours=1, minutes=30),
            date_to=now,
        )
    )
    assert [item.id for item in ranged.items] == [second.id]


@pytest.mark.django_db
def test_query_events_pagination():
    base = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    for index in range(25):
        make_event(verb=f"verb.{index}", created_at=base + timedelta(minutes=index))

    first = query_events(AuditFilters(), page=1, page_size=10)
    second = query_events(AuditFilters(), page=2, page_size=10)
    third = query_events(AuditFilters(), page=3, page_size=10)

    assert first.total == 25 and first.total_pages == 3
    assert len(first.items) == 10 and first.has_next and not first.has_previous
    assert len(second.items) == 10 and second.has_previous and second.has_next
    assert len(third.items) == 5 and third.has_previous and not third.has_next


@pytest.mark.django_db
@pytest.mark.parametrize(
    "filters",
    [
        AuditFilters(actor_id=0),
        AuditFilters(date_from="not-a-date"),
        AuditFilters(
            date_from=datetime(2026, 12, 18, tzinfo=UTC),
            date_to=datetime(2026, 12, 17, tzinfo=UTC),
        ),
        AuditFilters(date_from="2026-13-99"),
    ],
)
def test_query_events_rejects_invalid_filters(filters):
    with pytest.raises(ValidationError):
        query_events(filters)


@pytest.mark.django_db
@pytest.mark.parametrize("page", [0, -1, "x"])
def test_query_events_rejects_invalid_page(page):
    with pytest.raises(ValidationError):
        query_events(AuditFilters(), page=page)


@pytest.mark.django_db
def test_get_event_and_not_found():
    event = make_event()
    info = get_event(event.pk)
    assert info.id == event.pk
    assert info.actor_type == "user"
    assert info.actor_id == 1
    with pytest.raises(NotFound):
        get_event(999999)


def test_reader_namespace_contract():
    assert AuditReader.version == "v1"
    assert AuditReader.query_events is query_events
    assert AuditReader.get_event is get_event
