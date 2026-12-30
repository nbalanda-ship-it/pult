# -*- coding: utf-8 -*-
"""Пульт организатора - фестиваль "Открытый берег" (Tkinter + SQLite, офлайн)."""
import os, sys, sqlite3
from datetime import datetime, timedelta

APP = "Пульт организатора"
FMT = "%d.%m.%Y %H:%M"
REQ_STATUSES = ["новая", "назначена", "в работе", "ожидает", "выполнена", "отменена"]
LOST_STATUSES = ["на хранении", "возвращена владельцу"]
KINDS = [("site", "Площадка"), ("room", "Помещение"), ("equipment", "Оборудование")]
KIND_NAME = dict(KINDS)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sites(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, descr TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS rooms(id INTEGER PRIMARY KEY AUTOINCREMENT, site_id INTEGER NOT NULL REFERENCES sites(id),
 name TEXT NOT NULL, descr TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS equipment(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
 faulty INTEGER NOT NULL DEFAULT 0, descr TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS organizers(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, phone TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS volunteers(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
 phone TEXT DEFAULT '', comment TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS vtasks(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, descr TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS shifts(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, start TEXT NOT NULL,
 end TEXT NOT NULL, site_id INTEGER NOT NULL REFERENCES sites(id), room_id INTEGER REFERENCES rooms(id), descr TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS shift_pos(id INTEGER PRIMARY KEY AUTOINCREMENT,
 shift_id INTEGER NOT NULL REFERENCES shifts(id) ON DELETE CASCADE, task_id INTEGER NOT NULL REFERENCES vtasks(id));
CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY AUTOINCREMENT,
 shift_id INTEGER NOT NULL REFERENCES shifts(id), start TEXT NOT NULL, end TEXT NOT NULL,
 site_id INTEGER REFERENCES sites(id), room_id INTEGER REFERENCES rooms(id));
CREATE TABLE IF NOT EXISTS assign_pos(id INTEGER PRIMARY KEY AUTOINCREMENT,
 assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE, task_id INTEGER NOT NULL REFERENCES vtasks(id));
CREATE TABLE IF NOT EXISTS assign_vol(pos_id INTEGER NOT NULL REFERENCES assign_pos(id) ON DELETE CASCADE,
 volunteer_id INTEGER NOT NULL REFERENCES volunteers(id), PRIMARY KEY(pos_id, volunteer_id));
CREATE TABLE IF NOT EXISTS bookings(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, res_id INTEGER NOT NULL,
 start TEXT NOT NULL, end TEXT NOT NULL, organizer_id INTEGER NOT NULL REFERENCES organizers(id),
 comment TEXT DEFAULT '', returned INTEGER NOT NULL DEFAULT 0, returned_at TEXT);
CREATE TABLE IF NOT EXISTS work_types(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY AUTOINCREMENT, dt TEXT NOT NULL, status TEXT NOT NULL,
 wtype_id INTEGER NOT NULL REFERENCES work_types(id), site_id INTEGER NOT NULL REFERENCES sites(id),
 room_id INTEGER REFERENCES rooms(id), due TEXT NOT NULL, urgent INTEGER NOT NULL DEFAULT 0, resp TEXT,
 phone TEXT DEFAULT '', descr TEXT DEFAULT '', done INTEGER NOT NULL DEFAULT 0, done_at TEXT);
CREATE TABLE IF NOT EXISTS request_notes(id INTEGER PRIMARY KEY AUTOINCREMENT,
 request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE, dt TEXT NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS lost(id INTEGER PRIMARY KEY AUTOINCREMENT, found_at TEXT NOT NULL, name TEXT NOT NULL,
 room_id INTEGER NOT NULL REFERENCES rooms(id), descr TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'на хранении',
 returned_at TEXT, returned_to TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""


def parse_dt(s, end_of_day=True):
    s = (s or "").strip()
    try:
        return datetime.strptime(s, FMT)
    except ValueError:
        pass
    try:
        d = datetime.strptime(s, "%d.%m.%Y")
        return d.replace(hour=23, minute=59) if end_of_day else d
    except ValueError:
        raise ValueError("Неверный формат даты. Используйте ДД.ММ.ГГГГ ЧЧ:ММ, например 31.12.2026 18:00")


def show(iso):
    return datetime.fromisoformat(iso).strftime(FMT) if iso else ""


def now_iso():
    return datetime.now().replace(microsecond=0).isoformat()


def conv(v):
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat()
    if isinstance(v, bool):
        return int(v)
    return v


def short(t, n=70):
    t = (t or "").strip().replace("\n", " ")
    return t if len(t) <= n else t[:n - 1] + "…"


class Store:
    def __init__(self, path, seed=True):
        self.c = sqlite3.connect(path)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA foreign_keys=ON")
        self.c.executescript(SCHEMA)
        self.c.commit()
        if seed and self.get("seeded") is None:
            if not self.one("SELECT 1 FROM sites LIMIT 1"):
                self.seed()
            self.set("seeded", "1")

    def q(self, sql, a=()):
        return self.c.execute(sql, a).fetchall()

    def one(self, sql, a=()):
        return self.c.execute(sql, a).fetchone()

    def ex(self, sql, a=()):
        cur = self.c.execute(sql, a)
        self.c.commit()
        return cur.lastrowid

    def get(self, k, d=None):
        r = self.one("SELECT value FROM settings WHERE key=?", (k,))
        return r[0] if r else d

    def set(self, k, v):
        self.ex("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, str(v)))

    def write(self, table, rid, data):
        data = {k: conv(v) for k, v in data.items()}
        cols = list(data)
        if rid:
            self.c.execute("UPDATE %s SET %s WHERE id=?" % (table, ",".join(c + "=?" for c in cols)),
                           [data[c] for c in cols] + [rid])
        else:
            cur = self.c.execute("INSERT INTO %s(%s) VALUES(%s)" % (table, ",".join(cols), ",".join("?" * len(cols))),
                                 [data[c] for c in cols])
            rid = cur.lastrowid
        self.c.commit()
        return rid

    def delete(self, table, rid):
        kind = {"sites": "site", "rooms": "room", "equipment": "equipment"}.get(table)
        if kind and self.one("SELECT 1 FROM bookings WHERE kind=? AND res_id=?", (kind, rid)):
            return "Нельзя удалить: есть бронирования этого объекта."
        try:
            self.c.execute("DELETE FROM %s WHERE id=?" % table, (rid,))
            self.c.commit()
        except sqlite3.IntegrityError:
            self.c.rollback()
            return "Нельзя удалить: запись используется в других данных."
        return None

    def row(self, table, rid):
        r = self.one("SELECT * FROM %s WHERE id=?" % table, (rid,))
        return dict(r) if r else None

    def simple_save(self, table, rid, v, cols):
        self.write(table, rid, {c: v.get(c) for c in cols})
        return None

    # ---------- списки выбора ----------
    def opts(self, table, label="name", where="", args=()):
        return [(r["id"], r["l"]) for r in self.q("SELECT id, %s AS l FROM %s %s ORDER BY l" % (label, table, where), args)]

    def site_opts(self, *_):
        return self.opts("sites")

    def room_opts(self, site_id=None):
        if site_id:
            return [(r["id"], r["name"]) for r in self.q("SELECT id,name FROM rooms WHERE site_id=? ORDER BY name", (site_id,))]
        return [(r["id"], r["l"]) for r in self.q(
            "SELECT r.id, s.name || ' / ' || r.name AS l FROM rooms r JOIN sites s ON s.id=r.site_id ORDER BY l")]

    def resource_opts(self, kind):
        if kind == "site":
            return self.site_opts()
        if kind == "room":
            return self.room_opts()
        if kind == "equipment":
            return [(r["id"], r["name"] + (" (неисправно)" if r["faulty"] else ""))
                    for r in self.q("SELECT id,name,faulty FROM equipment ORDER BY name")]
        return []

    def resp_opts(self, *_):
        o = [("o:%d" % r["id"], "Организатор: " + r["name"]) for r in self.q("SELECT id,name FROM organizers ORDER BY name")]
        v = [("v:%d" % r["id"], "Волонтёр: " + r["name"]) for r in self.q("SELECT id,name FROM volunteers ORDER BY name")]
        return o + v

    def resp_info(self, key):
        if not key:
            return "", ""
        t = "organizers" if key.startswith("o:") else "volunteers"
        r = self.one("SELECT name,phone FROM %s WHERE id=?" % t, (int(key[2:]),))
        return (r["name"], r["phone"] or "") if r else ("", "")

    def res_label(self, kind, rid):
        t = {"site": "sites", "room": "rooms", "equipment": "equipment"}[kind]
        r = self.one("SELECT name FROM %s WHERE id=?" % t, (rid,))
        if not r:
            return "?"
        if kind == "room":
            return self.room_label(rid)
        return r["name"]

    def room_label(self, rid):
        if not rid:
            return ""
        r = self.one("SELECT s.name || ' / ' || r.name AS l FROM rooms r JOIN sites s ON s.id=r.site_id WHERE r.id=?", (rid,))
        return r["l"] if r else ""

    def shift_opts(self):
        return [(r["id"], "%s (%s - %s)" % (r["name"], show(r["start"]), show(r["end"])))
                for r in self.q("SELECT id,name,start,end FROM shifts ORDER BY start")]

    # ---------- бронирование ----------
    def validate_booking(self, v, bid=None):
        s, e = v["start"], v["end"]
        if e <= s:
            return "Окончание бронирования должно быть позже времени выдачи."
        if v.get("returned"):
            return None
        kind, rid = v["kind"], v["res_id"]
        if kind == "equipment":
            eq = self.one("SELECT name,faulty FROM equipment WHERE id=?", (rid,))
            if eq and eq["faulty"]:
                return "Оборудование \"%s\" неисправно: бронирование невозможно." % eq["name"]
        c = self.one("SELECT b.*, o.name AS oname FROM bookings b LEFT JOIN organizers o ON o.id=b.organizer_id "
                     "WHERE b.kind=? AND b.res_id=? AND b.returned=0 AND b.id!=? AND b.start<? AND b.end>?",
                     (kind, rid, bid or 0, conv(e), conv(s)))
        if c:
            return ("Конфликт бронирования: \"%s\" уже занято с %s по %s (получатель: %s)."
                    % (self.res_label(kind, rid), show(c["start"]), show(c["end"]), c["oname"]))
        return None

    def save_booking(self, v, bid=None):
        err = self.validate_booking(v, bid)
        if err:
            return err
        old = self.row("bookings", bid) if bid else None
        data = {k: v[k] for k in ("kind", "res_id", "start", "end", "organizer_id", "comment")}
        ret = 1 if v.get("returned") else 0
        data["returned"] = ret
        data["returned_at"] = (old["returned_at"] if old and old["returned"] else now_iso()) if ret else None
        self.write("bookings", bid, data)
        return None

    def return_booking(self, bid):
        self.ex("UPDATE bookings SET returned=1, returned_at=? WHERE id=?", (now_iso(), bid))

    # ---------- смены и назначения ----------
    def save_shift(self, v, sid=None):
        if v["end"] <= v["start"]:
            return "Окончание смены должно быть позже начала."
        if v.get("room_id"):
            r = self.row("rooms", v["room_id"])
            if r and r["site_id"] != v["site_id"]:
                return "Выбранное помещение не относится к выбранной площадке."
        sid = self.write("shifts", sid, {k: v.get(k) for k in ("name", "start", "end", "site_id", "room_id", "descr")})
        self.c.execute("DELETE FROM shift_pos WHERE shift_id=?", (sid,))
        for t in v.get("positions") or []:
            self.c.execute("INSERT INTO shift_pos(shift_id,task_id) VALUES(?,?)", (sid, t))
        self.c.commit()
        return None

    def shift_positions(self, sid):
        return [(r["task_id"], r["name"]) for r in self.q(
            "SELECT sp.task_id, t.name FROM shift_pos sp JOIN vtasks t ON t.id=sp.task_id WHERE sp.shift_id=? ORDER BY sp.id", (sid,))]

    def shift_info(self, sid):
        return self.one("SELECT sh.*, s.name AS sname, r.name AS rname FROM shifts sh JOIN sites s ON s.id=sh.site_id "
                        "LEFT JOIN rooms r ON r.id=sh.room_id WHERE sh.id=?", (sid,))

    def validate_assignment(self, start, end, pos_vols, aid=None):
        seen = set()
        for vols in pos_vols:
            for vid in vols:
                name = self.row("volunteers", vid)["name"]
                if vid in seen:
                    return "Волонтёр \"%s\" указан на нескольких позициях одной смены." % name
                seen.add(vid)
                c = self.one("SELECT sh.name, a.start, a.end FROM assign_vol av JOIN assign_pos ap ON ap.id=av.pos_id "
                             "JOIN assignments a ON a.id=ap.assignment_id JOIN shifts sh ON sh.id=a.shift_id "
                             "WHERE av.volunteer_id=? AND a.id!=? AND a.start<? AND a.end>?", (vid, aid or 0, end, start))
                if c:
                    return ("Волонтёр \"%s\" уже назначен на пересекающуюся смену \"%s\" (%s - %s)."
                            % (name, c["name"], show(c["start"]), show(c["end"])))
        return None

    def assignment(self, aid):
        a = self.one("SELECT * FROM assignments WHERE id=?", (aid,))
        pos = []
        for p in self.q("SELECT ap.id, ap.task_id, t.name FROM assign_pos ap JOIN vtasks t ON t.id=ap.task_id "
                        "WHERE ap.assignment_id=? ORDER BY ap.id", (aid,)):
            vols = [r[0] for r in self.q("SELECT volunteer_id FROM assign_vol WHERE pos_id=? ORDER BY rowid", (p["id"],))]
            pos.append({"pos_id": p["id"], "task_id": p["task_id"], "name": p["name"], "vols": vols})
        return a, pos

    def save_assignment(self, shift_id, pos, aid=None):
        sh = self.shift_info(shift_id)
        err = self.validate_assignment(sh["start"], sh["end"], [p["vols"] for p in pos], aid)
        if err:
            return None, err
        if aid:
            keep = [p["pos_id"] for p in pos if p.get("pos_id")]
            for r in self.q("SELECT id FROM assign_pos WHERE assignment_id=?", (aid,)):
                if r["id"] not in keep:
                    self.c.execute("DELETE FROM assign_pos WHERE id=?", (r["id"],))
        else:
            aid = self.c.execute("INSERT INTO assignments(shift_id,start,end,site_id,room_id) VALUES(?,?,?,?,?)",
                                 (shift_id, sh["start"], sh["end"], sh["site_id"], sh["room_id"])).lastrowid
        for p in pos:
            pid = p.get("pos_id")
            if not pid:
                pid = self.c.execute("INSERT INTO assign_pos(assignment_id,task_id) VALUES(?,?)", (aid, p["task_id"])).lastrowid
            self.c.execute("DELETE FROM assign_vol WHERE pos_id=?", (pid,))
            for vid in p["vols"]:
                self.c.execute("INSERT INTO assign_vol(pos_id,volunteer_id) VALUES(?,?)", (pid, vid))
        self.c.commit()
        return aid, None

    # ---------- заявки ----------
    def save_request(self, v, rid=None):
        if v.get("room_id"):
            r = self.row("rooms", v["room_id"])
            if r and r["site_id"] != v["site_id"]:
                return "Выбранное помещение не относится к выбранной площадке."
        old = self.row("requests", rid) if rid else None
        status = v["status"]
        done = 1 if v.get("done") else 0
        if status == "выполнена":
            done = 1
        if old and old["done"] and not v.get("done") and status == "выполнена":
            status, done = "в работе", 0
        if done:
            status = "выполнена"
        data = {k: v.get(k) for k in ("dt", "wtype_id", "site_id", "room_id", "due", "urgent", "resp", "descr")}
        data["urgent"] = 1 if v.get("urgent") else 0
        data["status"] = status
        data["done"] = done
        data["done_at"] = (old["done_at"] if old and old["done"] else now_iso()) if done else None
        data["phone"] = self.resp_info(v.get("resp"))[1]
        rid = self.write("requests", rid, data)
        for t in v.get("notes") or []:
            self.c.execute("INSERT INTO request_notes(request_id,dt,text) VALUES(?,?,?)", (rid, now_iso(), t))
        self.c.commit()
        return None

    def request_notes(self, rid):
        return ["%s: %s" % (show(r["dt"]), r["text"]) for r in self.q(
            "SELECT dt,text FROM request_notes WHERE request_id=? ORDER BY id", (rid,))]

    def summary_requests(self, site_id=None, room_id=None, resp=None):
        now = datetime.now()
        out = []
        for r in self.q("SELECT r.*, w.name AS wname, s.name AS sname, rm.name AS rname FROM requests r "
                        "JOIN work_types w ON w.id=r.wtype_id JOIN sites s ON s.id=r.site_id "
                        "LEFT JOIN rooms rm ON rm.id=r.room_id WHERE r.done=0 AND r.status NOT IN ('выполнена','отменена')"):
            if site_id and r["site_id"] != site_id:
                continue
            if room_id and r["room_id"] != room_id:
                continue
            if resp and r["resp"] != resp:
                continue
            overdue = datetime.fromisoformat(r["due"]) < now
            urgent = bool(r["urgent"])
            new = r["status"] == "новая"
            if not (new or urgent or overdue):
                continue
            flags = [t for t, f in (("новая", new), ("срочная", urgent), ("просрочена", overdue)) if f]
            tag = "urgent" if urgent else ("overdue" if overdue else "new")
            rank = 0 if urgent else (1 if overdue else 2)
            d = dict(r)
            d.update(flags=", ".join(flags), tag=tag, rank=rank, resp_name=self.resp_info(r["resp"])[0],
                     place=r["sname"] + (" / " + r["rname"] if r["rname"] else ""))
            out.append(d)
        out.sort(key=lambda d: (bool(d["resp"]), d["rank"], d["due"]))
        return out

    # ---------- отчёты ----------
    def unfilled_positions(self, site_id=None):
        sql = ("SELECT ap.id AS pid, a.id AS aid, sh.name AS shname, a.start, a.end, s.name AS sname, r.name AS rname, "
               "t.name AS tname FROM assign_pos ap JOIN assignments a ON a.id=ap.assignment_id "
               "JOIN shifts sh ON sh.id=a.shift_id LEFT JOIN sites s ON s.id=a.site_id LEFT JOIN rooms r ON r.id=a.room_id "
               "JOIN vtasks t ON t.id=ap.task_id WHERE NOT EXISTS (SELECT 1 FROM assign_vol av WHERE av.pos_id=ap.id)")
        a = []
        if site_id:
            sql += " AND a.site_id=?"
            a.append(site_id)
        return self.q(sql + " ORDER BY a.start, ap.id", a)

    def lost_open(self):
        return self.q("SELECT l.*, s.name AS sname, r.name AS rname FROM lost l JOIN rooms r ON r.id=l.room_id "
                      "JOIN sites s ON s.id=r.site_id WHERE l.status='на хранении' ORDER BY l.found_at")

    def equipment_report(self, mode=None):
        out, now = [], datetime.now()
        if mode in (None, "faulty"):
            for e in self.q("SELECT id,name,descr FROM equipment WHERE faulty=1 ORDER BY name"):
                out.append(("Неисправно", e["name"], "", "", short(e["descr"], 50), None))
        if mode in (None, "notreturned"):
            for b in self.q("SELECT b.*, e.name AS ename, o.name AS oname FROM bookings b JOIN equipment e ON e.id=b.res_id "
                            "LEFT JOIN organizers o ON o.id=b.organizer_id WHERE b.kind='equipment' AND b.returned=0 ORDER BY b.start"):
                s, e = datetime.fromisoformat(b["start"]), datetime.fromisoformat(b["end"])
                st = "Не возвращено (срок вышел)" if e < now else ("Выдано, не возвращено" if s <= now else "Забронировано")
                out.append((st, b["ename"], show(b["start"]), show(b["end"]), b["oname"] or "", b["id"]))
        return out

    def bookings_report(self, p_from=None, p_to=None, site_id=None, room_id=None):
        out = []
        for b in self.q("SELECT b.*, o.name AS oname FROM bookings b LEFT JOIN organizers o ON o.id=b.organizer_id "
                        "WHERE b.kind IN ('site','room') AND b.returned=0 ORDER BY b.start"):
            if b["kind"] == "site":
                sid, rid = b["res_id"], None
            else:
                rm = self.row("rooms", b["res_id"])
                sid, rid = rm["site_id"], rm["id"]
            if site_id and sid != site_id:
                continue
            if room_id and rid != room_id:
                continue
            if p_from and b["end"] <= conv(p_from):
                continue
            if p_to and b["start"] >= conv(p_to):
                continue
            out.append((b["id"], self.row("sites", sid)["name"], self.row("rooms", rid)["name"] if rid else "(вся площадка)",
                        show(b["start"]), show(b["end"]), b["oname"] or ""))
        return out

    # ---------- демонстрационные данные ----------
    def seed(self):
        w = self.write
        now = datetime.now().replace(minute=0, second=0, microsecond=0)
        day = lambda n, h, m=0: (now + timedelta(days=n)).replace(hour=h, minute=m)
        S = {n: w("sites", None, {"name": n, "descr": d}) for n, d in [
            ("Главная сцена", "Основная концертная площадка фестиваля, 3000 зрителей."),
            ("Выставочный павильон", "Павильон для мастер-классов, лекций и регистрации участников."),
            ("Пляжная зона", "Открытая площадка у воды: лаунж, спортивные активности, пункт первой помощи.")]}
        R = {}
        for n, s, d in [("Гримёрка №1", "Главная сцена", "Гримёрка для артистов"),
                        ("Склад звукового оборудования", "Главная сцена", "Хранение и выдача звука и света"),
                        ("Зал А", "Выставочный павильон", "Зал на 120 мест с проектором"),
                        ("Зона регистрации", "Выставочный павильон", "Стойки регистрации и выдачи бейджей"),
                        ("Пункт первой помощи", "Пляжная зона", "Медицинский пункт"),
                        ("Лаунж-зона", "Пляжная зона", "Зона отдыха гостей")]:
            R[n] = w("rooms", None, {"site_id": S[s], "name": n, "descr": d})
        E = {}
        for n, f, d in [("Проектор Epson EB-X1", 0, "Яркость 3600 лм, HDMI"),
                        ("Проектор BenQ MH-2", 1, "Не включается, требуется ремонт блока питания"),
                        ("Радиостанция Baofeng №1", 0, "Рация для координаторов"),
                        ("Микрофон Shure SM58", 0, "Проводной вокальный микрофон"),
                        ("Ноутбук Lenovo ThinkPad", 0, "Ноутбук для презентаций"),
                        ("Акустическая система JBL", 0, "Активная колонка 500 Вт")]:
            E[n] = w("equipment", None, {"name": n, "faulty": f, "descr": d})
        O = {n: w("organizers", None, {"name": n, "phone": p}) for n, p in [
            ("Иванова Мария Сергеевна", "+7 900 111-22-33"), ("Петров Алексей Игоревич", "+7 900 222-33-44"),
            ("Соколова Дарья Андреевна", "+7 900 333-44-55")]}
        V = {n: w("volunteers", None, {"name": n, "phone": p, "comment": c}) for n, p, c in [
            ("Кузнецов Артём", "+7 911 100-10-01", "Опыт работы на фестивалях"),
            ("Морозова Елена", "+7 911 100-10-02", "Владеет английским языком"),
            ("Новиков Илья", "+7 911 100-10-03", "Есть удостоверение первой помощи"),
            ("Фёдорова Анна", "+7 911 100-10-04", "Работала звукорежиссёром"),
            ("Смирнов Павел", "+7 911 100-10-05", ""), ("Орлова Ксения", "+7 911 100-10-06", "Свободна по вечерам")]}
        T = {n: w("vtasks", None, {"name": n, "descr": d}) for n, d in [
            ("Регистрация участников", "Сверка списков и регистрация гостей"), ("Выдача бейджей", "Выдача и учёт бейджей"),
            ("Встреча гостей", "Встреча и сопровождение гостей на входе"), ("Помощь на сцене", "Помощь техникам и артистам"),
            ("Навигация", "Помощь гостям в ориентировании на территории"), ("Выдача оборудования", "Выдача и приём техники")]}
        sh = []
        for n, a, b, s, r, pos in [
                ("Утренняя смена регистрации", day(1, 8), day(1, 14), "Выставочный павильон", "Зона регистрации",
                 ["Регистрация участников", "Выдача бейджей", "Встреча гостей"]),
                ("Дневная смена на сцене", day(1, 12), day(1, 18), "Главная сцена", "Гримёрка №1", ["Помощь на сцене", "Навигация"]),
                ("Вечерняя смена у пляжа", day(1, 18), day(1, 23), "Пляжная зона", "Лаунж-зона", ["Навигация", "Встреча гостей"]),
                ("Смена выдачи оборудования", day(2, 10), day(2, 16), "Главная сцена", "Склад звукового оборудования", ["Выдача оборудования"])]:
            sid = w("shifts", None, {"name": n, "start": a, "end": b, "site_id": S[s], "room_id": R[r], "descr": "Рабочая смена фестиваля"})
            for p in pos:
                self.c.execute("INSERT INTO shift_pos(shift_id,task_id) VALUES(?,?)", (sid, T[p]))
            sh.append(sid)
        self.c.commit()
        plan = [[["Кузнецов Артём", "Морозова Елена"], [], ["Новиков Илья"]], [["Фёдорова Анна"], []], [["Смирнов Павел"], []]]
        for sid, vols in zip(sh, plan):
            pos = [{"task_id": t, "vols": [V[x] for x in vs]} for (t, _), vs in zip(self.shift_positions(sid), vols)]
            self.save_assignment(sid, pos)
        for kind, rid, a, b, org, c, ret in [
                ("room", R["Зал А"], day(1, 10), day(1, 14), "Иванова Мария Сергеевна", "Мастер-класс по звукорежиссуре", 0),
                ("equipment", E["Проектор Epson EB-X1"], day(1, 10), day(1, 14), "Иванова Мария Сергеевна", "Для мастер-класса в зале А", 0),
                ("equipment", E["Микрофон Shure SM58"], day(-2, 12), day(-1, 12), "Петров Алексей Игоревич", "Репетиция", 0),
                ("site", S["Пляжная зона"], day(2, 9), day(3, 21), "Соколова Дарья Андреевна", "Спортивный турнир", 0),
                ("equipment", E["Радиостанция Baofeng №1"], day(-3, 9), day(-2, 18), "Петров Алексей Игоревич", "Сдана в срок", 1),
                ("room", R["Гримёрка №1"], day(1, 18), day(1, 20), "Соколова Дарья Андреевна", "Подготовка артистов", 0)]:
            w("bookings", None, {"kind": kind, "res_id": rid, "start": a, "end": b, "organizer_id": O[org], "comment": c,
                                 "returned": ret, "returned_at": conv(b) if ret else None})
        WT = {n: w("work_types", None, {"name": n}) for n in [
            "Техническая неисправность", "Уборка территории", "Доставка и перенос оборудования", "Медицинская помощь", "Навигация и указатели"]}
        for dtv, st, wt, s, r, due, ur, resp, d, done in [
                (now - timedelta(hours=2), "новая", "Техническая неисправность", "Выставочный павильон", "Зал А", now + timedelta(days=1), 0, None,
                 "Заменить лампу проектора перед мастер-классом.", 0),
                (now - timedelta(hours=1), "назначена", "Техническая неисправность", "Главная сцена", "Гримёрка №1", now + timedelta(hours=3), 1,
                 "o:" + str(O["Петров Алексей Игоревич"]), "Нет звука в мониторах, проверить кабели и пульт.", 0),
                (now - timedelta(days=1), "в работе", "Уборка территории", "Пляжная зона", "Лаунж-зона", now - timedelta(hours=5), 0,
                 "v:" + str(V["Орлова Ксения"]), "Убрать мусор после вечернего мероприятия.", 0),
                (now - timedelta(hours=4), "новая", "Доставка и перенос оборудования", "Главная сцена", "Склад звукового оборудования",
                 now + timedelta(days=2), 0, "o:" + str(O["Соколова Дарья Андреевна"]), "Доставить две колонки на пляж.", 0),
                (now - timedelta(days=1), "ожидает", "Навигация и указатели", "Выставочный павильон", None, now + timedelta(days=1), 0,
                 "v:" + str(V["Смирнов Павел"]), "Ждём печать указателей.", 0),
                (now - timedelta(days=2), "выполнена", "Медицинская помощь", "Пляжная зона", "Пункт первой помощи", now - timedelta(days=1), 0,
                 "v:" + str(V["Новиков Илья"]), "Помощь посетителю с тепловым ударом.", 1),
                (now - timedelta(days=2), "отменена", "Уборка территории", "Главная сцена", None, now - timedelta(days=1), 0, None, "Заявка дублирует другую.", 0)]:
            rid = w("requests", None, {"dt": dtv, "status": st, "wtype_id": WT[wt], "site_id": S[s], "room_id": R[r] if r else None,
                                       "due": due, "urgent": ur, "resp": resp, "phone": self.resp_info(resp)[1], "descr": d,
                                       "done": done, "done_at": conv(due) if done else None})
        self.ex("INSERT INTO request_notes(request_id,dt,text) VALUES((SELECT id FROM requests WHERE status='назначена' LIMIT 1),?,?)",
                (now_iso(), "Техник выехал на место."))
        for f, n, r, d, st, ra, rt in [
                (now - timedelta(hours=3), "Смартфон Samsung Galaxy (чёрный)", "Зона регистрации", "Найден на стойке регистрации, экран с трещиной.", "на хранении", None, None),
                (now - timedelta(days=1), "Зонт синий", "Зал А", "Складной зонт с логотипом фестиваля.", "возвращена владельцу", now - timedelta(hours=3), "Петрова Н. И."),
                (now - timedelta(hours=20), "Ключи с брелоком", "Лаунж-зона", "Три ключа и брелок в виде якоря.", "на хранении", None, None)]:
            w("lost", None, {"found_at": f, "name": n, "room_id": R[r], "descr": d, "status": st, "returned_at": ra, "returned_to": rt})


def selftest():
    s = Store(":memory:")
    assert len(s.q("SELECT 1 FROM sites")) == 3 and len(s.q("SELECT 1 FROM assignments")) == 3
    base = datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(days=30)
    site = s.write("sites", None, {"name": "Тест"})
    room = s.write("rooms", None, {"site_id": site, "name": "Комната"})
    pr = s.write("equipment", None, {"name": "Проектор тест", "faulty": 0})
    bad = s.write("equipment", None, {"name": "Сломанный", "faulty": 1})
    org = s.one("SELECT id FROM organizers")[0]
    bk = lambda k, r, a, b: {"kind": k, "res_id": r, "start": base + timedelta(hours=a), "end": base + timedelta(hours=b),
                             "organizer_id": org, "comment": ""}
    assert s.save_booking(bk("room", room, 1, 3)) is None
    assert s.save_booking(bk("equipment", pr, 1, 3)) is None
    assert "Конфликт" in s.save_booking(bk("room", room, 2, 4))
    assert s.save_booking(bk("room", room, 3, 4)) is None
    assert "Конфликт" in s.save_booking(bk("equipment", pr, 0, 2))
    assert "неисправно" in s.save_booking(bk("equipment", bad, 1, 2))
    assert s.save_booking(bk("room", room, 5, 4)) is not None
    b1 = s.one("SELECT id FROM bookings WHERE kind='equipment' AND res_id=?", (pr,))[0]
    s.return_booking(b1)
    assert s.save_booking(bk("equipment", pr, 1, 3)) is None
    t = s.one("SELECT id FROM vtasks")[0]
    v = s.one("SELECT id FROM volunteers WHERE name LIKE 'Орлова%'")[0]
    mk = lambda n, a, b: s.write("shifts", None, {"name": n, "start": base + timedelta(hours=a), "end": base + timedelta(hours=b), "site_id": site})
    s1, s2, s3 = mk("A", 1, 5), mk("B", 4, 8), mk("C", 5, 9)
    for sid in (s1, s2, s3):
        s.c.execute("INSERT INTO shift_pos(shift_id,task_id) VALUES(?,?)", (sid, t))
    s.c.commit()
    a1, e = s.save_assignment(s1, [{"task_id": t, "vols": [v]}]); assert not e
    _, e = s.save_assignment(s2, [{"task_id": t, "vols": [v]}]); assert "пересекающуюся" in e
    a3, e = s.save_assignment(s3, [{"task_id": t, "vols": []}]); assert not e
    assert any(r["aid"] == a3 for r in s.unfilled_positions(site))
    assert len(s.unfilled_positions(site)) == 1 and len(s.unfilled_positions()) >= 4
    wt = s.one("SELECT id FROM work_types")[0]
    now = datetime.now()
    rq = lambda st, due, ur, resp=None: s.save_request({"dt": now, "status": st, "wtype_id": wt, "site_id": site, "room_id": None,
                                                       "due": due, "urgent": ur, "resp": resp, "descr": "t"})
    for st, due, ur, resp in [("новая", now + timedelta(days=5), 0, None), ("назначена", now - timedelta(days=1), 0, "o:1"),
                              ("в работе", now + timedelta(days=5), 0, "o:1"), ("назначена", now + timedelta(days=5), 1, "o:1"),
                              ("выполнена", now - timedelta(days=1), 1, None)]:
        assert rq(st, due, ur, resp) is None
    sm = s.summary_requests(site_id=site)
    assert [d["tag"] for d in sm] == ["new", "urgent", "overdue"], [d["tag"] for d in sm]
    sm_all = s.summary_requests()
    assert sm_all[0]["resp"] is None
    lo = len(s.lost_open()); assert lo == 2
    assert len(s.equipment_report("faulty")) >= 2 and all(r[0] != "Неисправно" for r in s.equipment_report("notreturned"))
    assert len(s.bookings_report(site_id=site)) == 2
    assert s.delete("sites", site) is not None
    return "OK"


def db_path():
    base = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
    try:
        p = os.path.join(base, ".w")
        open(p, "w").close()
        os.remove(p)
    except OSError:
        base = os.path.join(os.path.expanduser("~"), "OrganizerPult")
        os.makedirs(base, exist_ok=True)
    return os.path.join(base, "pult.db")


if __name__ == "__main__" and "--selftest" in sys.argv:
    print(selftest())
    sys.exit(0)

import tkinter as tk
from tkinter import ttk, messagebox, font as tkfont

BG, CARD, ACC, ACC2 = "#eef2f7", "#ffffff", "#0e7490", "#155e75"
C_NEW, C_URGENT, C_OVERDUE = "#fff3a0", "#fecaca", "#fed7aa"


def mk_tree(parent, cols, height=8):
    fr = ttk.Frame(parent)
    tree = ttk.Treeview(fr, columns=[c[0] for c in cols], show="headings", height=height, selectmode="browse")
    for cid, hdr, w in cols:
        tree.heading(cid, text=hdr)
        tree.column(cid, width=w, anchor="w", stretch=True)
    sb = ttk.Scrollbar(fr, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")
    return fr, tree


def sel_id(tree):
    s = tree.selection()
    return int(s[0]) if s else None


class Filter(ttk.Frame):
    def __init__(self, parent, label, provider, cmd, width=24):
        super().__init__(parent)
        self.provider, self.opts = provider, []
        ttk.Label(self, text=label).pack(side="left")
        self.cb = ttk.Combobox(self, state="readonly", width=width)
        self.cb.pack(side="left", padx=(4, 12))
        self.cb.bind("<<ComboboxSelected>>", lambda e: cmd())
        self.reload()

    def reload(self):
        cur = self.value()
        self.opts = [(None, "Все")] + list(self.provider())
        self.cb["values"] = [l for _, l in self.opts]
        idx = 0
        for i, (v, _) in enumerate(self.opts):
            if v == cur:
                idx = i
        self.cb.current(idx)

    def value(self):
        i = self.cb.current() if self.opts else -1
        return self.opts[i][0] if 0 <= i < len(self.opts) else None


class MultiRef(ttk.Frame):
    def __init__(self, parent, options):
        super().__init__(parent)
        self.opts, self.ids = options, []
        self.lb = tk.Listbox(self, height=5, width=48, activestyle="none", exportselection=False)
        self.lb.grid(row=0, column=0, columnspan=3, sticky="we")
        self.cb = ttk.Combobox(self, values=[l for _, l in options], state="readonly", width=38)
        self.cb.grid(row=1, column=0, pady=4, sticky="w")
        ttk.Button(self, text="Добавить", command=self.add).grid(row=1, column=1, padx=4)
        ttk.Button(self, text="Убрать", command=self.rm).grid(row=1, column=2)

    def add(self):
        i = self.cb.current()
        if i >= 0:
            self.ids.append(self.opts[i][0])
            self.redraw()

    def rm(self):
        s = self.lb.curselection()
        if s:
            del self.ids[s[0]]
            self.redraw()

    def redraw(self):
        names = dict(self.opts)
        self.lb.delete(0, "end")
        for k, i in enumerate(self.ids, 1):
            self.lb.insert("end", "%d. %s" % (k, names.get(i, "?")))

    def get(self):
        return list(self.ids)

    def set(self, ids):
        self.ids = list(ids or [])
        self.redraw()


class Notes(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.new = []
        self.lb = tk.Listbox(self, height=4, width=60, activestyle="none")
        self.lb.grid(row=0, column=0, columnspan=2, sticky="we")
        self.e = ttk.Entry(self, width=50)
        self.e.grid(row=1, column=0, pady=4, sticky="w")
        ttk.Button(self, text="Добавить комментарий", command=self.add).grid(row=1, column=1, padx=4)

    def add(self):
        t = self.e.get().strip()
        if t:
            self.new.append(t)
            self.lb.insert("end", "(новый) " + t)
            self.e.delete(0, "end")

    def set(self, existing):
        for t in existing or []:
            self.lb.insert("end", t)

    def get(self):
        t = self.e.get().strip()
        if t:
            self.add()
        return list(self.new)


class FormDialog(tk.Toplevel):
    def __init__(self, parent, title, fields, initial, validator, ok_text="Сохранить"):
        super().__init__(parent)
        self.title(title)
        self.configure(bg=BG)
        self.result = None
        self.fields, self.init, self.validator = fields, dict(initial or {}), validator
        self.w, self.vars, self.opts, self.labels, self.hints, self.populated = {}, {}, {}, {}, {}, set()
        self.transient(parent)
        self.resizable(False, False)
        body = ttk.Frame(self, padding=14)
        body.pack()
        for i, f in enumerate(fields):
            t = f["type"]
            lab = ttk.Label(body, text=f["label"] + (" *" if f.get("required") else ""))
            lab.grid(row=i, column=0, sticky="nw", padx=(0, 10), pady=4)
            self.labels[f["key"]] = lab
            if t == "text":
                w = tk.Text(body, width=48, height=f.get("h", 3), wrap="word", relief="solid", bd=1)
            elif t == "bool":
                v = tk.IntVar(value=int(bool(self.init.get(f["key"]))))
                self.vars[f["key"]] = v
                w = ttk.Checkbutton(body, text=f.get("text", ""), variable=v, command=lambda k=f["key"]: self.changed(k))
            elif t == "ref":
                w = ttk.Combobox(body, state="readonly", width=46)
                w.bind("<<ComboboxSelected>>", lambda e, k=f["key"]: self.changed(k))
            elif t == "ro":
                v = tk.StringVar()
                self.vars[f["key"]] = v
                w = ttk.Entry(body, textvariable=v, state="readonly", width=49)
            elif t == "multiref":
                w = MultiRef(body, f["options"](self.init) if callable(f["options"]) else f["options"])
                w.set(self.init.get(f["key"]))
            elif t == "notes":
                w = Notes(body)
                w.set(self.init.get("_notes"))
            else:
                w = ttk.Entry(body, width=49)
                x = self.init.get(f["key"], "")
                if isinstance(x, datetime):
                    x = x.strftime(FMT)
                elif t == "dt" and x:
                    x = show(x)
                w.insert(0, x if x is not None else "")
                w.bind("<KeyRelease>", lambda e, k=f["key"]: self.changed(k, False))
                w.bind("<Return>", lambda e: self.ok())
            w.grid(row=i, column=1, pady=4, sticky="w")
            self.w[f["key"]] = w
            if t == "dt" or f.get("hint"):
                h = ttk.Label(body, text=f.get("hint", "ДД.ММ.ГГГГ ЧЧ:ММ"), foreground="#64748b")
                h.grid(row=i, column=2, sticky="w", padx=8)
                self.hints[f["key"]] = h
            if t == "text":
                w.insert("1.0", self.init.get(f["key"]) or "")
        for f in fields:
            if f["type"] == "ref":
                self.fill_ref(f)
                self.populated.add(f["key"])
        self.update_state()
        bt = ttk.Frame(body)
        bt.grid(row=len(fields), column=0, columnspan=3, pady=(10, 0))
        ttk.Button(bt, text=ok_text, style="Accent.TButton", command=self.ok).pack(side="left", padx=6)
        ttk.Button(bt, text="Отмена", command=self.destroy).pack(side="left", padx=6)
        self.bind("<Escape>", lambda e: self.destroy())
        self.update_idletasks()
        x = parent.winfo_rootx() + max((parent.winfo_width() - self.winfo_width()) // 2, 0)
        y = parent.winfo_rooty() + 10
        self.geometry("+%d+%d" % (x, y))
        self.grab_set()
        self.wait_window()

    def raw(self, f):
        k, t, w = f["key"], f["type"], self.w[f["key"]]
        if t == "text":
            return w.get("1.0", "end").strip()
        if t == "bool":
            return self.vars[k].get()
        if t == "ref":
            i = w.current()
            o = self.opts.get(k, [])
            return o[i][0] if 0 <= i < len(o) else None
        if t == "ro":
            return self.vars[k].get()
        if t in ("multiref", "notes"):
            return w.get()
        return w.get().strip()

    def snapshot(self):
        d = dict(self.init)
        for f in self.fields:
            if f["type"] == "notes" or (f["type"] == "ref" and f["key"] not in self.populated):
                continue
            d[f["key"]] = self.raw(f)
        return d

    def fill_ref(self, f):
        k = f["key"]
        cur = self.snapshot().get(k)
        o = f["options"](self.snapshot()) if callable(f["options"]) else f["options"]
        o = list(o)
        if not f.get("required"):
            o = [(None, "(не выбрано)")] + o
        self.opts[k] = o
        w = self.w[k]
        w["values"] = [l for _, l in o]
        idx = -1
        for i, (v, _) in enumerate(o):
            if v == cur:
                idx = i
        if idx < 0 and not f.get("required"):
            idx = 0
        w.set(o[idx][1] if idx >= 0 else "")

    def changed(self, key, refill=True):
        if refill:
            for f in self.fields:
                if f.get("depends") == key:
                    self.fill_ref(f)
        self.update_state()

    def update_state(self):
        snap = self.snapshot()
        for f in self.fields:
            k = f["key"]
            if f["type"] == "ro" and f.get("compute"):
                self.vars[k].set(f["compute"](snap) or "")
            vis = f["visible_if"](snap) if f.get("visible_if") else True
            for wd in (self.labels[k], self.w[k], self.hints.get(k)):
                if wd is None:
                    continue
                if vis:
                    wd.grid()
                else:
                    wd.grid_remove()
            f["_vis"] = vis

    def ok(self):
        r = {}
        for f in self.fields:
            k, t = f["key"], f["type"]
            v = self.raw(f)
            if f.get("_vis", True) and f.get("required") and t in ("str", "text", "ref", "dt") and (v is None or v == ""):
                messagebox.showwarning("Проверьте данные", "Заполните поле: %s." % f["label"], parent=self)
                return
            if t == "dt":
                if v and f.get("_vis", True):
                    try:
                        v = parse_dt(v)
                    except ValueError as ex:
                        messagebox.showwarning("Проверьте данные", "%s: %s" % (f["label"], ex), parent=self)
                        return
                else:
                    v = None
            r[k] = v
        err = self.validator(r)
        if err:
            messagebox.showwarning("Проверьте данные", err, parent=self)
            return
        self.result = r
        self.destroy()


class CrudPage(ttk.Frame):
    def __init__(self, parent, app, spec):
        super().__init__(parent, padding=8)
        self.app, self.spec = app, spec
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="+ Добавить", style="Accent.TButton", command=self.add).pack(side="left", padx=(0, 4))
        ttk.Button(bar, text="Изменить", command=self.edit).pack(side="left", padx=2)
        if not spec.get("no_copy"):
            ttk.Button(bar, text="Копировать", command=self.copy).pack(side="left", padx=2)
        ttk.Button(bar, text="Удалить", command=self.delete).pack(side="left", padx=2)
        for text, fn in spec.get("buttons", []):
            ttk.Button(bar, text=text, command=lambda f=fn: self.run(f)).pack(side="left", padx=(10, 2))
        self.q = tk.StringVar()
        e = ttk.Entry(bar, textvariable=self.q, width=26)
        e.pack(side="right")
        e.bind("<KeyRelease>", lambda e: self.refresh())
        ttk.Label(bar, text="Поиск:").pack(side="right", padx=4)
        if spec.get("extra_filter"):
            self.chk = tk.IntVar(value=0)
            ttk.Checkbutton(bar, text=spec["extra_filter"], variable=self.chk, command=self.refresh).pack(side="right", padx=10)
        fr, self.tree = mk_tree(self, spec["cols"], 14)
        fr.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda e: self.edit())
        for tag, kw in spec.get("tags", {}).items():
            self.tree.tag_configure(tag, **kw)
        self.refresh()

    def refresh(self):
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        q = self.q.get().strip().lower()
        extra = self.chk.get() if hasattr(self, "chk") else 0
        for row in self.spec["rows"](extra):
            vals = row[1:]
            tag = row[0][1] if isinstance(row[0], tuple) else None
            rid = row[0][0] if isinstance(row[0], tuple) else row[0]
            if q and q not in " ".join(str(v) for v in vals).lower():
                continue
            self.tree.insert("", "end", iid=str(rid), values=vals, tags=(tag,) if tag else ())
        for k in keep:
            if self.tree.exists(k):
                self.tree.selection_set(k)

    def need(self):
        rid = sel_id(self.tree)
        if rid is None:
            messagebox.showinfo(APP, "Сначала выберите запись в списке.")
        return rid

    def run(self, fn):
        rid = self.need()
        if rid:
            fn(self, rid)
            self.app.refresh_all()

    def form(self, title, values, rid):
        fields = self.spec["fields"]()
        return FormDialog(self.app, title, fields, values, lambda v: self.spec["save"](v, rid)).result

    def add(self):
        if self.spec.get("add"):
            self.spec["add"](self)
        elif self.form("Добавить: " + self.spec["title"], self.spec.get("defaults", lambda: {})(), None):
            pass
        self.app.refresh_all()

    def edit(self):
        rid = self.need()
        if not rid:
            return
        self.edit_id(rid)

    def edit_id(self, rid):
        if self.spec.get("edit"):
            self.spec["edit"](self, rid)
        else:
            self.form("Изменить: " + self.spec["title"], self.spec["load"](rid), rid)
        self.app.refresh_all()

    def copy(self):
        rid = self.need()
        if rid:
            vals = self.spec["load"](rid)
            self.form("Копия: " + self.spec["title"], self.spec["copy_values"](vals), None)
            self.app.refresh_all()

    def delete(self):
        rid = self.need()
        if rid and messagebox.askyesno("Удаление", "Удалить выбранную запись?", parent=self.app):
            err = self.spec["delete"](rid)
            if err:
                messagebox.showwarning("Удаление невозможно", err, parent=self.app)
            self.app.refresh_all()


class AssignmentDialog(tk.Toplevel):
    def __init__(self, parent, store, aid=None):
        super().__init__(parent)
        self.s, self.aid, self.shift_id, self.pos = store, aid, None, []
        self.start = self.end = None
        self.title("Назначение волонтёров на смену")
        self.configure(bg=BG)
        self.transient(parent)
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Смена *").grid(row=0, column=0, sticky="w")
        self.shifts = store.shift_opts()
        self.cb = ttk.Combobox(body, state="readonly", width=70, values=[l for _, l in self.shifts])
        self.cb.grid(row=0, column=1, columnspan=3, sticky="w", pady=4)
        self.cb.bind("<<ComboboxSelected>>", lambda e: self.on_shift())
        self.info = ttk.Label(body, text="Выберите смену: время, площадка и помещение будут скопированы из смены.",
                              foreground="#334155", wraplength=760)
        self.info.grid(row=1, column=0, columnspan=4, sticky="w", pady=4)
        fr, self.tree = mk_tree(body, [("n", "№", 40), ("task", "Позиция волонтёра", 280), ("vols", "Закреплённые волонтёры", 420)], 6)
        fr.grid(row=2, column=0, columnspan=4, sticky="nsew", pady=6)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.on_pos())
        ttk.Label(body, text="Волонтёр").grid(row=3, column=0, sticky="w")
        self.vols = store.opts("volunteers")
        self.vcb = ttk.Combobox(body, state="readonly", width=40, values=[l for _, l in self.vols])
        self.vcb.grid(row=3, column=1, sticky="w")
        ttk.Button(body, text="Закрепить за выбранной позицией", command=self.assign).grid(row=3, column=2, padx=6, sticky="w")
        ttk.Label(body, text="На позиции").grid(row=4, column=0, sticky="nw", pady=6)
        self.lb = tk.Listbox(body, height=4, width=44, exportselection=False, activestyle="none")
        self.lb.grid(row=4, column=1, sticky="w", pady=6)
        ttk.Button(body, text="Снять выбранного волонтёра", command=self.unassign).grid(row=4, column=2, padx=6, sticky="nw", pady=6)
        bt = ttk.Frame(body)
        bt.grid(row=5, column=0, columnspan=4, pady=(8, 0))
        ttk.Button(bt, text="Сохранить", style="Accent.TButton", command=self.save).pack(side="left", padx=6)
        ttk.Button(bt, text="Закрыть", command=self.destroy).pack(side="left", padx=6)
        if aid:
            a, pos = store.assignment(aid)
            self.shift_id, self.pos = a["shift_id"], pos
            for i, (sid, _) in enumerate(self.shifts):
                if sid == a["shift_id"]:
                    self.cb.current(i)
            self.cb.configure(state="disabled")
            self.load_info()
        self.redraw()
        self.update_idletasks()
        self.geometry("+%d+%d" % (parent.winfo_rootx() + 60, parent.winfo_rooty() + 40))
        self.grab_set()
        self.wait_window()

    def load_info(self):
        sh = self.s.shift_info(self.shift_id)
        self.start, self.end = sh["start"], sh["end"]
        self.info.config(text="Время: %s - %s     Площадка: %s     Помещение: %s" % (
            show(sh["start"]), show(sh["end"]), sh["sname"], sh["rname"] or "не указано"))

    def on_shift(self):
        i = self.cb.current()
        if i < 0:
            return
        self.shift_id = self.shifts[i][0]
        self.load_info()
        self.pos = [{"pos_id": None, "task_id": t, "name": n, "vols": []} for t, n in self.s.shift_positions(self.shift_id)]
        self.redraw()

    def vname(self, vid):
        return dict(self.vols).get(vid, "?")

    def redraw(self):
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for i, p in enumerate(self.pos):
            self.tree.insert("", "end", iid=str(i), values=(i + 1, p["name"], ", ".join(self.vname(v) for v in p["vols"]) or "(никто не закреплён)"))
        for k in keep:
            if self.tree.exists(k):
                self.tree.selection_set(k)
        self.on_pos()

    def cur(self):
        s = self.tree.selection()
        return self.pos[int(s[0])] if s else None

    def on_pos(self):
        self.lb.delete(0, "end")
        p = self.cur()
        for v in (p["vols"] if p else []):
            self.lb.insert("end", self.vname(v))

    def assign(self):
        p = self.cur()
        if not self.shift_id:
            messagebox.showinfo(APP, "Сначала выберите смену.", parent=self)
            return
        if not p:
            messagebox.showinfo(APP, "Выберите позицию в списке.", parent=self)
            return
        i = self.vcb.current()
        if i < 0:
            messagebox.showinfo(APP, "Выберите волонтёра.", parent=self)
            return
        vid = self.vols[i][0]
        if vid in p["vols"]:
            return
        p["vols"].append(vid)
        err = self.s.validate_assignment(self.start, self.end, [x["vols"] for x in self.pos], self.aid)
        if err:
            p["vols"].remove(vid)
            messagebox.showwarning("Конфликт назначения", err, parent=self)
            return
        self.redraw()

    def unassign(self):
        p, s = self.cur(), self.lb.curselection()
        if p and s:
            del p["vols"][s[0]]
            self.redraw()

    def save(self):
        if not self.shift_id:
            messagebox.showinfo(APP, "Выберите смену.", parent=self)
            return
        aid, err = self.s.save_assignment(self.shift_id, self.pos, self.aid)
        if err:
            messagebox.showwarning("Конфликт назначения", err, parent=self)
            return
        self.destroy()


class App(tk.Tk):
    def __init__(self, store):
        super().__init__()
        self.s = store
        self.title(APP + " - фестиваль \"Открытый берег\"")
        self.geometry("1320x820")
        self.minsize(1100, 700)
        self.configure(bg=BG)
        self.pages = {}
        self.build_style()
        top = ttk.Frame(self)
        top.pack(fill="x", padx=16, pady=(10, 2))
        ttk.Label(top, text="Пульт организатора", style="App.TLabel").pack(side="left")
        ttk.Label(top, text="фестиваль \"Открытый берег\"", foreground="#475569").pack(side="left", padx=12, pady=(8, 0))
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=16, pady=(4, 12))
        self.tab_sum = ttk.Frame(self.nb)
        self.nb.add(self.tab_sum, text="  Сводка  ")
        self.build_summary()
        self.build_pages()
        self.refresh_all()
        self.after(60000, self.tick)

    def tick(self):
        self.summary_refresh()
        self.after(60000, self.tick)

    def build_style(self):
        fams = set(tkfont.families())
        fam = next((f for f in ("Segoe UI", "Helvetica Neue", "Arial") if f in fams), "TkDefaultFont")
        for n in ("TkDefaultFont", "TkTextFont", "TkMenuFont"):
            tkfont.nametofont(n).configure(family=fam, size=10)
        self.f_bold = tkfont.Font(family=fam, size=10, weight="bold")
        self.f_title = tkfont.Font(family=fam, size=18, weight="bold")
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure("TFrame", background=BG)
        st.configure("TLabel", background=BG)
        st.configure("TCheckbutton", background=BG)
        st.configure("App.TLabel", font=self.f_title, foreground="#164e63")
        st.configure("TButton", padding=(10, 5))
        st.configure("Accent.TButton", background=ACC, foreground="white")
        st.map("Accent.TButton", background=[("active", ACC2)])
        st.configure("Treeview", rowheight=26, background="white", fieldbackground="white")
        st.configure("Treeview.Heading", font=self.f_bold, background="#d9e2ec", padding=4)
        st.map("Treeview", background=[("selected", "#a5d8e6")], foreground=[("selected", "#0f172a")])
        st.configure("TNotebook", background=BG)
        st.configure("TNotebook.Tab", padding=(16, 7), font=self.f_bold)
        st.configure("TLabelframe", background=BG)
        st.configure("TLabelframe.Label", background=BG, font=self.f_bold)

    # ---------- сводка ----------
    def build_summary(self):
        p = self.tab_sum
        lf = ttk.LabelFrame(p, text="Заявки на помощь: новые, срочные и просроченные", padding=6)
        lf.pack(fill="both", expand=True, pady=(8, 4))
        fb = ttk.Frame(lf)
        fb.pack(fill="x", pady=(0, 4))
        self.f_site = Filter(fb, "Площадка:", self.s.site_opts, self.on_req_site, 20)
        self.f_site.pack(side="left")
        self.f_room = Filter(fb, "Помещение:", lambda: self.s.room_opts(self.f_site.value()), self.summary_refresh, 20)
        self.f_room.pack(side="left")
        self.f_resp = Filter(fb, "Ответственный:", self.s.resp_opts, self.summary_refresh, 28)
        self.f_resp.pack(side="left")
        ttk.Button(fb, text="Открыть заявку", style="Accent.TButton", command=self.open_request).pack(side="right")
        lg = ttk.Frame(lf)
        lg.pack(fill="x", pady=(0, 4))
        for txt, col in (("новая", C_NEW), ("срочная", C_URGENT), ("просроченная", C_OVERDUE)):
            tk.Label(lg, text="  %s  " % txt, bg=col, relief="solid", bd=1).pack(side="left", padx=(0, 8))
        fr, self.req_tree = mk_tree(lf, [("w", "Название работ", 250), ("due", "Желаемая дата и время", 140), ("resp", "Ответственный", 200),
                                         ("st", "Статус", 90), ("fl", "Признак", 150), ("pl", "Площадка / помещение", 250)], 7)
        fr.pack(fill="both", expand=True)
        self.req_tree.tag_configure("new", background=C_NEW)
        self.req_tree.tag_configure("urgent", background=C_URGENT)
        self.req_tree.tag_configure("overdue", background=C_OVERDUE)
        self.req_tree.bind("<Double-1>", lambda e: self.open_request())

        self.sub = ttk.Notebook(p)
        self.sub.pack(fill="both", expand=True, pady=(4, 8))
        # незаполненные позиции
        t1 = ttk.Frame(self.sub, padding=6)
        self.sub.add(t1, text="Незаполненные позиции волонтёров")
        b = ttk.Frame(t1)
        b.pack(fill="x", pady=(0, 4))
        self.f_usite = Filter(b, "Площадка:", self.s.site_opts, self.summary_refresh, 24)
        self.f_usite.pack(side="left")
        ttk.Button(b, text="Открыть назначение", style="Accent.TButton", command=self.open_assignment).pack(side="right")
        fr, self.un_tree = mk_tree(t1, [("sh", "Смена", 220), ("t", "Время", 240), ("s", "Площадка", 160), ("r", "Помещение", 180), ("p", "Позиция", 200)], 5)
        fr.pack(fill="both", expand=True)
        self.un_tree.bind("<Double-1>", lambda e: self.open_assignment())
        self.un_map = {}
        # вещи
        t2 = ttk.Frame(self.sub, padding=6)
        self.sub.add(t2, text="Вещи не возвращены")
        fr, self.lost_tree = mk_tree(t2, [("d", "Найдена", 140), ("n", "Название", 260), ("r", "Помещение", 240), ("s", "Площадка", 180), ("c", "Описание", 300)], 5)
        fr.pack(fill="both", expand=True)
        # оборудование
        t3 = ttk.Frame(self.sub, padding=6)
        self.sub.add(t3, text="Оборудование: не возвращено или неисправно")
        b = ttk.Frame(t3)
        b.pack(fill="x", pady=(0, 4))
        self.f_eq = Filter(b, "Показать:", lambda: [("faulty", "Только неисправное"), ("notreturned", "Только невозвращённое")], self.summary_refresh, 24)
        self.f_eq.pack(side="left")
        fr, self.eq_tree = mk_tree(t3, [("st", "Состояние", 200), ("n", "Оборудование", 260), ("a", "Выдача", 140), ("b", "Окончание", 140), ("o", "Получатель / описание", 300)], 5)
        fr.pack(fill="both", expand=True)
        # бронирования
        t4 = ttk.Frame(self.sub, padding=6)
        self.sub.add(t4, text="Забронированные площадки и помещения")
        b = ttk.Frame(t4)
        b.pack(fill="x", pady=(0, 4))
        self.bf_site = Filter(b, "Площадка:", self.s.site_opts, self.on_bk_site, 18)
        self.bf_site.pack(side="left")
        self.bf_room = Filter(b, "Помещение:", lambda: self.s.room_opts(self.bf_site.value()), self.summary_refresh, 18)
        self.bf_room.pack(side="left")
        ttk.Label(b, text="Период с:").pack(side="left")
        self.p_from = ttk.Entry(b, width=17)
        self.p_from.pack(side="left", padx=4)
        ttk.Label(b, text="по:").pack(side="left")
        self.p_to = ttk.Entry(b, width=17)
        self.p_to.pack(side="left", padx=4)
        ttk.Button(b, text="Применить", command=self.summary_refresh).pack(side="left", padx=4)
        ttk.Button(b, text="Сбросить период", command=self.reset_period).pack(side="left")
        fr, self.bk_tree = mk_tree(t4, [("s", "Площадка", 200), ("r", "Помещение", 220), ("a", "Начало", 150), ("b", "Окончание", 150), ("o", "Получатель", 240)], 5)
        fr.pack(fill="both", expand=True)

    def on_req_site(self):
        self.f_room.reload()
        self.summary_refresh()

    def on_bk_site(self):
        self.bf_room.reload()
        self.summary_refresh()

    def reset_period(self):
        self.p_from.delete(0, "end")
        self.p_to.delete(0, "end")
        self.summary_refresh()

    def summary_refresh(self):
        t = self.req_tree
        t.delete(*t.get_children())
        for d in self.s.summary_requests(self.f_site.value(), self.f_room.value(), self.f_resp.value()):
            t.insert("", "end", iid=str(d["id"]), tags=(d["tag"],), values=(
                d["wname"], show(d["due"]), d["resp_name"] or "(не назначен)", d["status"], d["flags"], d["place"]))
        t = self.un_tree
        t.delete(*t.get_children())
        self.un_map = {}
        for r in self.s.unfilled_positions(self.f_usite.value()):
            t.insert("", "end", iid=str(r["pid"]), values=(r["shname"], "%s - %s" % (show(r["start"]), show(r["end"])),
                                                           r["sname"] or "", r["rname"] or "", r["tname"]))
            self.un_map[str(r["pid"])] = r["aid"]
        t = self.lost_tree
        t.delete(*t.get_children())
        for r in self.s.lost_open():
            t.insert("", "end", iid=str(r["id"]), values=(show(r["found_at"]), r["name"], r["rname"], r["sname"], short(r["descr"], 60)))
        t = self.eq_tree
        t.delete(*t.get_children())
        for i, r in enumerate(self.s.equipment_report(self.f_eq.value())):
            t.insert("", "end", iid=str(i), values=r[:5])
        t = self.bk_tree
        t.delete(*t.get_children())
        try:
            pf = parse_dt(self.p_from.get(), False) if self.p_from.get().strip() else None
            pt = parse_dt(self.p_to.get(), True) if self.p_to.get().strip() else None
        except ValueError as ex:
            messagebox.showwarning("Период", str(ex), parent=self)
            pf = pt = None
        for r in self.s.bookings_report(pf, pt, self.bf_site.value(), self.bf_room.value()):
            t.insert("", "end", iid=str(r[0]), values=r[1:])
        n = (len(self.req_tree.get_children()), len(self.un_tree.get_children()), len(self.lost_tree.get_children()),
             len(self.eq_tree.get_children()), len(self.bk_tree.get_children()))
        titles = ["Незаполненные позиции волонтёров (%d)" % n[1], "Вещи не возвращены (%d)" % n[2],
                  "Оборудование: не возвращено или неисправно (%d)" % n[3], "Забронированные площадки и помещения (%d)" % n[4]]
        for i, tx in enumerate(titles):
            self.sub.tab(i, text=tx)

    def open_request(self):
        rid = sel_id(self.req_tree)
        if rid is None:
            messagebox.showinfo(APP, "Выберите заявку в списке.")
            return
        self.pages["requests"].edit_id(rid)

    def open_assignment(self):
        s = self.un_tree.selection()
        if not s:
            messagebox.showinfo(APP, "Выберите позицию в списке.")
            return
        AssignmentDialog(self, self.s, self.un_map[s[0]])
        self.refresh_all()

    # ---------- справочники и операции ----------
    def refresh_all(self):
        for p in self.pages.values():
            p.refresh()
        for f in (self.f_site, self.f_room, self.f_resp, self.f_usite, self.bf_site, self.bf_room):
            f.reload()
        self.summary_refresh()

    def page(self, parent, key, spec):
        pg = CrudPage(parent, self, spec)
        self.pages[key] = pg
        return pg

    def simple(self, title, table, cols, fields, rows_sql, row_fn=None, defaults=None, tags=None):
        s = self.s
        keys = [f["key"] for f in fields()]

        def rows(extra=0):
            return [row_fn(r) if row_fn else (r["id"],) + tuple(r[k] for k in (c[0] for c in cols)) for r in s.q(rows_sql)]

        def load(rid):
            return s.row(table, rid)

        def save(v, rid):
            return s.simple_save(table, rid, v, keys)

        def copy_values(v):
            v = dict(v)
            if "name" in v:
                v["name"] += " (копия)"
            return v
        return dict(title=title, cols=cols, rows=rows, fields=fields, load=load, save=save, copy_values=copy_values,
                    delete=lambda rid: s.delete(table, rid), defaults=defaults or (lambda: {}), tags=tags or {})

    def build_pages(self):
        s = self.s
        N = dict(key="name", label="Наименование", type="str", required=True)
        D = dict(key="descr", label="Описание", type="text")
        # справочники
        ref = ttk.Frame(self.nb)
        sub = ttk.Notebook(ref)
        sub.pack(fill="both", expand=True, padx=4, pady=6)
        specs = [
            ("sites", "Площадки", self.simple("Площадка", "sites", [("name", "Наименование", 300), ("descr", "Описание", 600)],
                                              lambda: [N, D], "SELECT * FROM sites ORDER BY name",
                                              lambda r: (r["id"], r["name"], short(r["descr"], 90)))),
            ("rooms", "Помещения", self.simple("Помещение", "rooms", [("name", "Наименование", 240), ("site", "Площадка", 220), ("descr", "Описание", 500)],
                                               lambda: [dict(key="site_id", label="Площадка", type="ref", required=True, options=s.site_opts), N, D],
                                               "SELECT r.*, s.name AS sname FROM rooms r JOIN sites s ON s.id=r.site_id ORDER BY s.name, r.name",
                                               lambda r: (r["id"], r["name"], r["sname"], short(r["descr"], 80)))),
            ("equipment", "Оборудование", self.simple("Оборудование", "equipment", [("name", "Наименование", 300), ("f", "Неисправно", 110), ("descr", "Описание", 500)],
                                                      lambda: [N, dict(key="faulty", label="Признак неисправности", type="bool", text="Оборудование неисправно"), D],
                                                      "SELECT * FROM equipment ORDER BY name",
                                                      lambda r: (("%d" % r["id"], "bad") if r["faulty"] else r["id"], r["name"], "Да" if r["faulty"] else "", short(r["descr"], 80)),
                                                      tags={"bad": dict(background="#fecaca")})),
            ("organizers", "Организаторы", self.simple("Организатор", "organizers", [("name", "ФИО", 340), ("phone", "Телефон", 200)],
                                                       lambda: [dict(N, label="ФИО"), dict(key="phone", label="Телефон", type="str")],
                                                       "SELECT * FROM organizers ORDER BY name")),
            ("volunteers", "Волонтёры", self.simple("Волонтёр", "volunteers", [("name", "ФИО", 300), ("phone", "Телефон", 160), ("comment", "Комментарий", 450)],
                                                    lambda: [dict(N, label="ФИО"), dict(key="phone", label="Телефон", type="str"), dict(key="comment", label="Комментарий", type="text")],
                                                    "SELECT * FROM volunteers ORDER BY name",
                                                    lambda r: (r["id"], r["name"], r["phone"], short(r["comment"], 70)))),
            ("vtasks", "Задачи волонтёров", self.simple("Задача волонтёров", "vtasks", [("name", "Наименование", 300), ("descr", "Описание", 600)],
                                                         lambda: [N, D], "SELECT * FROM vtasks ORDER BY name",
                                                         lambda r: (r["id"], r["name"], short(r["descr"], 90)))),
            ("wtypes", "Виды работ", self.simple("Вид работ", "work_types", [("name", "Название работ", 500)],
                                                 lambda: [dict(N, label="Название работ")], "SELECT * FROM work_types ORDER BY name")),
        ]
        for key, title, spec in specs:
            sub.add(self.page(sub, key, spec), text="  %s  " % title)
        # бронирование
        self.nb.add(self.page(self.nb, "bookings", self.booking_spec()), text="  Бронирование  ")
        # смены
        vol = ttk.Frame(self.nb)
        sv = ttk.Notebook(vol)
        sv.pack(fill="both", expand=True, padx=4, pady=6)
        sv.add(self.page(sv, "shifts", self.shift_spec()), text="  Смены  ")
        sv.add(self.page(sv, "assign", self.assign_spec()), text="  Назначение волонтёров на смены  ")
        self.nb.add(vol, text="  Смены волонтёров  ")
        self.nb.add(self.page(self.nb, "requests", self.request_spec()), text="  Заявки на помощь  ")
        self.nb.add(self.page(self.nb, "lost", self.lost_spec()), text="  Бюро находок  ")
        self.nb.add(ref, text="  Справочники  ")

    def booking_spec(self):
        s = self.s

        def fields():
            return [dict(key="kind", label="Что бронируется", type="ref", required=True, options=KINDS),
                    dict(key="res_id", label="Объект", type="ref", required=True, depends="kind",
                         options=lambda v: s.resource_opts(v.get("kind"))),
                    dict(key="start", label="Дата и время выдачи", type="dt", required=True),
                    dict(key="end", label="Дата и время окончания", type="dt", required=True),
                    dict(key="organizer_id", label="Получатель (организатор)", type="ref", required=True, options=lambda v: s.opts("organizers")),
                    dict(key="comment", label="Комментарий", type="text"),
                    dict(key="returned", label="Возврат / окончание", type="bool", text="Оборудование возвращено / бронирование завершено")]

        def rows(extra=0):
            out = []
            for b in s.q("SELECT b.*, o.name AS oname FROM bookings b LEFT JOIN organizers o ON o.id=b.organizer_id ORDER BY b.start DESC"):
                if extra and b["returned"]:
                    continue
                tag = "ret" if b["returned"] else ("late" if datetime.fromisoformat(b["end"]) < datetime.now() else None)
                out.append(((b["id"], tag), KIND_NAME[b["kind"]], s.res_label(b["kind"], b["res_id"]), show(b["start"]), show(b["end"]),
                            b["oname"] or "", "Возвращено" if b["returned"] else "Активно", short(b["comment"], 40)))
            return out

        def ret(page, rid):
            s.return_booking(rid)
        return dict(title="Бронирование", cols=[("k", "Что", 110), ("r", "Объект", 280), ("a", "Выдача", 140), ("b", "Окончание", 140),
                                                 ("o", "Получатель", 220), ("st", "Статус", 100), ("c", "Комментарий", 200)],
                    rows=rows, fields=fields, load=lambda rid: s.row("bookings", rid),
                    save=lambda v, rid: s.save_booking(v, rid), delete=lambda rid: s.delete("bookings", rid),
                    copy_values=lambda v: dict(v, returned=0, returned_at=None), extra_filter="Скрыть возвращённые",
                    buttons=[("Отметить возврат / окончание", ret)],
                    tags={"ret": dict(foreground="#6b7280"), "late": dict(background=C_OVERDUE)})

    def shift_spec(self):
        s = self.s

        def fields():
            return [dict(key="name", label="Наименование", type="str", required=True),
                    dict(key="start", label="Время начала", type="dt", required=True),
                    dict(key="end", label="Время окончания", type="dt", required=True),
                    dict(key="site_id", label="Площадка", type="ref", required=True, options=s.site_opts),
                    dict(key="room_id", label="Помещение", type="ref", depends="site_id",
                         options=lambda v: s.room_opts(v.get("site_id")) if v.get("site_id") else []),
                    dict(key="positions", label="Позиции волонтёров", type="multiref", options=lambda v: s.opts("vtasks")),
                    dict(key="descr", label="Описание", type="text")]

        def load(rid):
            d = s.row("shifts", rid)
            d["positions"] = [t for t, _ in s.shift_positions(rid)]
            return d

        def rows(extra=0):
            return [(r["id"], r["name"], show(r["start"]), show(r["end"]), r["sname"], r["rname"] or "", r["cnt"]) for r in s.q(
                "SELECT sh.*, s.name AS sname, r.name AS rname, (SELECT COUNT(*) FROM shift_pos p WHERE p.shift_id=sh.id) AS cnt "
                "FROM shifts sh JOIN sites s ON s.id=sh.site_id LEFT JOIN rooms r ON r.id=sh.room_id ORDER BY sh.start")]
        return dict(title="Смена", cols=[("n", "Наименование", 260), ("a", "Начало", 140), ("b", "Окончание", 140), ("s", "Площадка", 180),
                                         ("r", "Помещение", 200), ("c", "Позиций", 70)],
                    rows=rows, fields=fields, load=load, save=lambda v, rid: s.save_shift(v, rid),
                    delete=lambda rid: s.delete("shifts", rid),
                    copy_values=lambda v: dict(v, name=v["name"] + " (копия)"))

    def assign_spec(self):
        s = self.s

        def rows(extra=0):
            out = []
            for a in s.q("SELECT a.*, sh.name AS shname, st.name AS sname, r.name AS rname FROM assignments a JOIN shifts sh ON sh.id=a.shift_id "
                         "LEFT JOIN sites st ON st.id=a.site_id LEFT JOIN rooms r ON r.id=a.room_id ORDER BY a.start"):
                tot = s.one("SELECT COUNT(*) FROM assign_pos WHERE assignment_id=?", (a["id"],))[0]
                emp = s.one("SELECT COUNT(*) FROM assign_pos ap WHERE ap.assignment_id=? AND NOT EXISTS "
                            "(SELECT 1 FROM assign_vol av WHERE av.pos_id=ap.id)", (a["id"],))[0]
                out.append((a["id"], a["shname"], "%s - %s" % (show(a["start"]), show(a["end"])), a["sname"] or "", a["rname"] or "",
                            "%d из %d" % (tot - emp, tot)))
            return out
        return dict(title="Назначение", cols=[("sh", "Смена", 260), ("t", "Время", 260), ("s", "Площадка", 170), ("r", "Помещение", 190), ("f", "Позиции заполнены", 140)],
                    rows=rows, fields=lambda: [], load=lambda rid: {}, save=lambda v, rid: None, no_copy=True,
                    add=lambda page: AssignmentDialog(self, s),
                    edit=lambda page, rid: AssignmentDialog(self, s, rid),
                    delete=lambda rid: s.delete("assignments", rid))

    def request_spec(self):
        s = self.s

        def fields():
            return [dict(key="dt", label="Дата и время заявки", type="dt", required=True),
                    dict(key="status", label="Статус", type="ref", required=True, options=[(x, x) for x in REQ_STATUSES]),
                    dict(key="wtype_id", label="Название работ", type="ref", required=True, options=lambda v: s.opts("work_types")),
                    dict(key="site_id", label="Площадка", type="ref", required=True, options=s.site_opts),
                    dict(key="room_id", label="Помещение", type="ref", depends="site_id",
                         options=lambda v: s.room_opts(v.get("site_id")) if v.get("site_id") else []),
                    dict(key="due", label="Ожидаемая дата выполнения", type="dt", required=True),
                    dict(key="urgent", label="Срочность", type="bool", text="Срочная заявка"),
                    dict(key="resp", label="Ответственный", type="ref", options=s.resp_opts),
                    dict(key="phone", label="Телефон ответственного", type="ro", compute=lambda v: s.resp_info(v.get("resp"))[1]),
                    dict(key="descr", label="Описание", type="text"),
                    dict(key="done", label="Отметка о выполнении", type="bool", text="Заявка выполнена"),
                    dict(key="notes", label="Комментарии", type="notes")]

        def rows(extra=0):
            out, now = [], datetime.now()
            for r in s.q("SELECT r.*, w.name AS wname, st.name AS sname, rm.name AS rname FROM requests r JOIN work_types w ON w.id=r.wtype_id "
                         "JOIN sites st ON st.id=r.site_id LEFT JOIN rooms rm ON rm.id=r.room_id ORDER BY r.dt DESC"):
                if extra and (r["done"] or r["status"] == "отменена"):
                    continue
                tag = "done" if r["done"] or r["status"] == "отменена" else ("urgent" if r["urgent"] else None)
                out.append(((r["id"], tag), show(r["dt"]), r["status"], r["wname"], r["sname"] + (" / " + r["rname"] if r["rname"] else ""),
                            show(r["due"]), "Да" if r["urgent"] else "", s.resp_info(r["resp"])[0]))
            return out

        def load(rid):
            d = s.row("requests", rid)
            d["_notes"] = s.request_notes(rid)
            return d

        def copy_values(v):
            return dict(v, status="новая", done=0, _notes=[])
        return dict(title="Заявка на помощь", cols=[("dt", "Дата заявки", 130), ("st", "Статус", 90), ("w", "Название работ", 240), ("p", "Место", 230),
                                                     ("d", "Ожидаемая дата", 130), ("u", "Срочно", 60), ("r", "Ответственный", 200)],
                    rows=rows, fields=fields, load=load, save=lambda v, rid: s.save_request(v, rid), delete=lambda rid: s.delete("requests", rid),
                    copy_values=copy_values, extra_filter="Только активные",
                    defaults=lambda: {"dt": datetime.now(), "status": "новая", "due": datetime.now() + timedelta(days=1)},
                    tags={"done": dict(foreground="#6b7280"), "urgent": dict(background=C_URGENT)})

    def lost_spec(self):
        s = self.s

        def fields():
            ret = lambda v: v.get("status") == "возвращена владельцу"
            return [dict(key="found_at", label="Дата и время находки", type="dt", required=True),
                    dict(key="name", label="Название", type="str", required=True),
                    dict(key="room_id", label="Помещение, где нашли", type="ref", required=True, options=lambda v: s.room_opts()),
                    dict(key="descr", label="Описание", type="text"),
                    dict(key="status", label="Статус", type="ref", required=True, options=[(x, x) for x in LOST_STATUSES]),
                    dict(key="returned_at", label="Дата и время возврата", type="dt", required=True, visible_if=ret),
                    dict(key="returned_to", label="Кому возвращена", type="str", required=True, visible_if=ret)]

        def save(v, rid):
            data = {k: v.get(k) for k in ("found_at", "name", "room_id", "descr", "status", "returned_at", "returned_to")}
            if v["status"] != "возвращена владельцу":
                data["returned_at"], data["returned_to"] = None, None
            s.write("lost", rid, data)
            return None

        def rows(extra=0):
            out = []
            for r in s.q("SELECT l.*, r.name AS rname, st.name AS sname FROM lost l JOIN rooms r ON r.id=l.room_id JOIN sites st ON st.id=r.site_id ORDER BY l.found_at DESC"):
                out.append(((r["id"], "ret" if r["status"] != "на хранении" else None), show(r["found_at"]), r["name"], r["sname"] + " / " + r["rname"],
                            r["status"], show(r["returned_at"]), r["returned_to"] or ""))
            return out
        return dict(title="Потерянная вещь", cols=[("d", "Найдена", 140), ("n", "Название", 260), ("r", "Место находки", 280), ("s", "Статус", 150),
                                                   ("ra", "Возвращена", 140), ("rt", "Кому", 200)],
                    rows=rows, fields=fields, load=lambda rid: s.row("lost", rid), save=save, delete=lambda rid: s.delete("lost", rid),
                    copy_values=lambda v: dict(v, name=v["name"] + " (копия)", status="на хранении", returned_at=None, returned_to=None),
                    defaults=lambda: {"found_at": datetime.now(), "status": "на хранении"}, tags={"ret": dict(foreground="#6b7280")})


if __name__ == "__main__":
    App(Store(db_path())).mainloop()
