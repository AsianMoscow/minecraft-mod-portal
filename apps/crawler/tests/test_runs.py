from datetime import UTC, datetime, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import Server
from apps.crawler.models import CrawlRun, CrawlSource
from apps.crawler.queue import (
    SourceNotEligible,
    enqueue_crawl,
    process_crawl_run,
)
from apps.crawler.tasks import process_crawl_run_task


def make_source(slug="crawl-run-server", **kwargs):
    server = Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )
    defaults = {
        "server": server,
        "url": "https://example.com/news",
        "is_approved": True,
        "enabled": True,
    }
    defaults.update(kwargs)
    return CrawlSource.objects.create(**defaults)


@pytest.mark.django_db
def test_create_queued_run_defaults():
    source = make_source()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    run = CrawlRun.objects.create(source=source, started_at=now)
    run.refresh_from_db()

    assert run.outcome == CrawlRun.Outcome.QUEUED
    assert run.started_at == now
    assert run.completed_at is None
    assert run.pages_count == 0
    assert run.bytes_count == 0
    assert run.error_code == ""
    assert run.extractor_version == ""
    assert str(run) == f"{source.pk}: queued ({run.pk})"


@pytest.mark.django_db
def test_duplicate_active_run_constraint_rejected():
    source = make_source()
    CrawlRun.objects.create(source=source, outcome=CrawlRun.Outcome.QUEUED)
    with pytest.raises(IntegrityError), transaction.atomic():
        CrawlRun.objects.create(source=source, outcome=CrawlRun.Outcome.RUNNING)


@pytest.mark.django_db
def test_new_active_run_allowed_after_terminal():
    source = make_source()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    finished = CrawlRun.objects.create(
        source=source,
        outcome=CrawlRun.Outcome.SUCCEEDED,
        completed_at=now + timedelta(minutes=1),
    )
    active = CrawlRun.objects.create(source=source, outcome=CrawlRun.Outcome.QUEUED)
    assert finished.pk != active.pk
    assert CrawlRun.objects.filter(source=source).count() == 2


@pytest.mark.django_db
def test_different_sources_can_have_active_runs():
    first = make_source("first")
    second = make_source("second", url="https://example.com/other")
    CrawlRun.objects.create(source=first, outcome=CrawlRun.Outcome.QUEUED)
    CrawlRun.objects.create(source=second, outcome=CrawlRun.Outcome.QUEUED)
    assert CrawlRun.objects.filter(outcome=CrawlRun.Outcome.QUEUED).count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize(
    "outcome,completed_at",
    [
        ("queued", datetime(2026, 12, 17, tzinfo=UTC)),
        ("running", datetime(2026, 12, 17, tzinfo=UTC)),
        ("succeeded", None),
        ("failed", None),
        ("blocked", None),
        ("unknown", None),
    ],
)
def test_run_clean_rejects_inconsistent_state(outcome, completed_at):
    source = make_source()
    run = CrawlRun(source=source, outcome=outcome, completed_at=completed_at)
    with pytest.raises(ValidationError):
        run.full_clean()


@pytest.mark.django_db
def test_terminal_completed_at_check_constraint():
    source = make_source()
    with pytest.raises(IntegrityError), transaction.atomic():
        CrawlRun.objects.create(source=source, outcome=CrawlRun.Outcome.FAILED)


@pytest.mark.django_db
def test_enqueue_creates_one_active_run_and_deduplicates():
    source = make_source()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    enqueued = []

    run, created = enqueue_crawl(source.pk, now=now, enqueue=enqueued.append)
    duplicate, duplicate_created = enqueue_crawl(
        source.pk, now=now + timedelta(seconds=10), enqueue=enqueued.append
    )

    assert created is True
    assert duplicate_created is False
    assert duplicate.pk == run.pk
    assert enqueued == [run.pk]
    assert CrawlRun.objects.filter(source=source).count() == 1
    assert run.started_at == now


@pytest.mark.django_db
def test_enqueue_allowed_again_after_run_finished():
    source = make_source()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    first, _ = enqueue_crawl(source.pk, now=now, enqueue=lambda pk: None)
    process_crawl_run(
        first.pk,
        now=now + timedelta(minutes=1),
        runner=lambda run: {"pages_count": 1, "bytes_count": 10, "extractor_version": "v1"},
    )

    second, created = enqueue_crawl(
        source.pk, now=now + timedelta(minutes=2), enqueue=lambda pk: None
    )
    assert created is True
    assert second.pk != first.pk


@pytest.mark.django_db
def test_enqueue_failure_removes_queued_run_for_retry():
    source = make_source()

    def fail_enqueue(run_id):
        raise RuntimeError("broker down")

    with pytest.raises(RuntimeError, match="broker down"):
        enqueue_crawl(source.pk, enqueue=fail_enqueue)
    assert not CrawlRun.objects.filter(source=source).exists()

    retried = []
    run, created = enqueue_crawl(source.pk, enqueue=retried.append)
    assert created is True
    assert retried == [run.pk]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "changes",
    [
        {"is_approved": False},
        {"enabled": False},
    ],
)
def test_enqueue_rejects_ineligible_source(changes):
    source = make_source(**changes)
    with pytest.raises(SourceNotEligible):
        enqueue_crawl(source.pk, enqueue=lambda pk: None)
    assert not CrawlRun.objects.exists()


