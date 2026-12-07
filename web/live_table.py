"""Continuous local acquisition, hand tracking and one analysis per confirmed hero turn."""
import base64
from copy import copy
import importlib
import io
import logging
from pathlib import Path
import sqlite3
import sys
import threading
import time
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image
from opponents import STREETS
from table_ocr import TableOCR

sys.path.append(str(Path(__file__).resolve().parents[1]))
from scan.frame_dedup import DeduplicateManager

PERIOD = .25
GAP_SECONDS = 3


class FrameFilter:
    def __init__(self, regions):
        self.coarse = DeduplicateManager(threshold=2)
        self.last = None
        self.boxes = [(65, 309, 251, 380), (118, 576, 199, 640), (115, 193, 205, 247),
                      (70, 548, 107, 578), (137, 531, 182, 563), (211, 548, 252, 577)]
        for seat in regions:
            self.boxes.extend(seat[k] for k in ("chips", "bet", "fold"))
            x, y, right, bottom = seat["action"]
            self.boxes.append((x-10, y-7, right+6, bottom))

    def duplicate(self, image):
        width, height = image.size
        if width / height > (318/701)*1.12:
            w = round(height*318/701)
            left = (width-w)//2
            image = image.crop((left, 0, left+w, height))
        normalized = image.resize((318,701), Image.Resampling.LANCZOS)
        similar = self.coarse.is_duplicate(normalized.crop((8,79,311,680)))
        # A single changed digit or suit is smaller than a full-table perceptual hash bit.
        pixels = np.asarray(normalized)
        if similar and self.last is not None:
            # Ignore mirroring codec noise and animations around the buttons. Compare
            # against the last processed frame so slow drift cannot conceal a changed label.
            delta = cv2.absdiff(self.last, pixels).max(axis=2)
            for x, y, right, bottom in self.boxes:
                tile = delta[y:bottom, x:right]
                if np.count_nonzero(tile >= 24) >= 4 or np.count_nonzero(tile >= 65) >= 2:
                    break
            else:
                return True
        self.last = pixels
        return False


