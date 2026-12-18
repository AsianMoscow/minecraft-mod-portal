"""Защищённые представления ручного обхода для администраторов."""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import permission_required
from apps.crawler.manual import RateLimited, request_manual_crawl
from apps.crawler.models import CrawlRun, CrawlSource
from apps.crawler.queue import SourceNotEligible


def _run_context(run: CrawlRun) -> dict[str, object]:
    return {
        "run": run,
        "source": run.source,
    }


@permission_required("catalog.manage")
@require_POST
def manual_refresh(request: HttpRequest, source_id: int) -> HttpResponse:
    source = get_object_or_404(CrawlSource, pk=source_id)
    try:
        run, created = request_manual_crawl(request.user, source.pk)
    except RateLimited as exc:
        response = render(
            request,
            "crawler/manual_rate_limited.html",
            {
                "source": source,
                "retry_after_seconds": exc.retry_after_seconds,
                "latest_run": exc.latest_run,
            },
            status=429,
        )
        response["Retry-After"] = str(exc.retry_after_seconds)
        return response
    except SourceNotEligible as exc:
        return render(
            request,
            "crawler/manual_error.html",
            {"source": source, "message": str(exc)},
            status=409,
        )
    return redirect("crawler:run-status", run_id=run.pk)


@permission_required("catalog.manage")
@require_GET
def run_status(request: HttpRequest, run_id: int) -> HttpResponse:
    run = get_object_or_404(
        CrawlRun.objects.select_related("source", "source__server"),
        pk=run_id,
    )
    return render(request, "crawler/run_status.html", _run_context(run))


@permission_required("catalog.manage")
@require_GET
def source_status(request: HttpRequest, source_id: int) -> HttpResponse:
    source = get_object_or_404(CrawlSource.objects.select_related("server"), pk=source_id)
    runs = list(source.runs.order_by("-started_at", "-pk")[:20])
    return render(
        request,
        "crawler/source_status.html",
        {"source": source, "runs": runs},
    )
