"""Presentación de texto y tablas para una terminal de ancho variable."""

import os
import re
import shutil
import sys
import textwrap

from structure.document_layout import order_blocks as _order_blocks
from structure.page_reading import is_drop_cap, reading_chunks, text_blocks


def is_interactive():
    return sys.stdin.isatty() and sys.stdout.isatty()


def clear_screen():
    """Limpia la pantalla interactiva; conserva las salidas redirigidas."""
    if not is_interactive():
        return
    if os.name == 'nt':
        os.system('cls')
    else:
        print('\033[2J\033[H', end='', flush=True)


def pause_screen():
    """Da tiempo para leer un resultado antes de volver a otro menú."""
    if is_interactive():
        input('\nEnter para volver: ')


def terminal_width(max_width=100):
    available = max(1, shutil.get_terminal_size(fallback=(100, 30)).columns - 2)
    return min(max_width, available) if max_width is not None else available


def wrap_text(text, width=None, indent=""):
    width = width or terminal_width()
    indent = indent[:max(0, width - 1)]
    return textwrap.fill(
        " ".join(str(text).split()),
        width=width,
        initial_indent=indent,
        subsequent_indent=indent,
        break_long_words=True,
        break_on_hyphens=False,
    )


def format_lines(text, width=None):
    width = width or terminal_width()
    lines = []
    for line in str(text).splitlines():
        indent = " " * min(len(line) - len(line.lstrip()), 4)
        lines.append(wrap_text(line, width, indent) if line.strip() else "")
    return "\n".join(lines)


def print_wrapped(text=""):
    print(format_lines(text))


def panel(title, body="", width=None, *, row_separators=False):
    """Caja de lectura ajustada al ancho de la terminal."""
    width = width or terminal_width()
    if width < 12:
        return format_lines(f"{title}\n{body}", width)
    inner = width - 4
    lines = ["┌" + "─" * (width - 2) + "┐"]
    lines.extend("│ " + line.ljust(inner) + " │" for line in wrap_text(title, inner).splitlines())
    if body:
        lines.append("├" + "─" * (width - 2) + "┤")
        for row_index, source_line in enumerate(str(body).splitlines()):
            if row_separators and row_index:
                lines.append("├" + "─" * (width - 2) + "┤")
            wrapped = wrap_text(source_line, inner).splitlines() or [""]
            lines.extend("│ " + line.ljust(inner) + " │" for line in wrapped)
    lines.append("└" + "─" * (width - 2) + "┘")
    return "\n".join(lines)


def _paragraphs(text):
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        lines = [" ".join(line.split()) for line in paragraph.splitlines() if line.strip()]
        if not lines:
            continue
        # Conserva encabezados breves que comparten bloque con un párrafo largo.
        if (
            len(lines) > 1 and len(lines[0]) <= 45 and len(lines[1]) > 55
            and not lines[0].endswith((".", ",", ";", "-", ":"))
        ):
            yield lines.pop(0)
        yield " ".join(lines)


def pdf_reading_text(page, width=None):
    width = width or terminal_width()
    blocks = page.get("bloques") or []
    valid, unpositioned = [], []
    for block in blocks:
        if not block.get("texto", "").strip():
            continue
        bbox = block.get("bbox")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4 and all(isinstance(value, (int, float)) for value in bbox):
            valid.append(block)
        else:
            unpositioned.append(block)
    chunks = reading_chunks(page)
    ordered = text_blocks(page, chunks) if chunks is not None else _order_blocks(valid) + unpositioned
    texts = []
    index = 0
    while index < len(ordered):
        block = ordered[index]
        text = block["texto"]
        if index + 1 < len(ordered):
            following = ordered[index + 1]
            initial, continuation = text.strip(), following["texto"].lstrip()
            if block.get('region_id') == following.get('region_id') and is_drop_cap(block, following):
                # Una capitular puede ser un bloque separado del resto de la palabra.
                text = initial + continuation
                index += 1
        texts.append(text)
        index += 1
    if not texts:
        texts = [page.get("texto") or ""]
    paragraphs = [wrap_text(paragraph, width) for text in texts for paragraph in _paragraphs(text)]
    return "\n\n".join(paragraphs)


def format_table(headers, rows, width=None):
    """Ajusta celdas en varias líneas; usa fichas si las columnas no caben."""
    width = width or terminal_width()
    columns = len(headers)
    cells = [["NULL" if cell is None else str(cell) for cell in row] for row in rows]
    cells = [row + [""] * (columns - len(row)) for row in cells]
    if not columns:
        return ""
    available = width - (3 * columns + 1)
    if available < columns * 5:
        sections = []
        for number, row in enumerate(cells, start=1):
            sections.append(wrap_text(f"Fila {number}", width))
            sections.extend(wrap_text(f"{header}: {cell}", width, "  ") for header, cell in zip(headers, row))
            sections.append("")
        return "\n".join(sections).rstrip()

    desired = [max(len(str(header)), *(len(" ".join(row[index].split())) for row in cells)) if cells else len(str(header)) for index, header in enumerate(headers)]
    widths = [min(5, size) or 1 for size in desired]
    while sum(widths) < available:
        pending = [column for column in range(columns) if widths[column] < desired[column]]
        if not pending:
            break
        index = min(pending, key=lambda column: widths[column])
        widths[index] += 1
    separator = "+" + "+".join("-" * (size + 2) for size in widths) + "+"
    result = [separator]
    for row_index, row in enumerate([list(map(str, headers)), *cells]):
        wrapped = [wrap_text(cell, size).splitlines() or [""] for cell, size in zip(row, widths)]
        for line_index in range(max(map(len, wrapped))):
            result.append("| " + " | ".join(
                (lines[line_index] if line_index < len(lines) else "").ljust(size)
                for lines, size in zip(wrapped, widths)
            ) + " |")
        if row_index == 0:
            result.append(separator)
    result.append(separator)
    return "\n".join(result)
