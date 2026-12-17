"""HTTP-точка постановки задания экспорта (только администратор)."""

from __future__ import annotations

from django.http import JsonResponse
from django.views.decorators.http import require_POST

from apps.accounts.permissions import permission_required
from apps.backup.exporter import request_export


@permission_required("backup.export")
@require_POST
def request_export_view(request):
    job = request_export(request.user)
    return JsonResponse(
        {
            "id": job.id,
            "status": job.status,
            "created": job.created,
            "requested_at": job.requested_at.isoformat(),
            "has_archive": job.has_archive,
        },
        status=202,
    )
