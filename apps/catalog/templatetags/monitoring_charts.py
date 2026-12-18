"""Геометрия доступных SVG-графиков мониторинга без выдуманных значений."""

from __future__ import annotations

from django import template
from django.utils import dateformat

register = template.Library()

_WIDTH = 640.0
_HEIGHT = 190.0
_PAD_LEFT = 34.0
_PAD_RIGHT = 10.0
_PAD_TOP = 14.0
_PAD_BOTTOM = 28.0


def _time_label(value) -> str:
    return f"{dateformat.format(value, 'Y-m-d H:i')} UTC"


@register.filter
def monitoring_chart(series):
    """Подготовить столбцы графика только для реально известных значений.

    Пропуски (``players_online is None``) не рисуются и не заменяются нулём.
    Возвращается ``None`` для пустой серии, чтобы шаблон показал пустое
    состояние.
    """
    if not series:
        return None

    values = [
        point.players_online
        for point in series
        if point.players_online is not None
    ]
    if not values:
        return {"has_values": False, "bars": [], "width": int(_WIDTH), "height": int(_HEIGHT)}

    scale_max = max(values)
    if scale_max <= 0:
        scale_max = 1
    plot_width = _WIDTH - _PAD_LEFT - _PAD_RIGHT
    plot_height = _HEIGHT - _PAD_TOP - _PAD_BOTTOM
    baseline = _PAD_TOP + plot_height

    start = series[0].checked_at
    end = series[-1].checked_at
    span = (end - start).total_seconds()
    count = len(series)
    bar_width = max(2.0, min(18.0, plot_width / max(count, 1) * 0.72))

    bars = []
    for index, point in enumerate(series):
        if point.players_online is None:
            continue
        if span > 0:
            x_center = _PAD_LEFT + plot_width * (
                (point.checked_at - start).total_seconds() / span
            )
        elif count == 1:
            x_center = _PAD_LEFT + plot_width / 2
        else:
            x_center = _PAD_LEFT + plot_width * (index / (count - 1))
        height = plot_height * point.players_online / scale_max
        label = f"{_time_label(point.checked_at)}: {point.players_online}"
        if point.players_max is not None:
            label += f" / {point.players_max}"
        bars.append(
            {
                "x": round(x_center - bar_width / 2, 1),
                "y": round(baseline - height, 1),
                "width": round(bar_width, 1),
                "height": round(height, 1),
                "label": label,
            }
        )

    return {
        "has_values": True,
        "bars": bars,
        "width": int(_WIDTH),
        "height": int(_HEIGHT),
        "baseline": round(baseline, 1),
        "axis_left": round(_PAD_LEFT, 1),
        "axis_right": round(_WIDTH - _PAD_RIGHT, 1),
        "axis_top": round(_PAD_TOP, 1),
        "max_label": str(max(values)),
        "first_label": _time_label(start),
        "last_label": _time_label(end),
    }
