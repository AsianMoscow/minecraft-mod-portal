from django import template
from django.utils.safestring import mark_safe

from apps.knowledge.render import render_markdown as render_markdown_html

register = template.Library()


@register.filter(name="render_markdown")
def render_markdown(value):
    """Вернуть очищенный HTML статьи; санитайзер уже отработал."""
    return mark_safe(render_markdown_html(value))
