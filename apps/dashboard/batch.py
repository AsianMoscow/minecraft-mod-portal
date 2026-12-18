"""Массовые решения по предложениям модерации с dry-run и подтверждением."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError

from apps.accounts.permissions import require_permission
from apps.audit.recorder import AuditRecorder
from apps.moderation.models import ChangeProposal, ManualFieldLock
from apps.moderation.service import (
    Conflict,
    FieldLocked,
    NotFound,
    ProposalService,
)

CONTRACT_VERSION = "v1"
DEFAULT_MAX_ITEMS = 50
BATCH_ACTIONS = ("accept", "reject")


class ConfirmationRequired(Exception):
    """Массовая операция требует явного подтверждения после dry-run."""


@dataclass(frozen=True, slots=True)
class BatchItemResult:
    proposal_id: int
    ok: bool
    status: str
    decision_type: str | None = None
    error_code: str | None = None
    message: str = ""


@dataclass(frozen=True, slots=True)
class BatchResult:
    batch_id: str
    action: str
    dry_run: bool
    confirmed: bool
    results: tuple[BatchItemResult, ...]
    succeeded: int
    failed: int


def _resolve_admin(actor):
    if isinstance(actor, int) and not isinstance(actor, bool):
        if actor < 1:
            raise PermissionDenied("Недостаточно прав")
        user = get_user_model().objects.filter(pk=actor).first()
        if user is None:
            raise PermissionDenied("Недостаточно прав")
    else:
        user = actor
    require_permission(user, "catalog.manage")
    require_permission(user, "moderation.decide")
    return user


def _normalize_ids(proposal_ids: Iterable[int]) -> tuple[int, ...]:
    if isinstance(proposal_ids, (str, bytes)) or not isinstance(proposal_ids, Iterable):
        raise ValidationError({"proposal_ids": "Ожидается список ID предложений."})
    normalized: list[int] = []
    for raw in proposal_ids:
        if not isinstance(raw, int) or isinstance(raw, bool) or raw < 1:
            raise ValidationError({"proposal_ids": "ID предложений должны быть положительными."})
        if raw not in normalized:
            normalized.append(raw)
    if not normalized:
        raise ValidationError({"proposal_ids": "Выберите хотя бы одно предложение."})
    limit = int(getattr(settings, "DASHBOARD_BATCH_MAX_ITEMS", DEFAULT_MAX_ITEMS))
    if len(normalized) > max(1, limit):
        raise ValidationError(
            {"proposal_ids": f"За один раз можно обработать не более {limit} предложений."}
        )
    return tuple(normalized)


def _preview_item(proposal: ChangeProposal, action: str) -> BatchItemResult:
    if proposal.status not in (
        ChangeProposal.Status.PENDING,
        ChangeProposal.Status.CONFLICTED,
    ):
        return BatchItemResult(
            proposal.pk, False, "failed", error_code="terminal_status",
            message="Предложение уже обработано.",
        )
    try:
        server = proposal.server
    except ChangeProposal.server.RelatedObjectDoesNotExist:  # pragma: no cover
        return BatchItemResult(
            proposal.pk, False, "failed", error_code="server_missing",
            message="Сервер предложения не найден.",
        )
    if server.version != proposal.base_version:
        return BatchItemResult(
            proposal.pk, False, "failed", error_code="stale_version",
            message="Версия сервера изменилась; требуется повторная проверка.",
        )
    diffs = list(proposal.diffs.order_by("position", "pk"))
    if action == "accept":
        if not diffs:
            return BatchItemResult(
                proposal.pk, False, "failed", error_code="no_fields",
                message="В предложении нет полей для принятия.",
            )
        paths = [diff.field_path for diff in diffs]
        if any(
            diff.field_path == "visibility" and diff.after_value == "published"
            for diff in diffs
        ):
            return BatchItemResult(
                proposal.pk, False, "failed",
                error_code="visibility_requires_individual_review",
                message="Публикация сервера требует индивидуального решения.",
            )
        locked = set(
            ManualFieldLock.objects.filter(
                server_id=server.pk, field_path__in=paths
            ).values_list("field_path", flat=True)
        )
        if locked:
            return BatchItemResult(
                proposal.pk, False, "failed", error_code="field_locked",
                message="Поля заблокированы вручную: " + ", ".join(sorted(locked)),
            )
        return BatchItemResult(proposal.pk, True, "would_accept", decision_type="accepted")
    return BatchItemResult(proposal.pk, True, "would_reject", decision_type="rejected")


def batch_proposals(
    actor,
    proposal_ids: Iterable[int],
    action: str,
    *,
    dry_run: bool = True,
    confirm: bool = False,
    note: str = "",
) -> BatchResult:
    """Предпросмотр или выполнение массового решения по предложениям."""
    admin = _resolve_admin(actor)
    if action not in BATCH_ACTIONS:
        raise ValidationError({"action": "Действие должно быть accept или reject."})
    ids = _normalize_ids(proposal_ids)
    if not dry_run and not confirm:
        raise ConfirmationRequired("Подтвердите выполнение массовой операции.")
    batch_id = uuid4().hex
    proposals = {
        proposal.pk: proposal
        for proposal in ChangeProposal.objects.select_related("server").filter(pk__in=ids)
    }
    results: list[BatchItemResult] = []
    for proposal_id in ids:
        proposal = proposals.get(proposal_id)
        if proposal is None:
            results.append(
                BatchItemResult(
                    proposal_id, False, "failed", error_code="not_found",
                    message="Предложение не найдено.",
                )
            )
            continue
        preview = _preview_item(proposal, action)
        if dry_run or not preview.ok:
            results.append(preview)
            continue
        paths = [] if action == "reject" else [
            diff.field_path for diff in proposal.diffs.order_by("position", "pk")
        ]
        try:
            decision = ProposalService.decide_proposal(
                admin,
                proposal.pk,
                proposal.base_version,
                paths,
                note,
            )
        except FieldLocked as exc:
            results.append(
                BatchItemResult(
                    proposal_id, False, "failed", error_code="field_locked",
                    message=str(exc),
                )
            )
        except Conflict:
            results.append(
                BatchItemResult(
                    proposal_id, False, "failed", error_code="stale_version",
                    message="Версия сервера изменилась; требуется повторная проверка.",
                )
            )
        except NotFound:
            results.append(
                BatchItemResult(
                    proposal_id,
                    False,
                    "failed",
                    error_code="not_found",
                    message="Предложение не найдено.",
                )
            )
        except ValidationError as exc:
            results.append(
                BatchItemResult(
                    proposal_id, False, "failed", error_code="validation_error",
                    message=" ".join(exc.messages),
                )
            )
        else:
            results.append(
                BatchItemResult(
                    proposal_id, True, decision.status,
                    decision_type=decision.decision_type,
                )
            )
    succeeded = sum(1 for item in results if item.ok)
    failed = len(results) - succeeded
    if not dry_run:
        AuditRecorder.record_event(
            admin.pk,
            "moderation.batch_decided.v1",
            "moderation_batch",
            batch_id,
            f"batch:{batch_id}",
            None,
            None,
            {
                "batch_id": batch_id,
                "action": action,
                "requested": len(ids),
                "succeeded": succeeded,
                "failed": failed,
                "items": [
                    {
                        "proposal_id": item.proposal_id,
                        "ok": item.ok,
                        "status": item.status,
                        "error_code": item.error_code,
                    }
                    for item in results
                ],
            },
        )
    return BatchResult(
        batch_id=batch_id,
        action=action,
        dry_run=dry_run,
        confirmed=bool(confirm),
        results=tuple(results),
        succeeded=succeeded,
        failed=failed,
    )


class BatchService:
    """Пространство имён контракта ``dashboard.BatchService.v1``."""

    version = CONTRACT_VERSION
    batch_proposals = staticmethod(batch_proposals)
