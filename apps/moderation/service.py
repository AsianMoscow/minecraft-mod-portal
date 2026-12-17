"""Сервис принятия решений по предложениям ``moderation.ProposalService.v1``."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.accounts.permissions import require_permission
from apps.catalog.editor import (
    ApprovedPatchContext,
    Conflict,
    UpdatedServer,
    apply_approved_patch,
)
from apps.catalog.models import Server
from apps.moderation.models import ChangeProposal, FieldDiff, ModerationDecision

CONTRACT_VERSION = "v1"
PATCHABLE_SERVER_FIELDS = frozenset(
    {
        "slug",
        "name",
        "edition",
        "minecraft_version",
        "description",
        "logo",
        "visibility",
    }
)


class NotFound(Exception):
    """Предложение не найдено."""


@dataclass(frozen=True, slots=True)
class DecisionResult:
    """Результат решения администратора по предложению."""

    proposal_id: int
    decision_id: int
    decision_type: str
    status: str
    accepted_paths: tuple[str, ...]
    resulting_server_version: int
    updated_server: UpdatedServer | None = None


def _positive_int(value: object, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValidationError({name: "Ожидается положительное целое число."})
    return value


def _resolve_reviewer(actor: object):
    if isinstance(actor, int) and not isinstance(actor, bool):
        if actor < 1:
            raise PermissionDenied("Недостаточно прав: moderation.decide")
        user = get_user_model().objects.filter(pk=actor).first()
        if user is None:
            raise PermissionDenied("Недостаточно прав: moderation.decide")
    else:
        user = actor
    require_permission(user, "moderation.decide")
    return user


def _normalize_paths(paths: object) -> list[str]:
    if isinstance(paths, (str, bytes)) or not isinstance(paths, Iterable):
        raise ValidationError({"accepted_field_paths": "Ожидается список путей."})
    result: list[str] = []
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip():
            raise ValidationError(
                {"accepted_field_paths": "Все пути должны быть непустыми строками."}
            )
        value = raw.strip()
        if value in result:
            raise ValidationError({"accepted_field_paths": "Пути не должны повторяться."})
        result.append(value)
    return sorted(result)


def _build_patch(
    proposal: ChangeProposal,
    accepted_paths: list[str],
) -> dict[str, Any]:
    diffs = list(FieldDiff.objects.filter(proposal_id=proposal.pk).order_by("position", "pk"))
    by_path: dict[str, list[FieldDiff]] = {}
    for diff in diffs:
        by_path.setdefault(diff.field_path, []).append(diff)
    unknown = sorted(set(accepted_paths) - set(by_path))
    if unknown:
        raise ValidationError(
            {"accepted_field_paths": f"В предложении нет полей: {', '.join(unknown)}."}
        )
    patch: dict[str, Any] = {}
    for path in accepted_paths:
        if path not in PATCHABLE_SERVER_FIELDS:
            raise ValidationError(
                {"accepted_field_paths": f"Поле {path!r} нельзя применить через каталог."}
            )
        entries = by_path[path]
        if len(entries) != 1:
            raise ValidationError(
                {"accepted_field_paths": f"Поле {path!r} должно иметь одно изменение."}
            )
        diff = entries[0]
        value = "" if diff.change_type == FieldDiff.ChangeType.REMOVE else diff.after_value
        if not isinstance(value, str):
            raise ValidationError(
                {"accepted_field_paths": f"Поле {path!r} должно иметь строковое значение."}
            )
        patch[path] = value
    return patch


def decide_proposal(
    admin_actor,
    proposal_id: int,
    expected_server_version: int,
    accepted_field_paths: Iterable[str],
    decision_note: str | None = None,
) -> DecisionResult:
    """Принять, отклонить или частично принять предложение изменения сервера."""
    reviewer = _resolve_reviewer(admin_actor)
    proposal_pk = _positive_int(proposal_id, "proposal_id")
    expected = _positive_int(expected_server_version, "expected_server_version")
    accepted_paths = _normalize_paths(accepted_field_paths)
    if decision_note is not None and not isinstance(decision_note, str):
        raise ValidationError({"decision_note": "Ожидается строка."})

    with transaction.atomic():
        proposal = ChangeProposal.objects.select_for_update().filter(pk=proposal_pk).first()
        if proposal is None:
            raise NotFound("Предложение не найдено.")
        if proposal.status not in (
            ChangeProposal.Status.PENDING,
            ChangeProposal.Status.CONFLICTED,
        ):
            raise ValidationError({"status": "Предложение уже рассмотрено."})
        server = Server.objects.select_for_update().filter(pk=proposal.server_id).first()
        if server is None:
            raise NotFound("Сервер не найден.")
        if server.version != expected:
            raise Conflict(expected_version=expected, current_version=server.version)
        if proposal.base_version != expected:
            raise Conflict(expected_version=expected, current_version=server.version)

        all_paths = set(
            FieldDiff.objects.filter(proposal_id=proposal.pk).values_list(
                "field_path", flat=True
            )
        )
        if not accepted_paths:
            decision_type = ModerationDecision.DecisionType.REJECTED
            new_status = ChangeProposal.Status.REJECTED
            patch: dict[str, Any] = {}
        elif set(accepted_paths) == all_paths:
            decision_type = ModerationDecision.DecisionType.ACCEPTED
            new_status = ChangeProposal.Status.ACCEPTED
            patch = _build_patch(proposal, accepted_paths)
        else:
            decision_type = ModerationDecision.DecisionType.PARTIALLY_ACCEPTED
            new_status = ChangeProposal.Status.PARTIALLY_ACCEPTED
            patch = _build_patch(proposal, accepted_paths)

        resulting_version = expected + (1 if patch else 0)
        decision = ModerationDecision(
            proposal=proposal,
            reviewer=reviewer,
            decision_type=decision_type,
            accepted_paths=accepted_paths,
            reason=(decision_note or "").strip(),
            resulting_server_version=resulting_version,
        )
        decision.save()

        updated: UpdatedServer | None = None
        if patch:
            proposal_id_for_context = proposal.pk
            context = ApprovedPatchContext(
                proposal_id=proposal_id_for_context,
                reviewer_id=reviewer.pk,
                accepted_paths=frozenset(accepted_paths),
                decision_id=decision.pk,
            )
            updated = apply_approved_patch(
                context,
                server.pk,
                expected,
                patch,
                proposal_id_for_context,
            )

        proposal.transition_to(new_status, reviewer=reviewer)
        return DecisionResult(
            proposal_id=proposal.pk,
            decision_id=decision.pk,
            decision_type=decision_type,
            status=proposal.status,
            accepted_paths=tuple(accepted_paths),
            resulting_server_version=resulting_version,
            updated_server=updated,
        )


class ProposalService:
    """Публичный сервис ``moderation.ProposalService.v1``."""

    version = CONTRACT_VERSION
    decide_proposal = staticmethod(decide_proposal)
