"""Контракт чтения истории обходов без доступа к содержимому фактов."""

from apps.crawler.models import DiscoveredFact


def run_ids_for_source_url(source_url: str):
    """Ленивый подзапрос по фактическому URL после перенаправлений."""
    return DiscoveredFact.objects.filter(source_url=source_url).order_by().values_list(
        "run_id", flat=True
    )
