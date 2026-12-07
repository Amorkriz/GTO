"""Read an isolated WPK frame with the local scan/ocr template library."""
import importlib
import io
import os
from pathlib import Path
import re
import sys
import threading

from PIL import Image, ImageDraw, ImageFont
from hand_value import describe_hand

BASE = Path(__file__).resolve().parent
STREETS = {0: "preflop", 3: "flop", 4: "turn", 5: "river"}
STREET_LABELS = {"preflop": "翻牌前", "flop": "翻牌", "turn": "转牌", "river": "河牌"}
ACTIONS = {"fold": "弃牌", "check": "过牌", "call": "跟注", "raise": "加注", "bet": "下注",
           "allin": "全下", "all_in": "全下"}


class OcrUnavailable(Exception):
    pass


def read_labels(frame, boxes):
    """Check ranks and small action/amount labels in one on-device Vision request."""
    try:
        import numpy as np
        import Vision
        from Foundation import NSData
    except ImportError:
        return {}
    if not boxes:
        return {}
    tile_height = 96
    page = Image.new("L", (310, tile_height * len(boxes)), 255)
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(size=43)
    for index, (name, (x, y, right, bottom)) in enumerate(boxes.items()):
        ink = frame[y:bottom, x:right].min(axis=2).astype(float)
        rank = name.startswith("card")
        low, high = np.percentile(ink, [6, 95] if rank else [55, 99])
        pixels = np.clip((ink - low) * 255 / max(high - low, 1), 0, 255)
        if not rank:
            pixels = 255 - pixels
        scale = 3 if rank or name == "center" else 5
        tile = Image.fromarray(pixels.astype("uint8")).resize(
            (ink.shape[1] * scale, ink.shape[0] * scale), Image.Resampling.BICUBIC)
        top = index * tile_height
        if rank:
            # Give isolated digits an upright baseline; a lone 9 can look like a rotated 6.
            draw.text((10, top + 51), "Card", font=font, fill=0, anchor="ls")
        page.paste(tile, (124 if rank else 45, top + (9 if rank else 2)))
    buffer = io.BytesIO()
    page.save(buffer, format="PNG")
    data = buffer.getvalue()
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setRecognitionLanguages_(["en-US"])
    request.setUsesLanguageCorrection_(False)
    request.setMinimumTextHeight_(0.012)
    source = NSData.dataWithBytes_length_(data, len(data))
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(source, {})
    ok, _ = handler.performRequests_error_([request], None)
    if not ok:
        return {}
    names, readings = list(boxes), {}
    for observation in request.results():
        box = observation.boundingBox()
        index = int((1 - box.origin.y - box.size.height / 2) * len(names))
        candidate = observation.topCandidates_(1)[0]
        if not 0 <= index < len(names) or candidate.confidence() < .8:
            continue
        name, text = names[index], str(candidate.string()).strip()
        if name.startswith("card"):
            match = re.fullmatch(r"Card\s*(10|[2-9AJQK])", text, re.I)
            if match:
                readings[name] = match[1].upper()
        elif name == "center":
            if re.fullmatch(r"all\s*in", text, re.I):
                readings[name] = "all_in"
        elif re.fullmatch(r"[0-9]{1,5}", text):
            readings[name] = None if name in readings else int(text)
    return readings


