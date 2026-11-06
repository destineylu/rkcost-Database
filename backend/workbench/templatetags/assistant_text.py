"""Renders the assistant's plain-text answer: paragraphs, "- " lists, "|" tables and **bold**."""
import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()
BOLD = re.compile(r'\*\*(.+?)\*\*')
# [名称](/suppliers/...) links to this site's own supplier, contract, search and price pages only.
LINK = re.compile(r'\[([^\]\n]{1,80})\]\((/(?:suppliers|contract-search|prices|price-candidates)/[^\s()"<>]*)\)')


def inline(text):
    return LINK.sub(r'<a href="\2">\1</a>', BOLD.sub(r'<strong>\1</strong>', escape(text)))


def table(lines):
    rows = [[c.strip() for c in line.strip().strip('|').split('|')] for line in lines]
    rows = [r for r in rows if not all(re.fullmatch(r':?-{2,}:?', c) or not c for c in r)]
    if not rows:
        return ''
    head = ''.join(f'<th>{inline(c)}</th>' for c in rows[0])
    body = ''.join('<tr>' + ''.join(f'<td>{inline(c)}</td>' for c in r) + '</tr>' for r in rows[1:])
    return f'<div class="table-scroll"><table class="compact-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


@register.filter
def answer_html(text):
    output, block, kind = [], [], None

    def flush():
        nonlocal block, kind
        if block:
            if kind == 'table':
                output.append(table(block))
            elif kind == 'list':
                output.append('<ul>' + ''.join(f'<li>{inline(x)}</li>' for x in block) + '</ul>')
            else:
                output.append('<p>' + '<br>'.join(inline(x) for x in block) + '</p>')
        block, kind = [], None

    for line in str(text or '').splitlines():
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        if stripped.startswith('#'):
            flush()
            output.append(f'<h4>{inline(stripped.lstrip("#").strip())}</h4>')
            continue
        this = 'table' if stripped.startswith('|') else 'list' if re.match(r'^([-*•]|\d+[.、])\s', stripped) else 'text'
        if this != kind:
            flush()
            kind = this
        block.append(re.sub(r'^([-*•])\s+', '', stripped) if this == 'list' else stripped)
    flush()
    return mark_safe(''.join(output))


@register.filter
def basename(path):
    return re.split(r'[\\/]', str(path or ''))[-1]
