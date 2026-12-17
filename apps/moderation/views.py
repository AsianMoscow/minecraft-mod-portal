"""Административные страницы очереди предложений и решений модерации."""

from __future__ import annotations

import json

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import permission_required
from apps.catalog.editor import Conflict
from apps.crawler.reader import source_urls_by_run
from apps.dashboard.views import render_control
from apps.moderation.models import ChangeProposal, ManualFieldLock
from apps.moderation.service import (
    FieldLocked,
    NotFound,
    decide_proposal,
)

FIELD_LABELS = {
    "slug": "Slug",
    "name": "Название",
    "edition": "Издание",
    "minecraft_version": "Версия Minecraft",
    "description": "Описание",
    "logo": "Логотип",
    "visibility": "Видимость",
    "mods.list": "Список модов",
}

STATUS_LABELS = dict(ChangeProposal.Status.choices)
DECISION_LABELS = {
    "accepted": "Принято",
    "partially_accepted": "Принято частично",
    "rejected": "Отклонено",
}


def _format_value(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, str):
        return value if value else "(пустое значение)"
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)


def _validation_message(exc: ValidationError) -> str:
    return " ".join(str(item) for item in exc.messages)


def _proposal_queryset():
    return ChangeProposal.objects.select_related(
        "server",
        "source_run",
        "source_run__source",
        "reviewer",
    )


def _detail_context(
    proposal: ChangeProposal,
    *,
    error_message: str = "",
    selected_paths: set[str] | None = None,
    decision_note: str = "",
) -> dict[str, object]:
    diffs = list(proposal.diffs.all())
    locks = {
        lock.field_path: lock
        for lock in ManualFieldLock.objects.filter(
            server_id=proposal.server_id
        ).select_related("locked_by")
    }
    diff_rows = []
    for diff in diffs:
        diff_rows.append(
            {
                "field_path": diff.field_path,
                "field_label": FIELD_LABELS.get(diff.field_path, diff.field_path),
                "change_type": diff.change_type,
                "change_type_label": diff.get_change_type_display(),
                "before": _format_value(diff.before_value),
                "after": _format_value(diff.after_value),
                "lock": locks.get(diff.field_path),
                "checked": (
                    diff.field_path in selected_paths
                    if selected_paths is not None
                    else diff.field_path in {row.field_path for row in diffs}
                ),
            }
        )
    decisions = [
        {
            "decision": decision,
            "decision_label": DECISION_LABELS.get(
                decision.decision_type, decision.decision_type
            ),
        }
        for decision in proposal.decisions.select_related("reviewer").order_by(
            "-decided_at", "-pk"
        )
    ]
    source_run = proposal.source_run
    return {
        "proposal": proposal,
        "status_label": STATUS_LABELS.get(proposal.status, proposal.status),
        "diff_rows": diff_rows,
        "decisions": decisions,
        "source_run": source_run,
        "source_urls": (
            source_urls_by_run([source_run.pk]).get(source_run.pk, []) if source_run else []
        ),
        "version_mismatch": (
            proposal.server.version != proposal.base_version
            or proposal.status == ChangeProposal.Status.CONFLICTED
        ),
        "expected_server_version": proposal.server.version,
        "error_message": error_message,
        "selected_paths": selected_paths or set(),
        "decision_note": decision_note,
    }


def _render_detail(
    request: HttpRequest,
    proposal: ChangeProposal,
    *,
    status: int = 200,
    **kwargs,
) -> HttpResponse:
    return render_control(
        request,
        "moderation/proposal_detail.html",
        active_section="moderation",
        extra=_detail_context(proposal, **kwargs),
        status=status,
    )


@permission_required("catalog.manage")
@require_GET
def proposal_list(request: HttpRequest) -> HttpResponse:
    actionable = list(
        _proposal_queryset()
        .filter(
            status__in=(
                ChangeProposal.Status.PENDING,
                ChangeProposal.Status.CONFLICTED,
            )
        )
        .order_by("created_at", "pk")
    )
    urls = source_urls_by_run(p.source_run_id for p in actionable if p.source_run_id)
    for proposal in actionable:
        proposal.source_urls = urls.get(proposal.source_run_id, [])
    resolved = list(
        _proposal_queryset()
        .exclude(
            status__in=(
                ChangeProposal.Status.PENDING,
                ChangeProposal.Status.CONFLICTED,
            )
        )
        .order_by("-updated_at", "-pk")[:20]
    )
    return render_control(
        request,
        "moderation/proposal_list.html",
        active_section="moderation",
        extra={
            "actionable": actionable,
            "resolved": resolved,
            "status_labels": STATUS_LABELS,
        },
    )


@permission_required("catalog.manage")
@require_GET
def proposal_detail(request: HttpRequest, proposal_id: int) -> HttpResponse:
    proposal = get_object_or_404(
        _proposal_queryset().prefetch_related("diffs", "decisions__reviewer"),
        pk=proposal_id,
    )
    return _render_detail(request, proposal)


@permission_required("catalog.manage")
@require_POST
def proposal_decide(request: HttpRequest, proposal_id: int) -> HttpResponse:
    proposal = get_object_or_404(
        _proposal_queryset().prefetch_related("diffs", "decisions__reviewer"),
        pk=proposal_id,
    )
    action = (request.POST.get("action") or "").strip()
    decision_note = request.POST.get("decision_note", "")
    if action not in {"accept", "reject"}:
        return _render_detail(
            request,
            proposal,
            status=400,
            error_message="Некорректное действие: выберите принятие или отклонение.",
            selected_paths=set(request.POST.getlist("accepted_paths")),
            decision_note=decision_note,
        )
    expected_raw = (request.POST.get("expected_server_version") or "").strip()
    if not expected_raw.isdigit() or int(expected_raw) < 1:
        return _render_detail(
            request,
            proposal,
            status=400,
            error_message="Некорректная версия сервера в форме.",
            selected_paths=set(request.POST.getlist("accepted_paths")),
            decision_note=decision_note,
        )
    expected_version = int(expected_raw)
    valid_paths = {diff.field_path for diff in proposal.diffs.all()}
    selected_paths = [
        path for path in request.POST.getlist("accepted_paths") if path in valid_paths
    ]
    if action == "reject":
        accepted_paths: list[str] = []
    else:
        accepted_paths = sorted(set(selected_paths))
        if not accepted_paths:
            return _render_detail(
                request,
                proposal,
                status=400,
                error_message="Выберите хотя бы одно поле для принятия.",
                selected_paths=set(),
                decision_note=decision_note,
            )
    try:
        result = decide_proposal(
            request.user,
            proposal.pk,
            expected_version,
            accepted_paths,
            decision_note,
        )
    except PermissionDenied:
        raise
    except ValidationError as exc:
        return _render_detail(
            request,
            proposal,
            status=400,
            error_message=_validation_message(exc),
            selected_paths=set(accepted_paths),
            decision_note=decision_note,
        )
    except Conflict as exc:
        return _render_detail(
            request,
            proposal,
            status=409,
            error_message=str(exc),
            selected_paths=set(accepted_paths),
            decision_note=decision_note,
        )
    except FieldLocked as exc:
        return _render_detail(
            request,
            proposal,
            status=409,
            error_message=str(exc),
            selected_paths=set(accepted_paths),
            decision_note=decision_note,
        )
    except NotFound:
        return HttpResponse("Предложение не найдено.", status=404)
    messages.success(
        request,
        f"Решение сохранено: {DECISION_LABELS.get(result.decision_type, result.decision_type)}.",
    )
    return redirect(
        reverse("moderation:proposal-detail", kwargs={"proposal_id": proposal.pk})
    )
