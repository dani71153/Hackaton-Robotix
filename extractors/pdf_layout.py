"""Bloques y líneas del PDF con tipografía y offsets verificables."""

from collections import Counter
import re


def _bold(span, encoded_font_names):
    return bool(span.get('flags', 0) & 16 or encoded_font_names and re.search(r'(?:bold|semibold|demi|\.B(?:I)?$)', span.get('font', ''), re.I))


def extract_layout(page, text_flags, *, encoded_font_names=False):
    layout = page.get_text("dict", flags=text_flags)
    blocks = []
    for source in layout.get("blocks", []):
        if source.get("type") != 0:
            continue
        text = ""
        lines = []
        for line in source.get("lines", []):
            spans = line.get("spans", [])
            line_text = "".join(span.get("text", "") for span in spans)
            sizes = Counter()
            bold_characters = 0
            for span in spans:
                weight = len(span.get("text", ""))
                sizes[round(span.get("size", 0), 2)] += weight
                if _bold(span, encoded_font_names):
                    bold_characters += weight
            start = len(text)
            text += line_text + "\n"
            lines.append({
                "texto": line_text,
                "bbox": list(line["bbox"]),
                "inicio_caracter": start,
                "fin_caracter": len(text),
                "tamano": sizes.most_common(1)[0][0] if sizes else 0,
                "negrita": bold_characters > len(line_text) / 2,
                "fuentes": sorted({span.get("font", "") for span in spans}),
            })
        blocks.append({"bbox": list(source["bbox"]), "texto": text, "indice_pdf": source.get("number"), "lineas": lines})
    return sorted(blocks, key=lambda block: (block["bbox"][1], block["bbox"][0]))
