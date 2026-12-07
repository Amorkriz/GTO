"""Local hand histories and opponent tendencies, counted from observed decisions."""
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import unicodedata


STREETS = ("preflop", "flop", "turn", "river")
STREET_ZH = dict(zip(STREETS, ("翻牌前", "翻牌", "转牌", "河牌")))
ACTION_ZH = {"fold": "弃牌", "check": "过牌", "call": "跟注", "bet": "下注",
             "raise": "加注", "allin": "全下"}


def account_id(value):
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value).strip()
    return value if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{1,47}", value) else ""


def display_key(run, seat, name):
    # A nickname has meaning only at this table and seat, until a WPK ID is confirmed.
    digest = hashlib.sha256(f"{run}/{seat}/{name}".encode()).hexdigest()[:32]
    return "local:" + digest


def rate(yes, n):
    if not n:
        return {"yes": 0, "n": 0, "mean": None, "lo": None, "hi": None}
    p = yes / n
    z = 1.96
    center = p + z*z/(2*n)
    spread = z * math.sqrt(p*(1-p)/n + z*z/(4*n*n))
    denominator = 1 + z*z/n
    return {"yes": yes, "n": n, "mean": (yes+1)/(n+2),
            "lo": max(0, (center-spread)/denominator), "hi": min(1, (center+spread)/denominator)}


def tendencies(rows):
    totals = {}
    for street in STREETS:
        actions = [r for r in rows if r["street"] == street]
        known = [r for r in actions if r["action"] != "allin"]
        facing = [r for r in actions if r["facing"] and r["action"] in ("fold", "call", "raise")]
        aggression = rate(sum(r["n"] for r in known if r["action"] in ("bet", "raise")),
                          sum(r["n"] for r in known))
        folds = rate(sum(r["n"] for r in facing if r["action"] == "fold"), sum(r["n"] for r in facing))
        hint = ""
        if folds["n"] >= 8 and folds["lo"] > .5:
            hint = "该街面对下注常弃牌，有阻断牌的诈唬可适当增加。"
        elif folds["n"] >= 8 and folds["hi"] < .35:
            hint = "该街面对下注较少弃牌，优先价值下注，减少纯诈唬。"
        elif aggression["n"] >= 8 and aggression["lo"] > .5:
            hint = "该街可见行动中主动下注或加注较多，持强牌时可考虑诱导下注。"
        totals[street] = {"pressure": aggression, "fold": folds, "hint": hint}
    return totals