class TableOCR:
    def __init__(self):
        self.lock = threading.Lock()
        self.engine = None

    def load(self):
        override = os.getenv("GTO_OCR_DIR")
        candidates = [Path(override).expanduser()] if override else [BASE.parent / "scan/ocr", BASE / ".local-ocr"]
        folder = next((p.resolve() for p in candidates if (p / "engine.py").is_file()), None)
        if folder is None:
            raise OcrUnavailable("未找到本地 WPK 识别器。请将 GTO_OCR_DIR 指向已有的 scan/ocr 目录。")
        try:
            import cv2
            import numpy
            from compact_cards import read_corner

            if str(folder.parent) not in sys.path:
                sys.path.insert(0, str(folder.parent))
            package = importlib.import_module(folder.name + ".engine")
            self.cards = importlib.import_module(folder.name + ".card_matcher")
            self.card_ink = importlib.import_module(folder.name + ".matcher_utils").card_ink
            self.read_corner = read_corner
            self.target_size = importlib.import_module(folder.name + ".config").FRAME_SIZE
            self.cv, self.np = cv2, numpy
            engine = package.GameStateExtractor()
            if len(engine.card_matcher.rank_templates) < 13 or len(engine.card_matcher.suit_templates) < 4:
                raise RuntimeError("Incomplete deck templates")
            self.engine = engine
        except (ImportError, OSError, RuntimeError) as error:
            raise OcrUnavailable("本地 OCR 依赖或模板未就绪，请检查 OpenCV 和 scan/ocr/templates。") from error

    def read(self, image):
        return self.inspect(image)[0]

    def inspect(self, image, continuous=False):
        with self.lock:
            if self.engine is None:
                self.load()
            w, h = self.target_size
            ratio = image.width / image.height
            # A browser tab can contain the same portrait table with wide side margins.
            if ratio > (w / h) * 1.12:
                table_width = round(image.height * w / h)
                left = (image.width - table_width) // 2
                image = image.crop((left, 0, left + table_width, image.height))
            normalized = image if image.size == (w, h) else image.resize((w, h), Image.Resampling.LANCZOS)
            frame = self.cv.cvtColor(self.np.asarray(normalized), self.cv.COLOR_RGB2BGR)
            # Each click is an independent frame. Never inherit a pot from a previous hand.
            self.engine.validator = type(self.engine.validator)()
            state = self.engine.extract(frame)
            reading = self.describe(frame, state, image)
            identities = {}
            if continuous:
                from seat_names import SeatNames
                package = self.cards.__package__
                if not hasattr(self, "names"):
                    self.names = SeatNames(importlib.import_module(package + ".config").REGIONS["players"])
                tag_actions = {}
                if state.screen_state.value in ("normal", "banner"):
                    if self.corner_layout:
                        self.align_seat_readings(frame, state)
                    identities, tag_actions = self.names.read(image, state.players)
                # Feed the same Vision-checked cards that the user sees to the existing tracker.
                Card = importlib.import_module(package + ".models").Card
                suits = {"♥": "h", "♦": "d", "♠": "s", "♣": "c"}
                def cards(value):
                    tokens = value.split()
                    if any(t[-1] not in suits for t in tokens):
                        return []
                    return [Card(t[:-1], suits[t[-1]]) for t in tokens]
                state.hero_cards = cards(reading["hero"])
                state.community_cards = cards(reading["board"])
                state.pot = int(reading["pot"]) if reading["pot"].isdigit() else None
                for player in state.players:
                    # The existing matcher calibrates fold separately from colored action badges.
                    # The temporal tracker still requires the label on two sampled frames.
                    threshold = .64 if player.action == "fold" else .78
                    if state.confidence.get(f"seat{player.seat}_action", 0) < threshold:
                        player.action = tag_actions.get(player.seat)
                reading["text"] = reading["text"].split("\n本帧可读座位", 1)[0] + self.seat_text(state.players)
            return reading, state, identities

    def align_seat_readings(self, frame, state):
        # In the compact-index skin the eight opponent labels sit about 5–6 px above
        # the original ROIs. Use the original calibrated matchers at both alignments.
        shifted = self.np.empty_like(frame)
        shifted[:6] = frame[:1]
        shifted[6:] = frame[:-6]
        readers = {"action":self.engine.action_matcher.recognize_player_action,
                   "chips":self.engine.digit_matcher.recognize_player_chips,
                   "bet":self.engine.digit_matcher.recognize_player_bet}
        for player in state.players:
            if not player.seat:
                continue
            for field, reader in readers.items():
                key = f"seat{player.seat}_{field}"
                old = getattr(player, field)
                if old is not None and state.confidence.get(key,0) >= .88:
                    continue
                value, score = reader(shifted, player.seat)
                floor = (.67 if value == "fold" else .80) if field == "action" else .86
                if value is not None and score >= floor and (old is None or value == old or score > state.confidence.get(key,0)+.06):
                    setattr(player, field, value)
                    state.confidence[key] = score

    def describe(self, frame, state, image):
        cw, ch = self.cards.CARD_SIZE
        available = list(state.available_actions)
        me = next((p for p in state.players if p.seat == 0), None)
        stack = me.chips if me else None
        slots = self.cards.HERO_CARD_SLOTS + self.cards.COMMUNITY_CARD_SLOTS
        paper = [self.cards.has_card_paper(frame[y:y + ch, x:x + cw]) for x, y in slots]
        boxes = {f"card{i}": (x+3, y+2, x+28, y+21) for i, (x, y) in enumerate(slots) if paper[i]}
        if "call" in available:
            boxes["call"] = (213, 559, 250, 574)
        if "raise" in available:
            boxes["center"] = (138, 536, 183, 563)
        if stack is None:
            boxes["stack"] = (141, 652, 181, 666)
        if state.pot is None:
            boxes["pot"] = (137, 203, 182, 219)
        clear_table = state.screen_state.value in ("normal", "banner")
        corners = {}
        matcher = self.engine.card_matcher
        if clear_table:
            detected = self.cards.detect_table_cards(frame)
            for i, (x, y) in enumerate(slots):
                rect = next((b for b in detected if abs(b[0] - x) <= 4 and abs(b[1] - y) <= 8), None)
                if rect is None:
                    continue
                corner = self.read_corner(frame, image, rect, self.card_ink, matcher)
                if corner:
                    corners[i] = corner[:2]
                    boxes[f"card{i}"] = corner[2]
                    paper[i] = True
        labels = read_labels(frame, boxes) if clear_table else {}
        self.corner_layout = len(corners) >= 2
        pot = state.pot if state.pot is not None else labels.get("pot")
        hero = []
        board = []
        if clear_table:
            matches = matcher.recognize_hero_cards(frame) + matcher.recognize_community_cards(frame)
            for i, (x, y) in enumerate(slots):
                if not paper[i]:
                    continue
                card = matches[i][0] if i < len(matches) else None
                label = labels.get(f"card{i}")
                if i in corners:
                    rank, value = corners[i]
                    value = value if label == rank else "?"
                elif label and (card is None or label != card.rank):
                    value = self.confirm_rank(frame[y:y + ch, x:x + cw], label)
                else:
                    value = str(card) if card else "?"
                (hero if i < 2 else board).append(value)
        valid_board = (len(board) in STREETS and paper[2:] == [i < len(board) for i in range(5)] and "?" not in board)
        distinct = len(set(hero + board)) == len(hero + board)
        street = STREETS.get(len(board), "unknown") if valid_board and distinct and len(hero) == 2 and "?" not in hero else "unknown"
        if "raise" in available:
            if labels.get("center") == "all_in":
                available[available.index("raise")] = "all_in"
            elif "check" in available and street in ("flop", "turn", "river"):
                available[available.index("raise")] = "bet"
        call = 0 if "check" in available else None
        problem = ""
        if not clear_table:
            problem = "当前画面有遮挡、动画或已摊牌，请截取行动按钮清晰的一帧。"
        elif len(hero) != 2 or "?" in hero:
            problem = "未识别出两张手牌。当前模板适配已校准的 WPK 竖屏牌桌，请检查选取范围或布局。"
        elif not valid_board or not distinct:
            problem = "公共牌仍在发牌、识别不完整或出现重复牌，请重新截取。"
        elif not ({"fold", "call"} <= set(available) or {"fold", "check"} <= set(available)) or len(available) < 3:
            problem = "尚未识别到完整的行动按钮，可能还没轮到你。"
        elif pot is None:
            problem = "未读清底池，请重新截取牌桌。"
        if not problem:
            if "call" in available:
                call = labels.get("call")
                if call is None and me and me.bet is not None:
                    bets = [p.bet for p in state.players if p.bet is not None]
                    call = max(bets) - me.bet
                if not call or call < 0:
                    call = None
                    problem = "已识别跟注按钮，但金额不清楚，请重新截取。"
            if stack is None:
                stack = labels.get("stack")
        made_hand = describe_hand(hero, board) if street in ("flop", "turn", "river") else ""
        line = [f"街道 {STREET_LABELS.get(street, '未知')}", "手牌 " + (" ".join(hero) or "未知"),
                "公共牌 " + (" ".join(board) or ("无" if street == "preflop" else "未知")),
                f"总底池（含本轮投入） {pot if pot is not None else '未知'}", f"待跟注 {call if call is not None else '未知'}"]
        if made_hand:
            line.append("成牌 " + made_hand)
        if stack is not None:
            line.append(f"我的后手 {stack}")
        line.append("可选 " + (" / ".join(ACTIONS[a] for a in available if a in ACTIONS) or "未知"))
        if not problem and pot and call:
            total = pot + call
            line.append(f"若本次跟注结束下注且可争全池，跟后底池 {total}，底池赔率门槛 {100 * call / total:.1f}%")
        text = "，".join(line) + self.seat_text(state.players)
        return {"hero": " ".join(hero), "board": " ".join(board), "street": street,
                "pot": str(pot) if pot is not None else "", "to_call": str(call) if call is not None else "",
                "actions": available, "made_hand": made_hand, "text": text, "problem": problem}

    @staticmethod
    def seat_text(players):
        seats = []
        for player in players:
            if player.seat == 0:
                continue
            if player.action == "fold":
                seats.append(f"{player.seat}号 弃牌")
                continue
            values = []
            if player.chips is not None:
                values.append(f"后手{player.chips}")
            if player.bet is not None:
                values.append(f"投入{player.bet}")
            if player.action in ACTIONS:
                values.append(ACTIONS[player.action])
            if values:
                seats.append(f"{player.seat}号 " + " ".join(values))
        return "\n本帧可读座位 " + " | ".join(seats) if seats else ""

    def confirm_rank(self, roi, label):
        """An independent text reading may break a close template tie, never override a clear conflict."""
        try:
            rank_ink, suit_ink, _, _ = self.cards.split_card_glyphs(roi)
        except ValueError:
            return "?"
        matcher = self.engine.card_matcher
        ranks = self.cards.rank_matches(rank_ink, matcher.rank_templates)
        suits = self.cards.rank_matches(suit_ink, matcher.suit_templates)
        suit_symbols = {"heart": "♥", "diamond": "♦", "spade": "♠", "club": "♣"}
        if suits[0][0] < matcher.suit_threshold or suits[0][0] - suits[1][0] < .025:
            return "?"
        for score, name, _ in ranks[:2]:
            if name == label and score >= matcher.rank_threshold and ranks[0][0] - score <= .06:
                return label + suit_symbols[suits[0][1]]
        return "?"