@pytest.mark.django_db
def test_enqueue_missing_source_rejected():
    with pytest.raises(SourceNotEligible):
        enqueue_crawl(999999, enqueue=lambda pk: None)


@pytest.mark.django_db
def test_process_success_updates_history_and_is_idempotent():
    source = make_source()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    run, _ = enqueue_crawl(source.pk, now=now, enqueue=lambda pk: None)
    calls = []

    def runner(item):
        calls.append(item.pk)
        return {"pages_count": 3, "bytes_count": 2048, "extractor_version": "parser-v1"}

    finished = process_crawl_run(
        run.pk, now=now + timedelta(seconds=5), runner=runner
    )
    finished.refresh_from_db()

    assert calls == [run.pk]
    assert finished.outcome == CrawlRun.Outcome.SUCCEEDED
    assert finished.completed_at == now + timedelta(seconds=5)
    assert finished.pages_count == 3
    assert finished.bytes_count == 2048
    assert finished.extractor_version == "parser-v1"
    assert finished.error_code == ""

    again = process_crawl_run(run.pk, now=now + timedelta(minutes=1), runner=runner)
    assert again.pk == run.pk
    assert calls == [run.pk]


@pytest.mark.django_db
def test_process_timeout_marks_failed_without_counters():
    source = make_source()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    run, _ = enqueue_crawl(source.pk, now=now, enqueue=lambda pk: None)

    def timeout_runner(item):
        raise TimeoutError("slow site")

    failed = process_crawl_run(run.pk, now=now + timedelta(seconds=30), runner=timeout_runner)
    failed.refresh_from_db()
    assert failed.outcome == CrawlRun.Outcome.FAILED
    assert failed.error_code == "timeout"
    assert failed.completed_at == now + timedelta(seconds=30)
    assert failed.pages_count == 0
    assert failed.bytes_count == 0


@pytest.mark.django_db
def test_process_celery_soft_timeout_marks_timeout():
    from celery.exceptions import SoftTimeLimitExceeded

    source = make_source()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    run, _ = enqueue_crawl(source.pk, now=now, enqueue=lambda pk: None)

    def timeout_runner(item):
        raise SoftTimeLimitExceeded()

    failed = process_crawl_run(run.pk, now=now + timedelta(seconds=30), runner=timeout_runner)
    failed.refresh_from_db()
    assert failed.outcome == CrawlRun.Outcome.FAILED
    assert failed.error_code == "timeout"


@pytest.mark.django_db
def test_process_runner_error_uses_safe_code():
    source = make_source()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    run, _ = enqueue_crawl(source.pk, now=now, enqueue=lambda pk: None)

    def broken(item):
        raise RuntimeError("secret-looking details")

    failed = process_crawl_run(run.pk, now=now + timedelta(seconds=1), runner=broken)
    failed.refresh_from_db()
    assert failed.outcome == CrawlRun.Outcome.FAILED
    assert failed.error_code == "runner_error"
    assert "secret" not in failed.error_code


@pytest.mark.django_db
def test_process_invalid_result_marks_failed():
    source = make_source()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    run, _ = enqueue_crawl(source.pk, now=now, enqueue=lambda pk: None)

    failed = process_crawl_run(run.pk, now=now, runner=lambda item: {"pages_count": -1})
    failed.refresh_from_db()
    assert failed.outcome == CrawlRun.Outcome.FAILED
    assert failed.error_code == "invalid_result"


