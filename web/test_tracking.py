"""Regression tests for ownership, repeated frames and decision opportunities."""
from pathlib import Path
from queue import Queue
import tempfile
import threading
import unittest

from PIL import Image, ImageDraw
from live_table import FrameFilter, LiveRun
from opponents import ProfileStore, display_key
from server import Analyzer
from table_ocr import OcrUnavailable


def hand(run, n, street="river"):
    return {"id":f"{run}/{n}", "run":run, "number":n, "started":float(n), "street":street,
            "board":"2♣ 3♦ 6♥ 8♠ 9♥", "hero":"A♥ K♣", "pot":"40", "interrupted":0}


class ProfileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "profiles.db"
        self.store = ProfileStore(self.path)
        self.addCleanup(self.store.db.close)

    def test_observed_opportunities_and_separate_strategies(self):
        for n in range(20):
            h = hand("history", n)
            events = [(h["id"],"river",0,7,1,"check",None,0),
                      (h["id"],"river",1,10,1,"fold" if n<18 else "call",10,1),
                      (h["id"],"river",2,11,2,"call" if n<19 else "fold",10,1)]
            bindings = {1:("同名","A01"), 2:("同名","B02")}
            self.store.save(h,bindings,events)
            self.store.save(h,bindings,events)
        a = self.store.profile("id:A01")
        b = self.store.profile("id:B02")
        self.assertEqual((a["hands"],a["actions"]), (20,40))
        self.assertEqual(a["streets"]["river"]["fold"]["n"],20)
        self.assertEqual(b["streets"]["river"]["fold"]["yes"],1)
        self.assertNotEqual(a["streets"]["river"]["hint"],b["streets"]["river"]["hint"])
        h = hand("today",1)
        self.store.save(h,{3:("同名","A01"),4:("同名","B02")},[])
        text = self.store.context(h["id"],"river",inactive=[4])
        self.assertIn("3号对手历史",text)
        self.assertIn("18/20",text)
        self.assertNotIn("4号对手历史",text)
        self.assertNotIn("A01",text)
        self.assertNotIn("同名",text)
        reopened = ProfileStore(self.path)
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.profile("id:A01")["hands"],21)

    def test_provisional_identity_and_idempotent_confirmation(self):
        first = hand("one",1)
        second = hand("two",1)
        self.store.save(first,{1:("同名",""), 2:("同名","")},[])
        self.store.save(second,{1:("同名","")},[])
        self.assertEqual(len(self.store.accounts()),3)
        key = display_key("one",1,"同名")
        self.assertEqual(self.store.bind(key,"12345"),self.store.bind(key,"12345"))
        with self.assertRaises(ValueError):
            self.store.bind(display_key("one",2,"同名"),"12345")
        self.assertEqual(len(self.store.accounts()),3)
        self.store.bind_seat(second["id"],1,"12345")
        self.assertEqual(self.store.profile("id:12345")["hands"],2)
        with self.assertRaises(ValueError):
            self.store.bind_seat(second["id"],2,"12345")

    def test_chip_changes_and_street_board_survive_retries(self):
        first = hand("capture", 1, "flop")
        first["board"] = ""
        self.store.save(first, {}, [])
        first["board"] = "2♣ 3♦ 6♥"
        sample = (14, 7.0, {"pot":20, "bets":{1:5}})
        self.store.save(first, {}, [], sample)
        self.store.save(first, {}, [], sample)
        first.update(street="turn", board="2♣ 3♦ 6♥ 8♠")
        self.store.save(first, {}, [], (23, 9.0, {"pot":30, "stacks":{2:90}}))
        record = self.store.history(first["id"])
        self.assertEqual(len(record["events"]), 0)
        self.assertEqual([s["pot"] for s in record["samples"]], [20, 30])
        self.assertEqual(record["streets"]["flop"], "2♣ 3♦ 6♥")
        self.assertIn("20→30", self.store.context(first["id"], "turn"))

    def test_completed_advice_is_kept_with_its_original_hand(self):
        first, second = hand("capture", 1), hand("capture", 2)
        for item in (first, second):
            self.store.save(item, {}, [])
        check = {"action":"check", "amount":"", "reason":"可免费过牌。", "street":"river"}
        call = {"action":"call", "amount":"10", "reason":"跟注十。", "street":"river"}
        self.store.save_advice(first["id"], "first-turn", 10, check)
        self.store.save_advice(first["id"], "second-turn", 15, call)
        self.store.save_advice(first["id"], "first-turn", 20, check)
        self.assertIsNone(self.store.history(second["id"])["last_advice"])
        self.store.save_advice(second["id"], "other-hand", 30, check)
        reopened = ProfileStore(self.path)
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.history(first["id"])["last_advice"]["result"], call)
        self.assertEqual(reopened.last_advice()["hand"], second["id"])


