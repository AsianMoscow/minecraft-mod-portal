from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.core import health


@require_GET
def home(request):
    return render(request, "core/home.html")


@require_GET
def live(request):
    return JsonResponse({"status": "ok"})


@require_GET
def ready(request):
    checks = {
        "database": health.check_database(),
        "redis": health.check_redis(),
    }
    if all(checks.values()):
        return JsonResponse({"status": "ready", "checks": checks})
    return JsonResponse({"status": "not_ready", "checks": checks}, status=503)
