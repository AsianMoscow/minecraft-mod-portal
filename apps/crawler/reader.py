"""Контракт чтения истории обходов без доступа к содержимому фактов."""

from collections.abc import Iterable

from apps.crawler.models import DiscoveredFact


def source_urls_by_run(run_ids: Iterable[int]) -> dict[int, list[str]]:
    """Фактические страницы обходов, по одному URL независимо от числа фактов."""
    rows = (
        DiscoveredFact.objects.filter(run_id__in=run_ids)
        .order_by("run_id", "source_url")
        .values_list("run_id", "source_url")
        .distinct()
    )
    result: dict[int, list[str]] = {}
    for run_id, url in rows:
        result.setdefault(run_id, []).append(url)
    return result


def run_ids_for_source_url(source_url: str):
    """Ленивый подзапрос по фактическому URL после перенаправлений."""
    return DiscoveredFact.objects.filter(source_url=source_url).order_by().values_list(
        "run_id", flat=True
    )
