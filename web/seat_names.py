"""Read only the eight public seat labels, locally, keeping uncertain text unbound."""
import hashlib
import io
import re
import unicodedata

from PIL import Image, ImageOps
from opponents import account_id


ACTION_WORDS = {"弃牌", "下注", "跟注", "过牌", "让牌", "加注", "全下", "全押", "等待",
                "坐下", "空位", "留座", "小盲", "大盲", "allin", "check", "raise", "fold", "call", "bet"}
LABEL_ACTION = {"弃牌":"fold", "下注":"bet", "跟注":"call", "过牌":"check", "让牌":"check",
                "加注":"raise", "全下":"allin", "全押":"allin", "allin":"allin"}


def identity(text):
    text = " ".join(unicodedata.normalize("NFKC", text).strip().split())
    match = re.fullmatch(r"(?:WPK\s*)?(?:UID|ID|账号|玩家ID)\s*[:#]?\s*([A-Za-z0-9_.-]{2,48})", text, re.I)
    if match and account_id(match[1]):
        return (match[1], match[1])
    if (not 2 <= len(text) <= 32 or text.replace(" ", "").casefold() in ACTION_WORDS
            or re.fullmatch(r"(跟注|加注|下注|弃牌|过牌|让牌|全下|全押)\s*[\d.,]*", text)
            or text.casefold() in {"sb","bb","btn","utg","sit out"}
            or any(s in text for s in ("..", "…", "*", "•", "●", "�"))
            or not any(c.isalnum() for c in text) or re.fullmatch(r"[\d.,+\s]{1,4}", text)):
        return None
    return (text, "")


class SeatNames:
    def __init__(self, regions):
        self.regions = regions
        self.cache = {}

    def read(self, image, players):
        # Names are covered by most action badges. A folded seat can still show its name.
        todo, out, actions = {}, {}, {}
        for player in players:
            seat = player.seat
            if not seat or player.action not in (None, "fold"):
                continue
            x, y, right, bottom = self.regions[seat]["action"]
            sx, sy = image.width / 318, image.height / 701
            box = (max(0, round((x-10)*sx)), round((y-7)*sy),
                   min(image.width, round((right+6)*sx)), round((bottom-2)*sy))
            tile = image.crop(box).convert("L")
            digest = hashlib.blake2s(tile.tobytes(), digest_size=12).digest()
            cached = self.cache.get(seat)
            if cached and cached[0] == digest:
                if cached[1] is not None:
                    out[seat] = cached[1]
                if cached[2]:
                    actions[seat] = cached[2]
                continue
            todo[seat] = (digest, tile)
        if not todo:
            return out, actions
        try:
            import Vision
            from Foundation import NSData
        except ImportError:
            return out, actions
        row_h = 92
        sheet = Image.new("L", (270, row_h*len(todo)), 0)
        seats = list(todo)
        for i, (_, tile) in enumerate(todo.values()):
            tile = ImageOps.autocontrast(tile).resize((244, 78), Image.Resampling.BICUBIC)
            sheet.paste(tile, (12, i*row_h + 7))
        buf = io.BytesIO()
        sheet.save(buf, "PNG")
        data = buf.getvalue()
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setRecognitionLanguages_(["zh-Hans", "en-US"])
        request.setUsesLanguageCorrection_(False)
        request.setMinimumTextHeight_(0.008)
        src = NSData.dataWithBytes_length_(data, len(data))
        ok, _ = Vision.VNImageRequestHandler.alloc().initWithData_options_(src, {}).performRequests_error_([request], None)
        if not ok:
            return out, actions
        candidates = {seat: [] for seat in seats}
        action_labels = {seat: set() for seat in seats}
        for obs in request.results():
            rect = obs.boundingBox()
            idx = int((1 - rect.origin.y - rect.size.height/2) * len(seats))
            if not 0 <= idx < len(seats):
                continue
            value = obs.topCandidates_(1)[0]
            # Exclude clipped text, decorations and readings on the row boundary.
            if rect.origin.x > .035 and rect.origin.x+rect.size.width < .965:
                text = unicodedata.normalize("NFKC", str(value.string())).replace(" ", "")
                verb = LABEL_ACTION.get(text.casefold())
                if verb and value.confidence() >= .30:
                    action_labels[seats[idx]].add(verb)
                parsed = identity(str(value.string()))
                # Vision often assigns 0.3 to Chinese nicknames, even when repeated.
                # These get a seat-scoped provisional record. Actual IDs need much stronger evidence.
                if parsed and value.confidence() >= (.9 if parsed[1] else .30):
                    candidates[seats[idx]].append(parsed)
        for seat, choices in candidates.items():
            verbs = action_labels[seat]
            result = choices[0] if len(choices) == 1 and not verbs else None
            verb = next(iter(verbs)) if len(verbs) == 1 and not choices else None
            self.cache[seat] = (todo[seat][0], result, verb)
            if result:
                out[seat] = result
            if verb:
                actions[seat] = verb
        return out, actions