class LiveRun:
    def __init__(self, source, owner, analyzer, store, capture, auto=True):
        self.id = str(uuid4())
        self.source, self.owner = source, owner
        self.analyzer, self.store, self.capture = analyzer, store, capture
        self.ocr = TableOCR()
        self.ocr.load()
        package = self.ocr.cards.__package__
        self.tracker = importlib.import_module(package + ".hand_tracker").HandTracker()
        self.turn = importlib.import_module(package + ".turn_detector").TurnDetector()
        self.filter = FrameFilter(importlib.import_module(package + ".config").REGIONS["players"])
        self.lock, self.ingest_lock = threading.RLock(), threading.Lock()
        self.stop, self.work = threading.Event(), threading.Event()
        self.auto, self.decision = auto, None
        self.in_flight = None
        self.frames = self.duplicates = self.recognized = self.sequence = 0
        self.last_time = self.preview_time = 0
        self.last_good = time.monotonic()
        self.preview = self.observation = None
        self.size = None
        self.error = ""
        self.hand, self.last_saved = None, None
        self.names, self.name_streak, self.ambiguous = {}, {}, set()
        self.labels, self.counts, self.folded, self.owed = {}, {}, set(), set()
        self.number_reads, self.confirmed_numbers = {}, {}
        self.pair, self.pair_count = (), 0
        self.stable_key, self.stable_count, self.no_buttons = None, 0, 0
        self.gap, self.baseline, self.showdown = False, True, False

    def start(self):
        threading.Thread(target=self.model_loop, name="gto-turn-advice", daemon=True).start()
        threading.Thread(target=self.capture_loop, name="gto-table-watch", daemon=True).start()

    def close(self):
        self.stop.set()
        self.work.set()
        with self.lock:
            self.clear_decision()
            self.cancel_in_flight()
            if self.hand:
                self.store.finish(self.hand["id"], "停止采集")

    def clear_decision(self):
        if self.decision and self.decision["phase"] == "queued":
            self.analyzer.cancel(self.decision["id"])
        self.decision = None

    def cancel_in_flight(self):
        if self.in_flight is not None:
            self.analyzer.cancel(self.in_flight["id"])
            self.in_flight = None

    def mark_gap(self, message):
        with self.lock:
            if self.stop.is_set():
                return
            self.error = message
            if self.gap:
                return
            self.gap, self.baseline = True, True
            self.owed.clear()
            self.name_streak.clear()
            self.labels.clear()
            self.number_reads.clear()
            self.stable_key, self.stable_count = None, 0
            self.clear_decision()
            if self.hand:
                self.hand["interrupted"] = 1
                self.store.save(self.hand, {}, [])

    def capture_loop(self):
        while not self.stop.is_set():
            before = time.monotonic()
            try:
                if self.source == "mirror":
                    self.ingest(self.capture())
                elif before-self.last_good > GAP_SECONDS:
                    self.mark_gap("等待网页牌桌画面，已标记采集间断。")
            except Exception as exc:
                self.mark_gap(str(exc) or "读取牌桌失败，正在重试。")
            self.stop.wait(max(.05, PERIOD-(time.monotonic()-before)))

    def ingest(self, image, sequence=None):
        with self.ingest_lock:
            if self.stop.is_set() or (sequence is not None and sequence <= self.sequence):
                return
            if sequence is not None:
                self.sequence = sequence
            now = time.monotonic()
            if now-self.last_good > GAP_SECONDS:
                self.mark_gap("采集出现间断。")
            duplicate = self.filter.duplicate(image) and self.observation is not None
            if not duplicate:
                start = time.monotonic()
                reading, state, names = self.ocr.inspect(image, continuous=True)
                reading["seconds"] = round(time.monotonic()-start, 3)
                self.observation = (reading, state, names)
            if self.source == "mirror" and now-self.preview_time >= 1:
                thumb = image.copy()
                thumb.thumbnail((560, 780))
                buf = io.BytesIO()
                thumb.save(buf, "JPEG", quality=76)
                preview = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
            else:
                preview = None
            with self.lock:
                if self.stop.is_set():
                    return
                if preview is not None:
                    self.preview, self.preview_time = preview, now
                self.frames += 1
                self.duplicates += int(duplicate)
                self.recognized += int(not duplicate)
                self.last_time, self.last_good, self.error = time.time(), now, ""
                self.size = image.size
                self.advance(*self.observation)

    def start_hand(self, number, reading):
        if self.hand:
            self.store.finish(self.hand["id"], "换手")
        self.clear_decision()
        self.turn.reset()
        self.stable_key, self.stable_count, self.no_buttons = None, 0, 0
        self.names, self.name_streak, self.ambiguous = {}, {}, set()
        self.counts, self.owed, self.folded = {}, set(), set()
        self.number_reads, self.confirmed_numbers = {}, {}
        self.baseline, self.showdown = True, False
        self.hand = {"id": f"{self.id}/{number}", "run": self.id, "number": number,
                     "started": time.time(), "hero": reading["hero"], "board":"", "street":"preflop",
                     "pot":"", "interrupted": int(number == 1 or self.gap or reading["street"] != "preflop")}
        self.last_saved = None

    def seat_bindings(self, names):
        changed = {}
        for seat in list(self.name_streak):
            if seat not in names:
                del self.name_streak[seat]
        for seat, value in names.items():
            if seat in self.ambiguous:
                continue
            previous, n = self.name_streak.get(seat, (None,0))
            n = n+1 if value == previous else 1
            self.name_streak[seat] = (value,n)
            if n < 3 or self.names.get(seat) == value:
                continue
            if seat in self.names:
                old = self.names[seat]
                if old[1] and not value[1]:
                    continue
                if value[1] and not old[1]:
                    self.names[seat] = value
                    changed[seat] = value
                    continue
                # A conflicting label may be an OCR error or a seat change. Withhold attribution.
                self.ambiguous.add(seat)
                self.names.pop(seat)
                changed[seat] = None
            else:
                self.names[seat] = value
                changed[seat] = value
        return changed

    def stable_actions(self, state):
        # Suppress one-frame action flashes and preserve the previous label across one dropout.
        state = copy(state)
        state.players = [copy(p) for p in state.players]
        for p in state.players:
            previous, count, confirmed = self.labels.get(p.seat, (None,0,None))
            label = p.action
            count = count+1 if label == previous else 1
            crisp = label is not None and state.confidence.get(f"seat{p.seat}_action", 0) >= .94
            confirmed = label if count >= 2 or self.baseline or crisp else confirmed
            self.labels[p.seat] = (label,count,confirmed)
            p.action = confirmed
        return state

    def money_changes(self, state, street):
        # Store visible amounts separately. A chip movement alone does not identify a call or raise.
        values = {("pot",0,street):state.pot}
        for player in state.players:
            for name, suffix, value in (("stacks","chips",player.chips),("bets","bet",player.bet)):
                if value is not None and state.confidence.get(f"seat{player.seat}_{suffix}",0) >= .80:
                    values[(name,player.seat,street if name == "bets" else "")] = value
        changes, next_reads = {}, {}
        for key, value in values.items():
            if value is None:
                continue
            old, n = self.number_reads.get(key,(None,0))
            n = n+1 if old == value else 1
            next_reads[key] = (value,n)
            if n >= 2 and self.confirmed_numbers.get(key) != value:
                name, seat, _ = key
                self.confirmed_numbers[key] = value
                if name == "pot":
                    changes[name] = value
                else:
                    changes.setdefault(name,{})[seat] = value
        self.number_reads = next_reads
        return changes

    def advance(self, reading, raw, names):
        screen = raw.screen_state.value
        if screen not in ("normal", "banner"):
            if self.hand and screen == "showdown":
                if not self.showdown:
                    self.store.finish(self.hand["id"], "摊牌")
                self.showdown, self.baseline = True, True
                self.clear_decision()
                return
            self.mark_gap("画面遮挡，等待下一帧清晰牌桌。")
            return
        pair = tuple(sorted(str(c) for c in raw.hero_cards))
        if len(pair) == 2:
            self.pair_count = self.pair_count+1 if pair == self.pair else 1
            self.pair = pair
        else:
            self.pair, self.pair_count = (), 0
        locked = tuple(sorted(str(c) for c in self.tracker.hero_cards))
        if pair and pair != locked:
            self.clear_decision()
            if self.pair_count < 2:
                return
            if self.hand and locked:
                self.tracker.reset()
                self.labels.clear()
        elif self.showdown and pair == locked and reading["street"] != "preflop":
            return
        if not self.hand and len(pair) != 2:
            return
        state = self.stable_actions(raw)
        if screen == "banner":
            state.screen_state = type(state.screen_state).NORMAL
        previous_street = self.hand["street"] if self.hand else ""
        self.tracker.update(state)
        number, street = self.tracker.hand_number, self.tracker.phase.value
        if not number or street not in STREETS:
            return
        if not self.hand or self.hand["number"] != number:
            self.start_hand(number, reading)
        elif self.showdown:
            return
        if street != previous_street:
            self.owed.clear()
        self.hand.update(street=street, hero=" ".join(str(c) for c in self.tracker.hero_cards))
        board = reading["board"].split()
        if len(board) == (0,3,4,5)[STREETS.index(street)] and "?" not in board:
            self.hand["board"] = " ".join(board)
        money = self.money_changes(state, street)
        if "pot" in money:
            self.hand["pot"] = str(money["pot"])
        bindings = self.seat_bindings(names)
        row = self.tracker.actions_by_street[street]
        start = self.counts.get(street, 0)
        fresh = [] if self.baseline else [(i,a) for i,a in enumerate(row[start:], start)
                                          if a.seat not in self.folded and a.type in ("bet","raise","call","fold","check","allin")]
        self.counts[street] = len(row)
        events = []
        for i, action in fresh:
            facing = int(len(fresh) == 1 and action.seat in self.owed and street != "preflop")
            events.append((self.hand["id"], street, i, self.frames, action.seat, action.type, action.amount, facing))
            self.owed.discard(action.seat)
            if action.type in ("fold", "allin"):
                self.folded.add(action.seat)
        if any(a.type in ("bet","raise","allin") for _,a in fresh):
            self.owed.clear()
            if len(fresh) == 1 and fresh[0][1].type in ("bet","raise"):
                self.owed = set(range(9)) - self.folded - {fresh[0][1].seat}
        snapshot = tuple(self.hand.values())
        if snapshot != self.last_saved or bindings or events or money:
            amounts = (self.frames, self.last_time or time.time(), money) if money else None
            self.store.save(self.hand, bindings, events, amounts)
            self.last_saved = snapshot
        self.gap, self.baseline = False, False
        self.update_turn(reading, state, street)

    def update_turn(self, reading, state, street):
        if reading["problem"] or reading["street"] != street or 0 in self.folded:
            self.stable_key, self.stable_count = None, 0
            if len(state.available_actions) < 3:
                self.no_buttons += 1
                if self.no_buttons >= 2:
                    state = copy(state)
                    state.available_actions = []
                    self.turn.check(state)
                    self.clear_decision()
            else:
                self.clear_decision()
            return
        self.no_buttons = 0
        key = (self.hand["id"], street, reading["hero"], reading["board"], reading["to_call"], tuple(reading["actions"]))
        if self.stable_key != key:
            if self.decision and self.decision["context"] != key:
                self.clear_decision()
            self.stable_key, self.stable_count = key, 0
        self.stable_count += 1
        if self.stable_count < 2:
            return
        edge = self.turn.check(state, key)
        if not edge and self.decision:
            return
        if not edge and self.in_flight and self.in_flight["context"] == key:
            self.decision = self.in_flight
            return
        snapshot = dict(reading)
        inactive = self.folded | {p.seat for p in state.players if p.action in ("fold","allin")}
        snapshot["text"] += "\n" + self.store.context(self.hand["id"], street, inactive)
        self.decision = {"id": str(uuid4()), "context": key, "number":self.hand["number"], "reading": snapshot, "time": time.time(),
                         "phase":"ready", "note":"", "result":None, "model_seconds":None, "error":""}
        if self.auto and edge:
            self.queue_advice("")

    def queue_advice(self, note):
        with self.lock:
            d = self.decision
            if not d or self.gap:
                return False
            if d["phase"] == "error":
                d["id"] = str(uuid4())
            elif d["phase"] != "ready":
                return True
            if self.in_flight is not None and self.in_flight is not d:
                self.cancel_in_flight()
            d.update(phase="queued", note=note, error="")
            self.work.set()
            return True

    def model_loop(self):
        while not self.stop.is_set():
            self.work.wait(.5)
            self.work.clear()
            with self.lock:
                d = self.decision
                if self.stop.is_set() or not d or d["phase"] != "queued":
                    continue
                with self.analyzer.lock:
                    if self.analyzer.active:
                        continue
                    self.analyzer.readings[d["id"]] = (time.monotonic(), d["reading"])
                d["phase"] = "thinking"
                self.in_flight = d
                request = d["id"]
            try:
                response = self.analyzer.analyze(request, None, d["note"])
                result = {"phase":"done", "result":response["result"], "model_seconds":response["model_seconds"]}
            except Exception as exc:
                result = {"phase":"error","error":str(exc) or "分析失败"}
            with self.lock:
                if self.in_flight is not d or d["id"] != request:
                    continue
                self.in_flight = None
                if self.decision is d:
                    d.update(result)
                # A response that finishes after the buttons disappear belongs to that
                # original hand. Only a newer request or a stopped session cancels it.
                if result["phase"] == "done":
                    try:
                        self.store.save_advice(d["context"][0], request, d["time"], result["result"])
                    except sqlite3.Error:
                        logging.exception("Could not archive the completed recommendation")

    def status(self, include_preview=False):
        with self.lock:
            finishing = self.in_flight if self.in_flight is not self.decision else None
            return {"run": self.id, "source":self.source, "owner":self.owner, "auto":self.auto,
                    "frames":self.frames, "duplicates":self.duplicates, "recognized":self.recognized,
                    "last_time":self.last_time, "size":self.size, "error":self.error, "gap":self.gap,
                    "preview":self.preview if include_preview else None,
                    "hand":self.store.history(self.hand["id"]) if self.hand else None,
                    "review_pending":({"number":finishing["number"], "time":finishing["time"],
                                       "street":finishing["reading"]["street"]} if finishing else None),
                    "decision":{k:v for k,v in self.decision.items() if k != "context"} if self.decision else None}
