"""Orden de lectura compartido, estimado a partir de cajas de texto del documento."""


def _projection_gap(blocks, axis):
    intervals = sorted((block["bbox"][axis], block["bbox"][axis + 2]) for block in blocks)
    end = intervals[0][1]
    best = (0, None)
    for start, stop in intervals[1:]:
        if start - end > best[0]:
            best = (start - end, (start + end) / 2)
        end = max(end, stop)
    return best


def order_blocks(blocks, depth=0):
    if len(blocks) <= 1:
        return blocks
    if depth >= 40:
        return sorted(blocks, key=lambda block: (block["bbox"][1], block["bbox"][0]))
    x_gap, x_cut = _projection_gap(blocks, 0)
    y_gap, y_cut = _projection_gap(blocks, 1)
    if max(x_gap, y_gap) < 3:
        return sorted(blocks, key=lambda block: (block["bbox"][1], block["bbox"][0]))
    axis, cut = (0, x_cut) if x_gap > y_gap else (1, y_cut)
    before = [block for block in blocks if block["bbox"][axis + 2] <= cut]
    after = [block for block in blocks if block["bbox"][axis] >= cut]
    if not before or not after or len(before) + len(after) != len(blocks):
        return sorted(blocks, key=lambda block: (block["bbox"][1], block["bbox"][0]))
    return order_blocks(before, depth + 1) + order_blocks(after, depth + 1)
