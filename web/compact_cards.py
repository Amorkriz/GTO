"""Read WPK's deck with a small rank and suit in the upper-left corner."""
import cv2
import numpy as np


SYMBOLS = {"club": "♣", "spade": "♠", "diamond": "♦", "heart": "♥"}


def match_glyph(glyph, templates):
    scores = []
    for name, template in templates.items():
        height, width = template.shape
        scaled_width = max(1, round(glyph.shape[1] * height / glyph.shape[0]))
        scaled = cv2.resize(glyph, (scaled_width, height), interpolation=cv2.INTER_LINEAR)
        # Include both silhouettes' empty margins to distinguish clubs from spades.
        canvas_width = max(width, scaled_width) + 4
        sample = np.zeros((height + 4, canvas_width), np.uint8)
        reference = np.zeros_like(sample)
        left = (canvas_width - scaled_width) // 2
        sample[2:-2, left:left + scaled_width] = scaled
        left = (canvas_width - width) // 2
        reference[2:-2, left:left + width] = template
        sample = cv2.copyMakeBorder(sample, 1, 1, 1, 1, cv2.BORDER_CONSTANT)
        score = cv2.matchTemplate(sample, reference, cv2.TM_CCOEFF_NORMED).max()
        scores.append((float(score), name))
    scores.sort(reverse=True)
    return scores[0][1], scores[0][0], scores[0][0] - scores[1][0]


def read_corner(frame, image, bounds, card_ink, matcher):
    x, y, width, height = bounds
    try:
        ink, mask = card_ink(frame[y:y + height, x:x + width], inset=2)
    except ValueError:
        return None
    _, components, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    h, w = ink.shape
    # A compact card has a second, small suit immediately below the index.
    suits = [(area, i, px, py, bw, bh) for i, (px, py, bw, bh, area) in enumerate(stats[1:], 1)
             if .30*h < py + bh/2 < .58*h and px + bw/2 < .46*w
             and 4 <= bh <= 12 and 3 <= bw <= 14 and area >= 10]
    if not suits:
        return None
    _, index, sx, sy, sw, sh = max(suits)
    rank_mask = np.zeros_like(mask)
    for i, (px, py, bw, bh, _) in enumerate(stats[1:], 1):
        if py + bh <= sy and py < .2*h and px + bw < .60*w and 6 <= bh <= 15:
            rank_mask[components == i] = 255
    rx, ry, rw, rh = cv2.boundingRect(rank_mask)
    if not rw or not 6 <= rh <= 15:
        return None
    rank_ink = np.where(rank_mask, ink, 0)[ry:ry + rh, rx:rx + rw]
    rank, rank_score, rank_margin = match_glyph(rank_ink, matcher.rank_templates)
    small_suit = np.where(components == index, ink, 0)[sy:sy + sh, sx:sx + sw]
    suit, score, margin = match_glyph(small_suit, matcher.suit_templates)

    # At Retina resolution confirm the small suit from original pixels. The larger
    # illustration in a face card can span almost the whole right half of the paper.
    scale_x, scale_y = image.width / frame.shape[1], image.height / frame.shape[0]
    suit_ok = score >= .88 and margin >= .04
    if min(scale_x, scale_y) >= 1.5:
        left, top = x + sx + 2, y + sy + 2
        native = image.crop((round((left-1)*scale_x), round((top-1)*scale_y),
                             round((left+sw+1)*scale_x), round((top+sh+1)*scale_y)))
        low = np.asarray(native).min(axis=2).astype(np.float32)
        paper = max(1., float(np.percentile(low, 95)))
        native_ink = np.clip(255 - low * (255 / paper), 0, 255).astype(np.uint8)
        count, labels, parts, _ = cv2.connectedComponentsWithStats((native_ink > 110).astype(np.uint8), 8)
        suit_ok = False
        if count > 1:
            i = 1 + int(np.argmax(parts[1:, cv2.CC_STAT_AREA]))
            bx, by, bw, bh, _ = parts[i]
            glyph = np.where(labels == i, native_ink, 0)[by:by + bh, bx:bx + bw]
            native_suit, native_score, gap = match_glyph(glyph, matcher.suit_templates)
            suit_ok = native_suit == suit and score >= .86 and native_score >= .90 and gap >= .02

    rank_box = (x + rx + 1, y + ry + 1, x + rx + rw + 4, y + ry + rh + 3)
    value = rank + SYMBOLS[suit] if rank_score >= .80 and rank_margin >= .015 and suit_ok else "?"
    return rank, value, rank_box