@pytest.mark.django_db
def test_default_runner_fetches_and_stores_facts(monkeypatch):
    from apps.catalog.models import Mod, ServerMod
    from apps.crawler.fetch import FetchResult
    from apps.crawler.models import DiscoveredFact
    from apps.moderation.models import ChangeProposal

    source = make_source()
    run, _ = enqueue_crawl(source.pk, enqueue=lambda pk: None)
    sent = {}
    for name in ("Iris", "Sodium"):
        ServerMod.objects.create(
            server=source.server, mod=Mod.objects.create(canonical_name=name), mod_version="2"
        )
    html = (
        "<html><body><h2>Моды сервера</h2><ul><li>JEI</li><li>Iris</li>"
        "<li>Create</li><li>JEI</li></ul></body></html>"
    )

    class FakeFetcher:
        pages_fetched = 1

        def fetch(self, url):
            sent["url"] = url
            body = html.encode()
            return FetchResult(
                url=url, status=200, body=body, content_type="text/html", bytes_count=len(body)
            )

    monkeypatch.setattr("apps.crawler.fetch.SafeFetcher", FakeFetcher)
    done = process_crawl_run(run.pk)
    done.refresh_from_db()
    assert sent["url"] == source.url
    assert done.outcome == CrawlRun.Outcome.SUCCEEDED
    assert done.pages_count == 1
    assert done.bytes_count == len(html.encode())
    assert done.extractor_version == "crawler-extract-v1"
    facts = DiscoveredFact.objects.filter(run=done, field_key="mods.list")
    assert sorted(fact.value.casefold() for fact in facts) == [
        "create", "iris", "just enough items"
    ]
    proposal = ChangeProposal.objects.filter(
        source_run=done, diffs__field_path="mods.list"
    ).distinct().get()
    assert list(proposal.diffs.order_by("position").values_list("change_type", "after_value")) == [
        ("add", {"name": "create", "version": None}),
        ("add", {"name": "just enough items", "version": None}),
    ]
    assert list(source.server.server_mods.values_list("mod_version", flat=True)) == ["2", "2"]
    repeat, _ = enqueue_crawl(source.pk, enqueue=lambda pk: None)
    assert process_crawl_run(repeat.pk).outcome == CrawlRun.Outcome.SUCCEEDED
    assert not ChangeProposal.objects.filter(source_run=repeat).exists()
    assert DiscoveredFact.objects.filter(run=repeat, field_key="mods.list").count() == 3
    other = CrawlSource.objects.create(
        server=source.server, url="https://example.com/other", is_approved=True
    )
    separate, _ = enqueue_crawl(other.pk, enqueue=lambda pk: None)
    assert process_crawl_run(separate.pk).outcome == CrawlRun.Outcome.SUCCEEDED
    separate_proposal = ChangeProposal.objects.filter(
        source_run=separate, diffs__field_path="mods.list"
    ).distinct().get()
    assert separate_proposal.diffs.count() == 2
    source.refresh_from_db()
    assert source.robots_state == "allowed"


@pytest.mark.django_db
def test_redirected_crawl_reaches_admin_queue_without_changing_catalog(monkeypatch, client):
    from django.contrib.auth import get_user_model
    from django.urls import reverse

    from apps.crawler.fetch import FetchResult
    from apps.moderation.models import ChangeProposal

    source = make_source()
    version = source.server.version
    page = "https://example.com/final-mods"
    body = (
        "<html><body><h2>Моды сервера</h2><ul><li>Create</li><li>JEI</li></ul></body></html>"
    ).encode()

    def fetch(self, url):
        assert url == source.url
        return FetchResult(
            url=page, status=200, body=body, content_type="text/html", bytes_count=len(body)
        )

    monkeypatch.setattr("apps.crawler.fetch.SafeFetcher.fetch", fetch)
    run, _ = enqueue_crawl(source.pk, enqueue=lambda pk: None)
    done = process_crawl_run(run.pk)
    assert done.outcome == CrawlRun.Outcome.SUCCEEDED
    proposal = ChangeProposal.objects.get(source_run=done)
    listing = reverse("moderation:proposal-list")
    detail = reverse("moderation:proposal-detail", args=[proposal.pk])
    for url in (listing, detail):
        assert client.get(url).status_code == 403
    client.force_login(get_user_model().objects.create_user(
        username="reviewer", email="reviewer@example.com", role="admin"
    ))
    for url in (listing, detail):
        response = client.get(url)
        assert response.status_code == 200
        html = response.content.decode()
        assert html.count(page) == 1
        assert source.url not in html
        if url == listing:
            assert f'href="{detail}"' in html
        else:
            assert f"Запуск обхода #{run.pk}" in html
            assert done.completed_at.strftime("%Y-%m-%d %H:%M:%S UTC") in html
            assert "Список модов" in html and "create" in html and "just enough items" in html
    source.server.refresh_from_db()
    assert source.server.version == version
    assert not source.server.server_mods.exists()
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.PENDING


@pytest.mark.django_db
def test_celery_task_wrapper_returns_run_summary(monkeypatch):
    source = make_source()
    run, _ = enqueue_crawl(
        source.pk, now=datetime(2026, 12, 17, 12, 0, tzinfo=UTC), enqueue=lambda pk: None
    )

    def fake_runner(item):
        return {"pages_count": 2, "bytes_count": 100, "extractor_version": "v2"}

    monkeypatch.setattr("apps.crawler.queue.default_runner", fake_runner)
    result = process_crawl_run_task.run(
        run.pk, now_iso=datetime(2026, 12, 17, 12, 1, tzinfo=UTC).isoformat()
    )
    assert result["id"] == run.pk
    assert result["outcome"] == "succeeded"
    assert result["error_code"] == ""
    assert process_crawl_run_task.run(999999) is None


def test_task_declares_configured_soft_and_hard_timeouts():
    from apps.crawler.tasks import TASK_HARD_TIME_LIMIT, TASK_SOFT_TIME_LIMIT

    assert TASK_SOFT_TIME_LIMIT > 0
    assert TASK_HARD_TIME_LIMIT > TASK_SOFT_TIME_LIMIT
    assert process_crawl_run_task.soft_time_limit == TASK_SOFT_TIME_LIMIT
    assert process_crawl_run_task.time_limit == TASK_HARD_TIME_LIMIT