class AcquisitionTests(unittest.TestCase):
    def test_late_advice_is_review_only_and_a_new_request_takes_priority(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ProfileStore(Path(directory)/"desk.db")
            self.addCleanup(store.db.close)
            analyzer = Analyzer()
            try:
                run = LiveRun("web", "test", analyzer, store, None, False)
            except OcrUnavailable as exc:
                self.skipTest(str(exc))
            started, archived = Queue(), Queue()
            gates = {name:threading.Event() for name in ("late", "superseded", "latest")}
            response = {"action":"check", "amount":"", "reason":"测试", "street":"river"}
            def answer(request, data, note):
                started.put(request)
                if not gates[request].wait(4):
                    raise TimeoutError(request)
                return {"result":response, "model_seconds":1}
            def record(*args):
                ProfileStore.save_advice(store, *args)
                archived.put(args[1])
            analyzer.analyze = answer
            store.save_advice = record
            worker = threading.Thread(target=run.model_loop, daemon=True)
            worker.start()
            def submit(key, number):
                h = hand(run.id, number)
                store.save(h, {}, [])
                with run.lock:
                    run.hand = h
                    run.decision = {"id":key, "context":(h["id"],), "number":number, "time":number,
                                    "phase":"ready", "reading":{"street":"river"}}
                    run.queue_advice("")
            try:
                submit("late", 1)
                self.assertEqual(started.get(timeout=2), "late")
                with run.lock:
                    run.clear_decision()
                self.assertEqual(run.status()["review_pending"]["number"], 1)
                gates["late"].set()
                self.assertEqual(archived.get(timeout=2), "late")
                self.assertIsNone(run.status()["decision"])
                submit("superseded", 2)
                self.assertEqual(started.get(timeout=2), "superseded")
                with run.lock:
                    run.clear_decision()
                submit("latest", 3)
                self.assertIn("superseded", analyzer.cancelled_ids)
                gates["superseded"].set()
                self.assertEqual(started.get(timeout=2), "latest")
                gates["latest"].set()
                self.assertEqual(archived.get(timeout=2), "latest")
                self.assertIsNone(store.last_advice(f"{run.id}/2"))
                self.assertEqual(run.status()["decision"]["result"], response)
            finally:
                for gate in gates.values():
                    gate.set()
                run.close()
                worker.join(2)

    def test_small_amount_changes_survive_perceptual_dedup(self):
        tracker = FrameFilter([])
        image = Image.new("RGB",(318,701),"#222222")
        self.assertFalse(tracker.duplicate(image))
        self.assertTrue(tracker.duplicate(image.copy()))
        noisy = Image.new("RGB",image.size,"#232323")
        self.assertTrue(tracker.duplicate(noisy))
        changed = noisy.copy()
        ImageDraw.Draw(changed).rectangle((151,209,152,212),fill="white")
        self.assertFalse(tracker.duplicate(changed))
        self.assertTrue(tracker.duplicate(changed.copy()))

    def test_stable_turn_and_reopening_on_same_street(self):
        with tempfile.TemporaryDirectory() as d:
            store = ProfileStore(Path(d)/"test.db")
            self.addCleanup(store.db.close)
            try:
                run = LiveRun("web","test",Analyzer(),store,None,False)
            except OcrUnavailable as exc:
                self.skipTest(str(exc))
            import importlib
            models = importlib.import_module(run.ocr.cards.__package__+".models")
            raw = models.GameState(hero_cards=[models.Card("A","s"),models.Card("K","c")],
                                   community_cards=[],pot=6,available_actions=["fold","raise","call"])
            raw.players = [models.PlayerState(i,chips=100) for i in range(3)]
            reading = {"hero":"A♠ K♣","board":"","pot":"6","street":"preflop","to_call":"2",
                       "actions":["fold","raise","call"],"text":"本机测试","seconds":.01,"problem":""}
            names = {1:("甲方",""),2:("乙方","")}
            def advance(n, reading, state=raw):
                for _ in range(n):
                    run.frames += 1
                    run.advance(reading,state,names)
            advance(6,reading)
            first = run.decision["id"]
            advance(12,reading)
            self.assertEqual(first,run.decision["id"])
            raw.available_actions = []
            raw.players[1].action = "raise"
            advance(5,{**reading,"problem":"等待"})
            self.assertIsNone(run.decision)
            raw.available_actions = ["fold","raise","call"]
            advance(5,{**reading,"to_call":"9"})
            self.assertNotEqual(first,run.decision["id"])
            h = store.history(run.hand["id"])
            self.assertEqual([e["action"] for e in h["events"]],["raise"])
            self.assertEqual(len(h["roster"]),2)


if __name__ == "__main__":
    unittest.main()
