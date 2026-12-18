"""Сервис принятия решений по предложениям ``moderation.ProposalService.v1``."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.accounts.permissions import require_permission
from apps.audit.recorder import AuditRecorder
from apps.catalog.editor import (
    ApprovedPatchContext,
    Conflict,
    UpdatedServer,
    apply_approved_patch,
)
from apps.catalog.models import Server, normalize_feature_key
from apps.catalog.reader import (
    get_server_feature_value,
    get_server_last_wipe_date,
    get_server_mods_snapshot,
    get_server_next_wipe_date,
)
from apps.crawler.reader import run_ids_for_source_url
from apps.moderation.models import (
    ChangeProposal,
    FieldDiff,
    ManualFieldLock,
    ModerationDecision,
)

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

# Пути, применяемые как список модов через catalog.ServerEditor, а не как
# скалярное поле сервера.
MOD_LIST_PATHS = frozenset({"mods.list", "mods"})

# Пути, применяемые как событие вайпа (WipeEvent) через catalog.ServerEditor.
WIPE_PATHS = frozenset({"wipe.last", "wipe.next"})

# Префикс путей игровых особенностей (GameFeature) — `gameplay.<ключ>`.
GAMEPLAY_PREFIX = "gameplay."


class NotFound(Exception):
    """Предложение не найдено."""


class FieldLocked(Exception):
    """Одно или несколько принимаемых полей заблокированы вручную."""

    def __init__(self, field_paths: Iterable[str]) -> None:
        self.field_paths = tuple(sorted(set(field_paths)))
        super().__init__(
            "Поля заблокированы вручную: " + ", ".join(self.field_paths)
        )


@dataclass(frozen=True, slots=True)
class RevertResult:
    """Результат корректирующего отката ранее принятого решения."""

    original_decision_id: int
    proposal_id: int
    decision_id: int
    restored_fields: tuple[str, ...]
    resulting_server_version: int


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
        entries = by_path[path]
        if path in MOD_LIST_PATHS:
            patch[path] = [
                {
                    "change_type": diff.change_type,
                    "before": diff.before_value,
                    "after": diff.after_value,
                }
                for diff in entries
            ]
            continue
        if path in WIPE_PATHS:
            if len(entries) != 1:
                raise ValidationError(
                    {
                        "accepted_field_paths": f"Поле {path!r} должно иметь одно изменение."
                    }
                )
            diff = entries[0]
            patch[path] = {
                "change_type": diff.change_type,
                "before": diff.before_value,
                "after": diff.after_value,
            }
            continue
        if path.startswith("gameplay."):
            if len(entries) != 1:
                raise ValidationError(
                    {
                        "accepted_field_paths": f"Поле {path!r} должно иметь одно изменение."
                    }
                )
            diff = entries[0]
            patch[path] = {
                "change_type": diff.change_type,
                "before": diff.before_value,
                "after": diff.after_value,
            }
            continue
        if path not in PATCHABLE_SERVER_FIELDS:
            raise ValidationError(
                {"accepted_field_paths": f"Поле {path!r} нельзя применить через каталог."}
            )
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

        if patch:
            locked_paths = list(
                ManualFieldLock.objects.filter(
                    server_id=server.pk,
                    field_path__in=sorted(patch),
                )
                .order_by("field_path")
                .values_list("field_path", flat=True)
            )
            if locked_paths:
                raise FieldLocked(locked_paths)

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
        if decision_type == ModerationDecision.DecisionType.REJECTED:
            AuditRecorder.record_event(
                reviewer.pk,
                "moderation.decision.rejected.v1",
                "change_proposal",
                str(proposal.pk),
                f"moderation.decide_proposal:{proposal.pk}:reject:{decision.pk}",
                None,
                None,
                {
                    "proposal_id": proposal.pk,
                    "decision_id": decision.pk,
                    "reason": decision.reason,
                },
            )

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


def _normalize_lock_path(value: object) -> str:
    """Нормализовать путь ручной блокировки: скалярное поле или связанный путь.

    Связанные пути, применяемые через catalog.ServerEditor (mods.list, wipe.*,
    gameplay.<ключ>), блокируются тем же механизмом ManualFieldLock, что и прямые
    поля сервера.
    """
    error = ValidationError({"field_path": "Поле нельзя заблокировать или путь недопустим."})
    if not isinstance(value, str):
        raise error
    path = value.strip()
    if path in PATCHABLE_SERVER_FIELDS or path in MOD_LIST_PATHS or path in WIPE_PATHS:
        return path
    if path.startswith(GAMEPLAY_PREFIX):
        key = path[len(GAMEPLAY_PREFIX):]
        try:
            normalized_key = normalize_feature_key(key)
        except ValidationError as exc:
            raise error from exc
        return GAMEPLAY_PREFIX + normalized_key
    raise error


def lock_field(
    admin_actor,
    server_id: int,
    field_path: str,
    reason: str | None = None,
) -> ManualFieldLock:
    """Заблокировать поле сервера от будущих решений модерации."""
    reviewer = _resolve_reviewer(admin_actor)
    server_pk = _positive_int(server_id, "server_id")
    path = _normalize_lock_path(field_path)
    if reason is not None and not isinstance(reason, str):
        raise ValidationError({"reason": "Ожидается строка."})
    with transaction.atomic():
        server = Server.objects.filter(pk=server_pk).first()
        if server is None:
            raise NotFound("Сервер не найден.")
        lock = ManualFieldLock.objects.filter(
            server_id=server.pk,
            field_path=path,
        ).first()
        if lock is None:
            lock = ManualFieldLock.objects.create(
                server=server,
                field_path=path,
                locked_by=reviewer,
                reason=(reason or "").strip(),
            )
            AuditRecorder.record_event(
                reviewer.pk,
                "server.field_locked.v1",
                "server",
                str(server.pk),
                f"moderation.lock_field:{server.pk}:{path}:{lock.pk}",
                None,
                None,
                {
                    "field_path": path,
                    "lock_id": lock.pk,
                    "reason": lock.reason,
                },
            )
        else:
            lock.locked_by = reviewer
            lock.reason = (reason or "").strip()
            lock.save()
    return lock


def unlock_field(admin_actor, lock_id: int) -> None:
    """Снять ручную блокировку поля."""
    reviewer = _resolve_reviewer(admin_actor)
    lock_pk = _positive_int(lock_id, "lock_id")
    with transaction.atomic():
        lock = ManualFieldLock.objects.select_for_update().filter(pk=lock_pk).first()
        if lock is None:
            raise NotFound("Блокировка не найдена.")
        server_id = lock.server_id
        field_path = lock.field_path
        lock.delete()
        AuditRecorder.record_event(
            reviewer.pk,
            "server.field_unlocked.v1",
            "server",
            str(server_id),
            f"moderation.unlock_field:{server_id}:{field_path}:{lock_pk}",
            None,
            None,
            {"field_path": field_path, "lock_id": lock_pk},
        )


def _reverse_change(
    change_type: str,
    before_value: Any,
    after_value: Any,
) -> tuple[str, Any, Any]:
    """Обратное изменение для корректирующего отката одного diff."""
    if change_type == FieldDiff.ChangeType.ADD:
        return (FieldDiff.ChangeType.REMOVE, after_value, None)
    if change_type == FieldDiff.ChangeType.REMOVE:
        return (FieldDiff.ChangeType.ADD, None, before_value)
    return (FieldDiff.ChangeType.REPLACE, after_value, before_value)


def revert_decision(admin_actor, decision_id: int, reason: str) -> RevertResult:
    """Создать корректирующее предложение и вернуть прежние значения полей."""
    reviewer = _resolve_reviewer(admin_actor)
    decision_pk = _positive_int(decision_id, "decision_id")
    if not isinstance(reason, str):
        raise ValidationError({"reason": "Ожидается строка."})
    clean_reason = reason.strip()
    with transaction.atomic():
        decision = (
            ModerationDecision.objects.select_for_update()
            .select_related("proposal")
            .filter(pk=decision_pk)
            .first()
        )
        if decision is None:
            raise NotFound("Решение не найдено.")
        if decision.decision_type not in (
            ModerationDecision.DecisionType.ACCEPTED,
            ModerationDecision.DecisionType.PARTIALLY_ACCEPTED,
        ):
            raise ValidationError({"decision_type": "Отклонённое решение нельзя откатить."})
        proposal = decision.proposal
        server = Server.objects.select_for_update().filter(pk=proposal.server_id).first()
        if server is None:
            raise NotFound("Сервер не найден.")
        expected_version = decision.resulting_server_version
        if expected_version is None or server.version != expected_version:
            raise Conflict(
                expected_version=expected_version or 0,
                current_version=server.version,
            )
        accepted_paths = sorted(decision.accepted_paths)
        if not accepted_paths:
            raise ValidationError({"accepted_paths": "Решение не изменяло полей."})
        diffs = list(FieldDiff.objects.filter(proposal_id=proposal.pk).order_by("position", "pk"))
        by_path: dict[str, list[FieldDiff]] = {}
        for diff in diffs:
            by_path.setdefault(diff.field_path, []).append(diff)
        if any(path not in by_path for path in accepted_paths):
            raise ValidationError({"accepted_paths": "В предложении нет части принятых полей."})
        lock_paths = sorted(
            ManualFieldLock.objects.filter(
                server_id=server.pk,
                field_path__in=accepted_paths,
            ).values_list("field_path", flat=True)
        )
        if lock_paths:
            raise FieldLocked(lock_paths)
        patch: dict[str, Any] = {}
        reverse_diffs: list[tuple[str, str, object, object]] = []
        for path in accepted_paths:
            entries = by_path[path]
            if path in MOD_LIST_PATHS:
                ops: list[dict[str, Any]] = []
                for diff in entries:
                    reverse_change, before_value, after_value = _reverse_change(
                        diff.change_type, diff.before_value, diff.after_value
                    )
                    ops.append(
                        {
                            "change_type": reverse_change,
                            "before": before_value,
                            "after": after_value,
                        }
                    )
                    reverse_diffs.append((path, reverse_change, before_value, after_value))
                patch[path] = ops
                continue
            if path in WIPE_PATHS:
                if len(entries) != 1:
                    raise ValidationError(
                        {"accepted_paths": f"Поле {path!r} должно иметь одно изменение."}
                    )
                diff = entries[0]
                reverse_change, before_value, after_value = _reverse_change(
                    diff.change_type, diff.before_value, diff.after_value
                )
                patch[path] = {
                    "change_type": reverse_change,
                    "before": before_value,
                    "after": after_value,
                }
                reverse_diffs.append((path, reverse_change, before_value, after_value))
                continue
            if path.startswith("gameplay."):
                if len(entries) != 1:
                    raise ValidationError(
                        {"accepted_paths": f"Поле {path!r} должно иметь одно изменение."}
                    )
                diff = entries[0]
                reverse_change, before_value, after_value = _reverse_change(
                    diff.change_type, diff.before_value, diff.after_value
                )
                patch[path] = {
                    "change_type": reverse_change,
                    "before": before_value,
                    "after": after_value,
                }
                reverse_diffs.append((path, reverse_change, before_value, after_value))
                continue
            if path not in PATCHABLE_SERVER_FIELDS:
                raise ValidationError({"accepted_paths": f"Поле {path!r} нельзя откатить."})
            if len(entries) != 1:
                raise ValidationError(
                    {"accepted_paths": f"Поле {path!r} должно иметь одно изменение."}
                )
            diff = entries[0]
            if diff.change_type == FieldDiff.ChangeType.ADD:
                value = ""
                reverse_change = FieldDiff.ChangeType.REMOVE
                before_value = diff.after_value
                after_value = None
            else:
                before_value = diff.before_value
                after_value = diff.after_value
                if not isinstance(before_value, str):
                    raise ValidationError(
                        {"accepted_paths": f"Поле {path!r} имеет нестроковое прежнее значение."}
                    )
                value = before_value
                if diff.change_type == FieldDiff.ChangeType.REMOVE:
                    reverse_change = FieldDiff.ChangeType.ADD
                    before_value = None
                    after_value = diff.before_value
                else:
                    reverse_change = FieldDiff.ChangeType.REPLACE
                    before_value = diff.after_value
                    after_value = diff.before_value
            patch[path] = value
            reverse_diffs.append((path, reverse_change, before_value, after_value))

        fingerprint = sha256(
            json.dumps(
                {
                    "decision_id": decision.pk,
                    "server_id": server.pk,
                    "version": server.version,
                    "fields": accepted_paths,
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        rollback_proposal = ChangeProposal.objects.create(
            server=server,
            base_version=server.version,
            fingerprint=fingerprint,
        )
        for position, (path, change_type, before_value, after_value) in enumerate(reverse_diffs):
            FieldDiff.objects.create(
                proposal=rollback_proposal,
                field_path=path,
                change_type=change_type,
                before_value=before_value,
                after_value=after_value,
                position=position,
            )
        rollback_decision = ModerationDecision(
            proposal=rollback_proposal,
            reviewer=reviewer,
            decision_type=ModerationDecision.DecisionType.ACCEPTED,
            accepted_paths=accepted_paths,
            reason=clean_reason,
            resulting_server_version=server.version + 1,
        )
        rollback_decision.save()
        context = ApprovedPatchContext(
            proposal_id=rollback_proposal.pk,
            reviewer_id=reviewer.pk,
            accepted_paths=frozenset(accepted_paths),
            decision_id=rollback_decision.pk,
        )
        updated = apply_approved_patch(
            context,
            server.pk,
            server.version,
            patch,
            rollback_proposal.pk,
        )
        rollback_proposal.transition_to(ChangeProposal.Status.ACCEPTED, reviewer=reviewer)
        AuditRecorder.record_event(
            reviewer.pk,
            "moderation.decision.reverted.v1",
            "moderation_decision",
            str(decision.pk),
            f"moderation.revert_decision:{decision.pk}:{rollback_decision.pk}",
            None,
            None,
            {
                "original_decision_id": decision.pk,
                "rollback_proposal_id": rollback_proposal.pk,
                "rollback_decision_id": rollback_decision.pk,
                "restored_fields": accepted_paths,
                "server_id": server.pk,
                "version": updated.version,
                "reason": clean_reason,
            },
        )
    return RevertResult(
        original_decision_id=decision.pk,
        proposal_id=rollback_proposal.pk,
        decision_id=rollback_decision.pk,
        restored_fields=tuple(accepted_paths),
        resulting_server_version=updated.version,
    )


def pending_count() -> int:
    """Количество предложений, ожидающих решения администратора."""
    return ChangeProposal.objects.filter(status=ChangeProposal.Status.PENDING).count()


def conflicted_count() -> int:
    """Количество конфликтных предложений."""
    return ChangeProposal.objects.filter(status=ChangeProposal.Status.CONFLICTED).count()


@dataclass(frozen=True, slots=True)
class ProposalRef:
    """Ссылка на созданное предложение модерации."""

    proposal_id: int
    status: str


@dataclass(frozen=True, slots=True)
class Duplicate:
    """Существующее предложение с тем же отпечатком."""

    proposal_id: int


def _fact_value(fact: Any, name: str, default: Any = None) -> Any:
    if isinstance(fact, dict):
        return fact.get(name, default)
    return getattr(fact, name, default)


def _server_current_value(server: Server, field_key: str) -> Any:
    if field_key in PATCHABLE_SERVER_FIELDS:
        return getattr(server, field_key)
    if field_key in ("mods.list", "mods"):
        return [
            {"name": item.canonical_name, "version": item.mod_version}
            for item in get_server_mods_snapshot(server.pk)
        ]
    if field_key == "wipe.last":
        return get_server_last_wipe_date(server.pk)
    if field_key == "wipe.next":
        return get_server_next_wipe_date(server.pk)
    if field_key.startswith("gameplay."):
        return get_server_feature_value(server.pk, field_key[len("gameplay."):])
    return None


def _proposal_fingerprint(fact_fingerprint: str, base_version: int) -> str:
    payload = json.dumps(
        {"fact": fact_fingerprint, "base_version": base_version},
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def propose_change(discovered_fact: Any) -> ProposalRef | Duplicate:
    """Создать предложение из обнаруженного факта, не меняя каталог."""
    from apps.moderation.diff import ADD, diff_field

    server_id = _fact_value(discovered_fact, "server_id")
    field_key = _fact_value(discovered_fact, "field_key")
    value = _fact_value(discovered_fact, "value")
    fact_fingerprint = _fact_value(discovered_fact, "fingerprint")
    run_id = _fact_value(discovered_fact, "run_id") or _fact_value(discovered_fact, "run")
    if not isinstance(server_id, int) or not isinstance(field_key, str):
        raise ValidationError({"fact": "Некорректный обнаруженный факт."})
    if not isinstance(fact_fingerprint, str) or not fact_fingerprint.strip():
        raise ValidationError({"fact": "Отсутствует отпечаток факта."})

    with transaction.atomic():
        server = Server.objects.filter(pk=server_id).first()
        if server is None:
            raise NotFound("Сервер не найден.")
        fingerprint = _proposal_fingerprint(fact_fingerprint.strip(), server.version)
        existing = ChangeProposal.objects.filter(fingerprint=fingerprint).first()
        if existing is not None:
            return Duplicate(proposal_id=existing.pk)
        before = _server_current_value(server, field_key)
        kind = "mods" if field_key in ("mods.list", "mods") else (
            "date" if field_key.startswith("wipe.") else "scalar"
        )
        try:
            entries = diff_field(field_key, before, value, kind=kind)
        except (TypeError, ValueError) as exc:
            raise ValidationError({"value": str(exc)}) from exc
        if kind == "mods" and _fact_value(discovered_fact, "mentions_only", False):
            # Упоминание не подтверждает полноту списка или смену версии.
            entries = tuple(diff for diff in entries if diff.change_type == ADD)
        if not entries:
            raise ValidationError({"value": "Факт не изменяет данные сервера."})
        # Между ранней проверкой и INSERT другой worker мог сохранить тот же diff.
        proposal, created = ChangeProposal.objects.get_or_create(
            fingerprint=fingerprint,
            defaults={
                "server": server,
                "source_run_id": run_id if isinstance(run_id, int) else None,
                "base_version": server.version,
                "status": ChangeProposal.Status.PENDING,
            },
        )
        if not created:
            return Duplicate(proposal_id=proposal.pk)
        for position, diff in enumerate(entries):
            FieldDiff.objects.create(
                proposal=proposal,
                field_path=diff.field_path,
                change_type=diff.change_type,
                before_value=diff.before_value,
                after_value=diff.after_value,
                position=position,
            )
        return ProposalRef(proposal_id=proposal.pk, status=proposal.status)


def list_pending(server_id: int | None = None, filters: dict[str, Any] | None = None):
    """Вернуть ожидающие решения предложения с простой фильтрацией."""
    queryset = ChangeProposal.objects.filter(
        status__in=(ChangeProposal.Status.PENDING, ChangeProposal.Status.CONFLICTED)
    ).select_related("server", "source_run")
    if server_id is not None:
        queryset = queryset.filter(server_id=server_id)
    if filters:
        if filters.get("field_path"):
            queryset = queryset.filter(
                diffs__field_path=filters["field_path"]
            ).distinct()
        if filters.get("source_url"):
            queryset = queryset.filter(
                source_run_id__in=run_ids_for_source_url(filters["source_url"])
            )
    return queryset.order_by("-created_at", "-pk")


@dataclass(frozen=True, slots=True)
class ProposalSummary:
    proposal_id: int
    server_id: int
    source_run_id: int | None
    base_version: int
    status: str


@dataclass(frozen=True, slots=True)
class ProposalPage:
    items: tuple[ProposalSummary, ...]
    page: int
    page_size: int
    total: int
    total_pages: int
    has_previous: bool
    has_next: bool


def _pending_page(
    server_id: int | None = None,
    filters: dict[str, Any] | None = None,
    *,
    page: int = 1,
    page_size: int = 20,
) -> ProposalPage:
    for key, value in (("page", page), ("page_size", page_size)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ValidationError({key: "Ожидается положительное целое число."})
    if page_size > 100:
        raise ValidationError({"page_size": "Размер страницы не должен превышать 100."})
    rows = list_pending(server_id, filters).values_list(
        "pk", "server_id", "source_run_id", "base_version", "status"
    )
    total = rows.count()
    total_pages = (total + page_size - 1) // page_size
    start = (page - 1) * page_size
    items = tuple(
        ProposalSummary(*row) for row in rows[start : start + page_size]
    ) if start < total else ()
    return ProposalPage(
        items=items, page=page, page_size=page_size, total=total, total_pages=total_pages,
        has_previous=page > 1 and total > 0, has_next=page < total_pages,
    )


class ProposalService:
    """Публичный сервис ``moderation.ProposalService.v1``."""

    version = CONTRACT_VERSION
    propose_change = staticmethod(propose_change)
    list_pending = staticmethod(_pending_page)
    decide_proposal = staticmethod(decide_proposal)
    lock_field = staticmethod(lock_field)
    unlock_field = staticmethod(unlock_field)
    revert_decision = staticmethod(revert_decision)
    pending_count = staticmethod(pending_count)
    conflicted_count = staticmethod(conflicted_count)
