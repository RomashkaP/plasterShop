import re

from django import template


register = template.Library()
EMPHASIS = re.compile(r'(?<!\*)\*\*([^*\r\n]+)\*\*(?!\*)|(?<!\*)\*([^*\r\n]+)\*(?!\*)')


@register.filter
def emphasis_parts(text):
    parts = []
    start = 0
    for match in EMPHASIS.finditer(text):
        parts.append(('plain', text[start:match.start()]))
        parts.append(('strong', match[1]) if match[1] is not None else ('em', match[2]))
        start = match.end()
    parts.append(('plain', text[start:]))
    return parts


@register.filter
def paragraphs(text):
    return re.split(r'\n(?:[^\S\n]*\n)+', text.replace('\r\n', '\n').replace('\r', '\n'))


@register.filter
def list_lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]