class ProfileStore:
    def __init__(self, path=None):
        path = Path(path or os.getenv("GTO_PROFILE_DB") or
                    Path.home() / "Library/Application Support/GTO Desk/opponents.sqlite3").expanduser()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, timeout=5, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS accounts(
                key TEXT PRIMARY KEY, name TEXT NOT NULL, uid TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS verified_aliases(
                provisional TEXT PRIMARY KEY, account TEXT NOT NULL REFERENCES accounts(key));
            CREATE TABLE IF NOT EXISTS hands(
                id TEXT PRIMARY KEY, run TEXT NOT NULL, number INTEGER NOT NULL, started REAL NOT NULL,
                street TEXT NOT NULL, hero TEXT NOT NULL, board TEXT NOT NULL, pot TEXT NOT NULL,
                interrupted INTEGER NOT NULL, ended TEXT NOT NULL DEFAULT '', UNIQUE(run, number));
            CREATE TABLE IF NOT EXISTS streets(
                hand TEXT NOT NULL REFERENCES hands(id), street TEXT NOT NULL, board TEXT NOT NULL,
                PRIMARY KEY(hand,street));
            CREATE TABLE IF NOT EXISTS seats(
                hand TEXT NOT NULL REFERENCES hands(id), seat INTEGER NOT NULL, account TEXT REFERENCES accounts(key),
                PRIMARY KEY(hand,seat), UNIQUE(hand,account));
            CREATE TABLE IF NOT EXISTS actions(
                hand TEXT NOT NULL REFERENCES hands(id), street TEXT NOT NULL, ordinal INTEGER NOT NULL,
                frame INTEGER NOT NULL, seat INTEGER NOT NULL, action TEXT NOT NULL, amount INTEGER,
                facing INTEGER NOT NULL, PRIMARY KEY(hand,street,ordinal));
            CREATE TABLE IF NOT EXISTS snapshots(
                hand TEXT NOT NULL REFERENCES hands(id), frame INTEGER NOT NULL, street TEXT NOT NULL,
                observed REAL NOT NULL, changes TEXT NOT NULL, PRIMARY KEY(hand,frame));
            CREATE TABLE IF NOT EXISTS advice(
                id TEXT PRIMARY KEY, hand TEXT NOT NULL REFERENCES hands(id), time REAL NOT NULL,
                result TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS advice_by_hand ON advice(hand,time DESC);
            CREATE INDEX IF NOT EXISTS advice_by_time ON advice(time DESC);
            CREATE INDEX IF NOT EXISTS seats_account ON seats(account,hand);
            CREATE INDEX IF NOT EXISTS hands_started ON hands(started);
        """)

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            yield self.db

    def resolve(self, db, run, seat, name, uid):
        if uid:
            key = "id:" + uid
        else:
            key = display_key(run, seat, name)
            existing = db.execute("SELECT account FROM verified_aliases WHERE provisional=?", (key,)).fetchone()
            if existing:
                return existing[0]
        db.execute("INSERT OR IGNORE INTO accounts(key,name,uid) VALUES(?,?,?)", (key, name or uid, uid))
        return key

    def save(self, hand, bindings, events, snapshot=None):
        with self.transaction() as db:
            db.execute("""INSERT INTO hands(id,run,number,started,street,hero,board,pot,interrupted)
                VALUES(:id,:run,:number,:started,:street,:hero,:board,:pot,:interrupted)
                ON CONFLICT(id) DO UPDATE SET street=excluded.street, hero=excluded.hero, board=excluded.board,
                pot=excluded.pot, interrupted=excluded.interrupted""", hand)
            db.execute("""INSERT INTO streets VALUES(?,?,?) ON CONFLICT(hand,street) DO UPDATE
                          SET board=excluded.board WHERE excluded.board!=''""", (hand["id"], hand["street"], hand["board"]))
            for seat, identity in bindings.items():
                key = self.resolve(db, hand["run"], seat, *identity) if identity else None
                # A displayed ID in two different seats is conflicting evidence.
                other = db.execute("SELECT seat FROM seats WHERE hand=? AND account=? AND seat!=?",
                                   (hand["id"], key, seat)).fetchone()
                if other:
                    db.execute("UPDATE seats SET account=NULL WHERE hand=? AND seat=?", (hand["id"], other[0]))
                    key = None
                db.execute("""INSERT INTO seats VALUES(?,?,?) ON CONFLICT(hand,seat)
                              DO UPDATE SET account=excluded.account""", (hand["id"], seat, key))
            db.executemany("INSERT OR IGNORE INTO actions VALUES(?,?,?,?,?,?,?,?)", events)
            if snapshot:
                frame, observed, changes = snapshot
                db.execute("INSERT OR IGNORE INTO snapshots VALUES(?,?,?,?,?)",
                           (hand["id"],frame,hand["street"],observed,json.dumps(changes, separators=(",",":"))))

    def finish(self, hand_id, reason):
        with self.transaction() as db:
            db.execute("UPDATE hands SET ended=? WHERE id=? AND ended=''", (reason, hand_id))

    def save_advice(self, hand_id, decision_id, when, result):
        with self.transaction() as db:
            db.execute("INSERT OR IGNORE INTO advice(id,hand,time,result) VALUES(?,?,?,?)",
                       (decision_id, hand_id, when, json.dumps(result, ensure_ascii=False)))

    def last_advice(self, hand_id=None):
        query = """SELECT a.id, a.hand, h.number, a.time, a.result
                   FROM advice a JOIN hands h ON h.id=a.hand"""
        args = () if hand_id is None else (hand_id,)
        if hand_id is not None:
            query += " WHERE a.hand=?"
        with self.lock:
            row = self.db.execute(query + " ORDER BY a.time DESC, a.rowid DESC LIMIT 1", args).fetchone()
        return {**dict(row), "result":json.loads(row["result"])} if row else None

    def bind(self, key, uid):
        uid = account_id(uid)
        if not uid or not isinstance(key, str) or not key.startswith("local:"):
            raise ValueError("请选择待核实的昵称，并填写该玩家在 WPK 显示的账号 ID。")
        with self.transaction() as db:
            previous = db.execute("SELECT account FROM verified_aliases WHERE provisional=?", (key,)).fetchone()
            if previous:
                if previous[0] != "id:" + uid:
                    raise ValueError("这个昵称记录已绑定其他账号。")
                return previous[0]
            old = db.execute("SELECT name FROM accounts WHERE key=?", (key,)).fetchone()
            if not old:
                raise ValueError("待核实的昵称记录不存在。")
            dest = "id:" + uid
            conflict = db.execute("""SELECT 1 FROM seats a JOIN seats b ON a.hand=b.hand
                                     WHERE a.account=? AND b.account=? LIMIT 1""", (key, dest)).fetchone()
            if conflict:
                raise ValueError("同一手里这个 ID 已在另一座位出现，请核对账号。")
            db.execute("INSERT OR IGNORE INTO accounts VALUES(?,?,?)", (dest, old[0], uid))
            db.execute("UPDATE seats SET account=? WHERE account=?", (dest, key))
            db.execute("INSERT INTO verified_aliases VALUES(?,?)", (key, dest))
            db.execute("DELETE FROM accounts WHERE key=?", (key,))
            return dest

    def bind_seat(self, hand, seat, uid):
        uid = account_id(uid)
        if not isinstance(hand, str) or type(seat) != int or not 1 <= seat <= 8 or not uid:
            raise ValueError("请选择牌局和对手座位，并填写 WPK 账号 ID。")
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM hands WHERE id=?", (hand,)).fetchone():
                raise ValueError("找不到这手牌。")
            dest = "id:" + uid
            own = db.execute("""SELECT a.name,a.uid FROM seats s JOIN accounts a ON a.key=s.account
                                WHERE s.hand=? AND s.seat=?""", (hand,seat)).fetchone()
            if own and own["uid"] and own["uid"] != uid:
                raise ValueError("该座位已确认了其他 ID，请核对所选手牌。")
            if db.execute("SELECT 1 FROM seats WHERE hand=? AND seat!=? AND account=?", (hand,seat,dest)).fetchone():
                raise ValueError("这个 ID 已在本手另一座位出现。")
            db.execute("INSERT OR IGNORE INTO accounts VALUES(?,?,?)", (dest,own["name"] if own else uid,uid))
            db.execute("""INSERT INTO seats VALUES(?,?,?) ON CONFLICT(hand,seat)
                          DO UPDATE SET account=excluded.account""", (hand,seat,dest))
        return dest

    def accounts(self):
        with self.lock:
            return [dict(r) for r in self.db.execute("""SELECT a.*,COUNT(s.hand) AS hands FROM accounts a
                JOIN seats s ON s.account=a.key GROUP BY a.key ORDER BY MAX(s.rowid) DESC""")]

    def profile(self, key, exclude=""):
        with self.lock:
            player = self.db.execute("SELECT * FROM accounts WHERE key=?", (key,)).fetchone()
            if not player:
                raise ValueError("找不到这个对手。")
            rows = self.db.execute("""SELECT e.street,e.action,e.facing,COUNT(*) AS n FROM actions e
                JOIN seats s ON s.hand=e.hand AND s.seat=e.seat
                WHERE s.account=? AND s.hand!=? GROUP BY e.street,e.action,e.facing""", (key, exclude)).fetchall()
            hands = self.db.execute("SELECT COUNT(*) FROM seats WHERE account=? AND hand!=?", (key,exclude)).fetchone()[0]
        return {**dict(player), "hands": hands, "actions": sum(r["n"] for r in rows), "streets": tendencies(rows)}

    def roster(self, hand_id):
        with self.lock:
            return [dict(r) for r in self.db.execute("""SELECT s.seat,a.key,a.name,a.uid FROM seats s
                    JOIN accounts a ON a.key=s.account WHERE s.hand=? ORDER BY s.seat""", (hand_id,))]

    def history(self, hand_id):
        with self.lock:
            hand = self.db.execute("SELECT * FROM hands WHERE id=?", (hand_id,)).fetchone()
            if not hand:
                return None
            events = [dict(r) for r in self.db.execute("""SELECT frame,street,seat,action,amount FROM actions
                      WHERE hand=? ORDER BY frame,ordinal""", (hand_id,))]
            streets = dict(self.db.execute("SELECT street,board FROM streets WHERE hand=?", (hand_id,)))
            samples = [{"frame":r[0], "street":r[1], "time":r[2], **json.loads(r[3])}
                       for r in self.db.execute("SELECT frame,street,observed,changes FROM snapshots WHERE hand=? ORDER BY frame", (hand_id,))]
            return {**dict(hand), "events":events, "streets":streets, "roster":self.roster(hand_id),
                    "samples":samples, "last_advice":self.last_advice(hand_id)}

    def recent(self):
        with self.lock:
            return [dict(r) for r in self.db.execute("""SELECT id,number,started,hero,board,street,interrupted
                        FROM hands ORDER BY started DESC LIMIT 100""")]

    def context(self, hand_id, street, inactive=()):
        hand = self.history(hand_id)
        if not hand or street not in STREETS:
            return ""
        events = hand["events"]
        lines = ["本手可见行动（同组次序未知）" + ("，中途接入或有漏帧" if hand["interrupted"] else "")]
        groups = []
        for e in events[-40:]:
            key = (e["street"], e["frame"])
            if not groups or groups[-1][0] != key:
                groups.append((key, []))
            amount = str(e["amount"]) if e["amount"] is not None and e["action"] in ("raise","bet","call") else ""
            groups[-1][1].append(f'{e["seat"]}号{ACTION_ZH[e["action"]]}{amount}')
        if len(events) > 40:
            lines.append("仅列最近40个动作")
        for s in STREETS:
            line = [" / ".join(g) for (phase, _), g in groups if phase == s]
            if line:
                lines.append(STREET_ZH[s] + " " + " → ".join(line))
        pots = [str(sample["pot"]) for sample in hand["samples"] if "pot" in sample]
        if pots:
            lines.append("最近已见底池 " + "→".join(pots[-8:]))
        wagers = [f'{seat}号投入至{amount}' for sample in hand["samples"] if sample["street"] == street
                  for seat,amount in sample.get("bets",{}).items()]
        if wagers:
            lines.append("本街可见投入变化（金额可见，动作按上文）" + "，".join(wagers[-8:]))
        out = set(inactive) | {e["seat"] for e in events if e["action"] in ("fold", "allin")}
        for p in hand["roster"]:
            if p["seat"] in out:
                continue
            profile = self.profile(p["key"], exclude=hand_id)
            if not profile["actions"]:
                continue
            stats = profile["streets"][street]
            parts = []
            for key, label in (("pressure", "下注或加注"), ("fold", "面对已见下注弃牌")):
                m = stats[key]
                if m["n"]:
                    parts.append(f'{label}{m["yes"]}/{m["n"]}')
            if parts:
                caution = stats["hint"] or "倾向尚不明确，照常评估牌力和赔率。"
                lines.append(f'{p["seat"]}号对手历史（本街可见决策）' + "，".join(parts) + "。" + caution)
        return "\n".join(lines)
