"""Публичные действия сообщества на странице сервера: отзывы и жалобы."""

from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.catalog.reader import NotFound as CatalogNotFound
from apps.catalog.reader import ServerReader
from apps.catalog.views import build_server_detail_context
from apps.community.models import Report, Review
from apps.community.services import (
    DuplicateReview,
    NotFound,
    RateLimited,
    add_review,
    get_review_for_user,
    report_content,
    update_review,
)


def _validation_message(exc: ValidationError) -> str:
    return " ".join(str(item) for item in exc.messages)


def _published_server(slug: str):
    try:
        return ServerReader.get_server_detail(slug)
    except CatalogNotFound as exc:
        raise Http404("Сервер не найден.") from exc


def _require_signed_in(request: HttpRequest) -> None:
    if not request.user.is_authenticated or not request.user.is_active:
        raise PermissionDenied("Требуется вход активного пользователя.")


def _parse_rating(raw: object) -> object:
    if not isinstance(raw, str):
        return raw
    value = raw.strip()
    if value.isascii() and value.isdigit():
        return int(value)
    return value


def _render_error(
    request: HttpRequest,
    slug: str,
    *,
    status: int = 400,
    review_error: str = "",
    report_error: str = "",
    review_form: dict[str, object] | None = None,
    retry_after: int | None = None,
) -> HttpResponse:
    context = build_server_detail_context(
        request,
        slug,
        review_error=review_error,
        report_error=report_error,
        review_form=review_form,
    )
    response = render(request, "catalog/server_detail.html", context, status=status)
    if retry_after is not None:
        response["Retry-After"] = str(retry_after)
    return response


@require_POST
def submit_review(request: HttpRequest, slug: str) -> HttpResponse:
    """Создать новый отзыв или изменить собственный; всегда через сервисы."""
    _require_signed_in(request)
    detail = _published_server(slug)
    raw_rating = request.POST.get("rating", "")
    body = request.POST.get("body", "")
    form_values = {"rating": raw_rating if isinstance(raw_rating, str) else "", "body": body}
    try:
        own_review = get_review_for_user(request.user, detail.id)
        rating = _parse_rating(raw_rating)
        if own_review is not None:
            update_review(request.user, own_review.id, rating, body)
            success_message = "Изменения сохранены: отзыв снова отправлен на модерацию."
        else:
            add_review(request.user, detail.id, rating, body)
            success_message = "Отзыв отправлен на модерацию."
    except ValidationError as exc:
        return _render_error(
            request,
            slug,
            status=400,
            review_error=_validation_message(exc),
            review_form=form_values,
        )
    except DuplicateReview:
        return _render_error(
            request,
            slug,
            status=409,
            review_error="Отзыв уже существует. Обновите страницу и попробуйте ещё раз.",
            review_form=form_values,
        )
    except RateLimited as exc:
        return _render_error(
            request,
            slug,
            status=429,
            review_error="Слишком часто: попробуйте позже.",
            review_form=form_values,
            retry_after=exc.retry_after_seconds,
        )
    except NotFound as exc:
        raise Http404("Сервер не найден.") from exc
    messages.success(request, success_message)
    return redirect(f"{reverse('server-detail', kwargs={'slug': slug})}#soobshchestvo")


@require_POST
def submit_report(request: HttpRequest, slug: str) -> HttpResponse:
    """Отправить жалобу на опубликованный отзыв этого сервера."""
    _require_signed_in(request)
    detail = _published_server(slug)
    target_type = request.POST.get("target_type", "")
    target_raw = request.POST.get("target_id", "")
    reason = request.POST.get("reason", "")
    try:
        if target_type != Report.TargetType.REVIEW:
            raise ValidationError("Жалоба поддерживается только для отзывов.")
        if not isinstance(target_raw, str) or not target_raw.strip().isdigit():
            raise ValidationError("Некорректный отзыв для жалобы.")
        target_id = int(target_raw.strip())
        if target_id < 1 or not Review.objects.filter(
            pk=target_id,
            server_id=detail.id,
            moderation_state="approved",
        ).exists():
            raise ValidationError("Опубликованный отзыв на этом сервере не найден.")
        report_content(request.user, target_type, target_id, reason)
    except ValidationError as exc:
        return _render_error(
            request,
            slug,
            status=400,
            report_error=_validation_message(exc),
        )
    except RateLimited as exc:
        return _render_error(
            request,
            slug,
            status=429,
            report_error="Слишком много жалоб: попробуйте позже.",
            retry_after=exc.retry_after_seconds,
        )
    except NotFound as exc:
        raise Http404("Отзыв не найден.") from exc
    messages.success(request, "Жалоба отправлена на рассмотрение.")
    return redirect(f"{reverse('server-detail', kwargs={'slug': slug})}#soobshchestvo")
