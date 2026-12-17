"""Точка интеграции каталога с будущим ``monitoring.StatusReader.v1``.

Модуль ``monitoring`` ещё не реализован, поэтому адаптер честно возвращает
``None``: карточка показывает «нет данных», а не вымышленные нули.
"""

from __future__ import annotations

from apps.catalog.reader import MonitoringInfo


def get_monitoring_info(server_id: int) -> MonitoringInfo | None:
    """Вернуть блок мониторинга опубликованного сервера или ``None``."""
    return None
