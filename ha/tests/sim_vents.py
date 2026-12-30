#!/usr/bin/env python3
"""Offline simulation of keenect's Keen vent handling: fake HA, fake vents, virtual clock.

    python3 ha/tests/sim_vents.py [path/to/keenect_ha.py]

Runs in a few seconds and talks to nothing. Exit code 1 if a check fails.
"""
import ast, heapq, json, sys, threading, types
from pathlib import Path

SRC = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parents[1] / "pyscript/keenect_ha.py")


class Clock:
    """One task runs at a time; task.sleep() hands control back to run()."""
    def __init__(self):
        self.now, self.q, self.n, self.back = 1_800_000_000.0, [], 0, threading.Semaphore(0)
        self.local = threading.local()

    def at(self, t, fn):
        self.n += 1
        heapq.heappush(self.q, (t, self.n, fn))

    def spawn(self, fn, *a):
        go = threading.Semaphore(0)

        def body():
            self.local.go = go
            go.acquire()
            try:
                fn(*a)
            finally:
                self.back.release()
        threading.Thread(target=body, daemon=True).start()
        self.at(self.now, lambda: (go.release(), self.back.acquire()))

    def sleep(self, d):
        go = self.local.go
        self.at(self.now + d, lambda: (go.release(), self.back.acquire()))
        self.back.release()
        go.acquire()

    def run(self, seconds):
        end = self.now + seconds
        while self.q and self.q[0][0] <= end:
            t, _, fn = heapq.heappop(self.q)
            self.now = max(self.now, t)
            fn()
        self.now = end


class Vent:
    def __init__(self):
        self.level, self.pos = 0, 0       # really / as HA shows it
        self.reach, self.obey, self.pairing, self.obstructed = True, True, False, False
        self.sends = []


class Sim:
    def __init__(self):
        self.c, self.vents, self.permits, self.logs, self.published = Clock(), {}, [], [], {}
        self.states, self.crashes = {}, []
        self.phone, self.open_until, self.devices, self.strangers = [], 0, ["radio"], []
        self.permit_error, self.phone_errors = "", 0
        sim = self

        class State:
            def get(self, e):
                e = str(e)
                if e in sim.vents:
                    return "open" if sim.vents[e].pos else "closed"
                if e in sim.published:
                    return sim.published[e][0]
                if e not in sim.states:
                    raise NameError(e)
                return sim.states[e]

            def getattr(self, e):
                return {"current_position": sim.vents[e].pos} if e in sim.vents else {}

            def persist(self, e, default_value=None):
                sim.published.setdefault(e, (default_value, {}))

            def set(self, e, v, attrs=None, **k):
                sim.published[e] = (v, attrs or {})

        class Log:
            def __getattr__(self, lvl):
                return lambda m: (sim.logs.append((sim.c.now, lvl, m)),
                                  sim.crashes.append(m) if "crashed" in m else None)

        def set_pos(entity_id, position, blocking=False):
            v = sim.vents[entity_id]
            v.sends.append((sim.c.now, position))
            if not v.reach:
                if blocking:
                    raise RuntimeError("ZIGBEE_DELIVERY_FAILED")
                return
            v.pos = position
            if v.obey and not v.obstructed:
                v.level = position

        def permit(domain, name, duration=0, blocking=False, **k):
            if domain == "notify":
                if sim.phone_errors:
                    sim.phone_errors -= 1
                    raise RuntimeError("push failed")
                sim.phone.append(k["message"])
                return
            if not duration:
                if sim.permit_error == "open+close":
                    raise RuntimeError("timeout")
                sim.open_until = sim.c.now
                return
            sim.open_until = sim.c.now + duration
            sim.permits.append(sim.c.now)

            def join():
                if sim.c.now >= sim.open_until:
                    return
                for v in sim.vents.values():
                    if v.pairing:
                        v.pairing, v.reach = False, True
                sim.devices += sim.strangers
                sim.strangers = []
            sim.c.at(sim.c.now + 12, join)
            if sim.permit_error:
                raise RuntimeError("timeout")

        class Any:
            def __getattr__(self, k):
                return lambda *a, **kw: None
        deco = lambda *a, **k: (lambda f: f)
        tree = ast.parse(SRC.read_text().replace("await ", ""))
        tree.body = [n for n in tree.body if not (
            isinstance(n, (ast.Import, ast.ImportFrom)) and "home" in ast.unparse(n) or "zigpy" in ast.unparse(n)[:12])]
        g = {"state": State(), "log": Log(), "hass": None,
             "task": types.SimpleNamespace(create=self.c.spawn, sleep=self.c.sleep, unique=lambda *a, **k: None,
                                           executor=lambda *a, **k: None),
             "cover": types.SimpleNamespace(set_cover_position=set_pos),
             "service": types.SimpleNamespace(call=permit),
             "time_trigger": deco, "state_trigger": deco, "event_trigger": deco, "pyscript_compile": lambda f: f}
        g["service"] = type("S", (), {"call": staticmethod(permit), "__call__": lambda s, *a, **k: a[0] if a and callable(a[0]) else (lambda f: f)})()
        for n in ("switch number light input_text input_select input_boolean input_number mqtt "
                  "persistent_notification climate homeassistant event").split():
            g[n] = Any()
        exec(compile(tree, str(SRC), "exec"), g)
        self.g, self.st = g, g["_st"]
        g["time_mod"] = types.SimpleNamespace(time=lambda: self.c.now)
        self.dead = set()
        self.temps = {}
        self.enabled, self.bypass, self.mode = True, False, "HEAT"
        zones = {}
        for zn, ids in {"ben": ["ben"], "gene": ["gene"], "mbr": ["mbr_1", "mbr_2"]}.items():
            vids = [f"cover.keen_{i}_zha" for i in ids]
            for v in vids:
                self.vents[v] = Vent()
                b = v.split(".")[1]
                self.states[f"sensor.{b}_temperature"] = self.states[f"sensor.{b}_pressure"] = "70"
            zones[zn] = {"vents": vids, "vent_type": "cover", "heat_max_vo": 100, "cool_max_vo": 100,
                         "heat_min_vo": 15, "cool_min_vo": 15, "fan_vo": 30,
                         "health_sensors": [], "health_sensors_temp": []}
            self.temps[zn] = "IDLE"
        self.reports_alive = True
        self.states["switch.hvac_controller_bypass"] = self.states["switch.hvac_controller_cool"] = "off"
        self.room = {zn: 64.0 for zn in zones}
        self.furnace = [130, 0.7]         # supply °F, pressure hPa; None = not reporting

        def sensors():
            for e, x in (("sensor.hvac_controller_supply_temperature", self.furnace[0]),
                         ("sensor.hvac_controller_pressure_delta", self.furnace[1])):
                self.states[e] = "unavailable" if x is None else str(x)
            self.states["switch.hvac_controller_heat"] = "on" if self.st["hvac_on"] else "off"
            self.states["binary_sensor.hvac_controller_supply_sensor_fault"] = "off"

        def eval_zone(zn):
            if zn in self.dead:
                return None
            sensors()
            return {"op": self.temps[zn], "temp": self.room[zn]}

        def apply(results):
            for zn, res in results.items():
                self.st["zone_states"][zn] = res["op"]
                if res["op"] in ("HEATING", "COOLING"):
                    g["_set_vent"](zn, 100)

        def on():
            self.st.update(hvac_on=True, main_state="HEATING", hvac_off_time=None, vents_closed_after_off=True)

        def off(emergency=False):
            self.st.update(hvac_on=False, main_state="IDLE", hvac_off_time=self.c.now, vents_closed_after_off=False)
        nop = lambda *a, **k: None
        self.real_apply = g["_apply_zone_vents"]
        self.real_eta = g["_update_eta_sensors"]
        g.update(ZONES=zones, _eval_zone=eval_zone, _apply_zone_vents=apply, _hvac_turn_on=on, _hvac_turn_off=off,
                 _enabled=lambda: self.enabled, _bypass_active=lambda: self.bypass, _hvac_mode=lambda: self.mode,
                 _circ_enabled=lambda: False, _vent_delay=lambda: 180, _hvac_push=nop, _update_status=nop,
                 _save_if_changed=nop, _track_cost=nop, _update_eta_sensors=nop, _enforce_away_setpoints=nop,
                 _state_report_ts=lambda e: self.c.now if self.reports_alive else self.t0)
        self.t0 = self.c.now
        g["_zha_gateway"] = lambda h: types.SimpleNamespace(
            application_controller=types.SimpleNamespace(devices={d: None for d in self.devices}))
        g["_entity_registry"] = types.SimpleNamespace(async_get=lambda h: types.SimpleNamespace(
            async_get=lambda vid: types.SimpleNamespace(unique_id=vid.ljust(23)[:23] + "-1")))
        self.has_fix = "_read_vent" in g
        if self.has_fix:
            def read(vid):
                v = self.vents[vid]
                if not v.reach:
                    raise RuntimeError("timeout")
                return (True, 255) if v.obstructed else (v.level > 0, round(v.level * 254 / 100))
            g["_read_vent"] = read
        self.every(15, "periodic_eval", 1)
        self.every(30, "retry_vent_faults", 4)
        self.every(600, "_poll_keen_real_status", 7)

    def every(self, period, name, first):
        fn = self.g.get(name)
        if fn is None:
            return

        def tick():
            self.c.at(self.c.now + period, tick)
            self.c.spawn(fn)
        self.c.at(self.c.now + first, tick)

    def label(self, n):
        return self.published.get(f"sensor.keenect_vent_real_{n}", ("?",))[0]

    def v(self, n):
        return self.vents[f"cover.keen_{n}_zha"]


fails = 0


def check(what, ok, detail=""):
    global fails
    fails += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {what}{'' if ok else '  -> ' + str(detail)}")


def scenario(fn):
    print(fn.__doc__)
    s = Sim()
    try:
        fn(s)
    except Exception as e:
        check("scenario ran", False, repr(e))
    check("no crashes", not s.crashes, s.crashes[:2])


def normal(s):
    """1. Normal heat cycle"""
    s.c.run(60); s.temps["gene"] = "HEATING"; s.c.run(120)
    check("gene opened, others closed", (s.v("gene").level, s.v("ben").level) == (100, 0))
    check("no airflow relief", not s.st["airflow_relief"])
    s.temps["gene"] = "IDLE"; s.c.run(120)
    check("still open during blower spin-down", s.v("gene").level == 100)
    s.c.run(120)
    check("closed after the delay", s.v("gene").level == 0)
    check("one open and one close sent", len(s.v("gene").sends) == 2, s.v("gene").sends)
    check("joining never opened", not s.permits)


def lost_pairing(s):
    """2. 2026-12-24: vent open, off the network, blinking green; keenect must fix it alone"""
    s.temps["gene"] = "HEATING"; s.c.run(300)
    v = s.v("gene"); v.reach, v.pairing = False, True
    s.temps["gene"] = "IDLE"; s.c.run(420)
    check("rejoined and closed without help", v.reach and v.level == 0, (v.reach, v.level))
    check("joining opened once", len(s.permits) == 1, len(s.permits))
    check("shown as closed again", s.label("gene") == "closed", s.label("gene"))


def lost_dead(s):
    """3. Vent unreachable for a day (no power), fixed by hand afterwards"""
    s.temps["gene"] = "HEATING"; s.c.run(300)
    v = s.v("gene"); v.reach = False
    s.temps["gene"] = "IDLE"; s.c.run(420)
    check("shown OFFLINE although HA has a position", s.label("gene") == "OFFLINE", s.label("gene"))
    n0 = len(v.sends); s.c.run(86400 - 420)
    check("joining windows limited", 1 <= len(s.permits) <= 12, len(s.permits))
    check("retries about every 5 min, not every 15 s", 200 < len(v.sends) - n0 < 400, len(v.sends) - n0)
    check("other vents only get the normal close", len(s.v("ben").sends) <= 1, s.v("ben").sends[:3])
    v.reach = True; s.c.run(400)
    check("closed once reachable", v.level == 0 and s.label("gene") == "closed", (v.level, s.label("gene")))


def acked_not_moved(s):
    """4. Vent acknowledges the close but does not move"""
    s.temps["gene"] = "HEATING"; s.c.run(300)
    v = s.v("gene"); v.obey = False
    s.temps["gene"] = "IDLE"; s.c.run(420)
    check("shown STUCK", s.label("gene") == "STUCK", s.label("gene"))
    check("joining not opened (it is on the network)", not s.permits)
    v.obey = True; s.c.run(400)
    check("closed and cleared later", v.level == 0 and s.label("gene") == "closed", (v.level, s.label("gene")))


def stuck_closed(s):
    """5. Only calling room's vent stays closed: others open only if the furnace shows strain"""
    s.c.run(30); s.v("gene").obey = False
    s.temps["gene"] = "HEATING"; s.c.run(600)
    check("normal furnace readings: other rooms stay closed", not s.st["airflow_relief"] and not s.v("ben").sends[1:]
          and s.v("ben").level == 0, (s.st["airflow_relief"], s.v("ben").sends))
    s.furnace[0] = 146; s.c.run(60)
    check("hot supply air: other rooms opened", s.v("ben").level == 30, s.v("ben").level)
    s.furnace[0] = 130; s.c.run(300)
    check("they stay open for the rest of the call", s.v("ben").level == 30, s.v("ben").level)
    s.v("gene").obey = True; s.c.run(400)
    check("closed again once the vent opens", s.v("gene").level == 100 and s.v("ben").level == 0,
          (s.v("gene").level, s.v("ben").level))


def obstructed(s):
    """6. Obstructed vent (reads 255)"""
    s.temps["gene"] = "HEATING"; s.c.run(300)
    s.v("gene").obstructed = True
    s.temps["gene"] = "IDLE"; s.c.run(420)
    p = s.published.get("sensor.keenect_vent_real_gene", ("", {}))
    check("STUCK with the reason", p[0] == "STUCK" and "obstructed" in str(p[1].get("problem")), p)


def dead_sensors(s):
    """7. All room sensors lost for 5 min while idle, then back"""
    s.c.run(60); s.dead = {"ben", "gene", "mbr"}; s.c.run(300)
    n = [len(v.sends) for v in s.vents.values()]
    check("at most one move per vent (was a pair every 15 s)", max(n) <= 1, n)
    s.dead = set(); s.c.run(60)
    check("closed again after recovery", all(v.level == 0 for v in s.vents.values()))


def one_dead_sensor(s):
    """8. One dead sensor while another room heats"""
    s.c.run(30); s.dead = {"ben"}; s.temps["gene"] = "HEATING"; s.c.run(600)
    check("no flapping", len(s.v("ben").sends) <= 1, len(s.v("ben").sends))
    check("parked at fan position", s.v("ben").level == 30, s.v("ben").level)


def bypass(s):
    """9. Bypass with one unreachable vent, then recovery"""
    s.c.run(30); s.v("gene").reach = False; s.bypass = True; s.c.run(240)
    check("reachable vents open", s.v("ben").level == 100 and s.v("mbr_1").level == 100)
    check("unreachable one shown OFFLINE", s.label("gene") == "OFFLINE", s.label("gene"))
    s.v("gene").reach = True; s.c.run(300)
    check("opened once reachable", s.v("gene").level == 100, s.v("gene").level)
    s.bypass = False; s.c.run(260)
    check("all closed after bypass", all(v.level == 0 for v in s.vents.values()), [v.level for v in s.vents.values()])


def silent(s):
    """10. Idle vent drops off unnoticed; and one that is silent but still answers"""
    s.c.run(60); s.reports_alive = False; s.t0 = s.c.now
    s.v("gene").reach, s.v("gene").pairing = False, True
    s.c.run(5400)
    check("gene rejoined without any vent command", s.v("gene").reach)
    check("answering vents not called OFFLINE", s.label("ben") == "closed", s.label("ben"))
    check("nothing was moved", not s.v("ben").sends, s.v("ben").sends)


def superseded(s):
    """11. New command while the previous one is still being retried"""
    v = s.v("gene"); v.reach = False
    s.g["_set_vent"]("gene", 100); s.c.run(8)
    v.reach = True; s.g["_set_vent"]("gene", 40); s.c.run(60)
    late = [p for t, p in v.sends if p == 100]
    check("old command not re-sent", len(late) == 1, v.sends)


def disabled(s):
    """12. keenect disabled: a vent it does not control must not be moved"""
    s.temps["gene"] = "HEATING"; s.c.run(300)
    s.v("gene").reach = False; s.temps["gene"] = "IDLE"; s.c.run(400)
    s.enabled = False; s.c.run(5); n = len(s.v("gene").sends)
    s.v("gene").reach = True; s.c.run(700)
    check("no command sent", len(s.v("gene").sends) == n)
    check("fault cleared by asking", not s.st.get("vent_fault"), s.st.get("vent_fault"))


def closes_early(s):
    """13. Joining is closed once the vent is back, and stays open for a second lost vent"""
    s.temps["gene"] = "HEATING"; s.c.run(300)
    s.v("gene").reach, s.v("gene").pairing = False, True
    s.temps["gene"] = "IDLE"
    while not s.permits:
        s.c.run(5)
    s.c.run(60)
    check("vent back and joining closed within 60 s", s.v("gene").reach and s.open_until <= s.c.now,
          (s.v("gene").reach, s.open_until - s.c.now))
    check("no phone alert for the vent itself", not s.phone, s.phone)
    for n in ("ben", "gene"):
        s.v(n).reach = False
        s.g["_vent_failed"](f"cover.keen_{n}_zha", 0, ("lost", "test"))
    s.v("ben").reach = True; s.g["_vent_ok"]("cover.keen_ben_zha")
    check("still open for the other lost vent", s.open_until > s.c.now)


def stranger(s):
    """14. An unknown device joins during a window"""
    s.temps["gene"] = "HEATING"; s.c.run(300)
    s.v("gene").reach, s.v("gene").pairing = False, True; s.strangers = ["aa:bb:cc:dd:ee:ff:00:11"]
    s.temps["gene"] = "IDLE"; s.c.run(900)
    check("one phone alert with its address", len(s.phone) == 1 and "aa:bb:cc" in s.phone[0], s.phone)
    check("watch ended", s.st["rejoin_known"] is None)
    s.devices.append("added-by-user"); s.c.run(600)
    check("no alert outside a window", len(s.phone) == 1, s.phone)


def rejoin_vent_new(s):
    """15. The lost vent comes back as a new device"""
    s.temps["gene"] = "HEATING"; s.c.run(300)
    s.v("gene").reach, s.v("gene").pairing = False, True
    s.strangers = ["cover.keen_gene_zha".ljust(23)]
    s.temps["gene"] = "IDLE"; s.c.run(900)
    check("no alert for our own vent", s.v("gene").reach and not s.phone, s.phone)


def limit_survives_restart(s):
    """16. The daily limit survives a restart every hour"""
    s.c.run(30); s.v("gene").reach = False
    s.g["_set_vent"]("gene", 100)
    for _ in range(23):
        s.c.run(3600)
        s.st.update(rejoin_opened=[], rejoin_until=0, rejoin_known=None, vent_fault={}, vent_busy={}, vent_levels={})
        s.g["_restore_rejoin_times"]()
        s.g["_set_vent"]("gene", 100)
    check("at most 12 windows in 24 h", len(s.permits) == 12, len(s.permits))
    check("saved state fits in a HA state", len(s.published["pyscript.keenect_rejoin_windows"][0]) < 255)
    s.c.run(7200)
    check("opens again once the old ones expire", len(s.permits) > 12, len(s.permits))


def permit_error(s):
    """17. The open call reports an error although joining was opened"""
    s.permit_error = "open"
    s.temps["gene"] = "HEATING"; s.c.run(300)
    s.v("gene").reach = False
    s.temps["gene"] = "IDLE"
    while not s.permits:
        s.c.run(5)
    check("joining closed again at once", s.open_until <= s.c.now, s.open_until - s.c.now)
    s.c.run(86000)
    check("still counted: at most 12 in 24 h", len(s.permits) <= 12, len(s.permits))


def permit_error_open(s):
    """18. The same, and closing fails too: joining stays open, so it must be watched"""
    s.permit_error = "open+close"; s.strangers = ["aa:bb:cc:dd:ee:ff:00:11"]
    s.temps["gene"] = "HEATING"; s.c.run(300)
    s.v("gene").reach = False
    s.temps["gene"] = "IDLE"; s.c.run(900)
    check("phone alert for the unknown device", len(s.phone) == 1, s.phone)


def phone_error(s):
    """19. Two unknown devices join and the first phone alerts fail"""
    s.phone_errors = 3; s.strangers = ["aa:bb:cc:dd:ee:ff:00:11", "aa:bb:cc:dd:ee:ff:00:22"]
    s.temps["gene"] = "HEATING"; s.c.run(300)
    s.v("gene").reach, s.v("gene").pairing = False, True
    s.temps["gene"] = "IDLE"; s.c.run(1800)
    check("each device alerted exactly once", sorted(m[21:23] for m in s.phone) == ["11", "22"], s.phone)


def strain_other(s):
    """20. The guard also acts on duct pressure, and when the furnace sensors are lost"""
    s.c.run(30); s.v("gene").obey = False
    s.temps["gene"] = "HEATING"; s.c.run(300); s.furnace[1] = 1.9; s.c.run(60)
    check("pressure below the limit: stays closed", s.v("ben").level == 0, s.v("ben").level)
    s.furnace[1] = 2.1; s.c.run(60)
    check("high pressure: opened", s.v("ben").level == 30, s.v("ben").level)
    s = Sim(); s.c.run(30); s.v("gene").obey = False
    s.temps["gene"] = "HEATING"; s.c.run(300); s.furnace[0] = None; s.c.run(45); s.furnace[0] = 130; s.c.run(120)
    check("short sensor gap: not opened", s.v("ben").level == 0, s.v("ben").level)
    s.furnace[0] = None; s.c.run(120)
    check("sensors lost for over a minute: opened", s.v("ben").level == 30, s.v("ben").level)


def strain_cooling(s):
    """21. Cooling: the other rooms open at once, as before"""
    s.mode = "COOL"; s.furnace[0] = 55
    s.c.run(30); s.v("gene").obey = False
    s.temps["gene"] = "COOLING"; s.c.run(240)
    check("opened", s.v("ben").level == 30, s.v("ben").level)
    s.c.run(7200)
    check("never put on hold", not s.st["heat_hold"] and not s.phone, s.phone)


def hold_basic(s):
    """22. A stuck room that does not warm up is held for an hour, then tried again"""
    s.c.run(30); s.v("gene").obey = False
    s.temps["gene"] = "HEATING"; s.c.run(1700)
    check("still heating after 28 min", s.st["hvac_on"] and not s.phone)
    s.c.run(300)
    check("furnace off after 30 min, one phone alert", not s.st["hvac_on"] and len(s.phone) == 1,
          (s.st["hvac_on"], s.phone))
    held = s.published["sensor.keenect_status"][1]["heat_hold"] if "sensor.keenect_status" in s.published else None
    check("vent looking fine while closed does not end the hold", "gene" in s.st["heat_hold"] and not s.st["hvac_on"], held)
    s.temps["ben"] = "HEATING"; s.c.run(300)
    check("another room still heats", s.st["hvac_on"] and s.v("ben").level == 100)
    s.temps["ben"] = "IDLE"; s.c.run(2700)
    check("still held at 55 min", not s.st["hvac_on"])
    s.c.run(700)
    check("tried again after the hour", s.st["hvac_on"])


def hold_warming(s):
    """23. Stuck vents, but the rooms warm up: 0.4 in 30 min is enough"""
    s.c.run(30); s.v("gene").reach = False
    s.temps["gene"] = "HEATING"
    for _ in range(12):
        s.c.run(900); s.room["gene"] = round(s.room["gene"] + 0.2, 1)
    check("never held", s.st["hvac_on"] and not s.st["heat_hold"], s.phone)


def hold_open_vent(s):
    """24. A room that does not warm up although its vent is open (very cold day) is never held"""
    s.temps["gene"] = "HEATING"; s.c.run(4 * 3600)
    check("never held", s.st["hvac_on"] and not s.phone and s.v("gene").level == 100, s.phone)


def hold_cold(s):
    """25. Below 55 degrees a room is never held, and a hold ends there"""
    s.room["gene"] = 54.0; s.c.run(30); s.v("gene").reach = False
    s.temps["gene"] = "HEATING"; s.c.run(7200)
    check("never held", s.st["hvac_on"] and not s.phone, s.phone)
    s.room["gene"] = 56.0; s.c.run(2000)
    check("held at 56", not s.st["hvac_on"])
    s.room["gene"] = 54.9; s.c.run(200)
    check("hold ended when it got colder", s.st["hvac_on"])


def hold_power_cycle(s):
    """26. Obstructed vent (255) on hold, power cycled: heat resumes at once"""
    s.c.run(30); s.v("gene").obstructed = True
    s.temps["gene"] = "HEATING"; s.c.run(2100)
    check("held", not s.st["hvac_on"] and len(s.phone) == 1, s.phone)
    s.v("gene").obstructed = False; s.c.run(400)
    check("heating again within 7 min, vent open", s.st["hvac_on"] and s.v("gene").level == 100,
          (s.st["hvac_on"], s.v("gene").level))
    s.v("gene").obstructed = True; s.st["vent_levels"].clear(); s.c.run(300)
    check("failed again: held again", not s.st["hvac_on"], s.st["heat_hold"])
    s.v("gene").obstructed = False; s.c.run(600)
    check("no second early release", not s.st["hvac_on"], s.st["heat_hold"])


def hold_not_burning(s):
    """27. keenect off for an hour in between: that time does not count against the room"""
    s.c.run(30); s.v("gene").reach = False
    s.temps["gene"] = "HEATING"; s.c.run(900)
    s.enabled = False; s.c.run(3600); s.enabled = True; s.c.run(900)
    check("not held", not s.phone, s.phone)
    s.c.run(1200)
    check("held after 30 min of its own", len(s.phone) == 1, s.phone)


def warmup_optional(s):
    """28. Heat start: vents go straight to 100%; the 2 min hold at minimum only if switched on"""
    helper = "input_boolean.keenect_vent_warmup"

    def start(switch, wait=0, op="HEATING"):
        s.states.pop(helper, None)
        if switch:
            s.states[helper] = switch
        s.states["sensor.hvac_controller_supply_temperature"] = "80"
        s.states["sensor.hvac_controller_return_temperature"] = "75"
        sent = []
        s.g["_set_vent"] = lambda zn, pos: sent.append((zn, pos))
        s.st.update(hvac_on=True, warmup_start=s.c.now - wait)
        s.real_apply({"ben": {"op": op, "old": "IDLE", "temp": 63.9, "heat_sp": 64.0, "cool_sp": 60.0, "hyst": 1.0}})
        return sent
    for name, args, want in (("switch off", ("off",), 100), ("switch missing", (None,), 100),
                             ("switch on", ("on",), 15), ("switch on, after 2 min", ("on", 121), 100),
                             ("switch on, cooling", ("on", 0, "COOLING"), 100)):
        got = start(*args)
        check(f"{name}: {want}%", got == [("ben", want)], got)
    s.st["hvac_on"] = False


def eta_to_start(s):
    """29. ETA to Start: a time only while the room heads for a cycle, else stable"""
    s.g["_hysteresis"] = lambda: 1.0

    def shown(temp_at, minutes=90, rates=(), mode="HEAT", op="IDLE", keep=False):
        """temp_at(minute) -> room temperature; returns what the page says at the end"""
        s.mode = mode
        if not keep:
            s.st.update(eta_mode=mode, eta_track={}, idle_temps={}, zone_temp_history={},
                        eta_learned={"ben": {"runs": [], "rates": list(rates)}})
        for i in range(minutes * 2 + 1):
            s.real_eta({"ben": {"op": op, "temp": round(temp_at(i / 2) * 5) / 5, "heat_sp": 64.0, "cool_sp": 76.0}})
            s.c.now += 30
        return s.published["sensor.keenect_eta_start_ben"][0]
    fast = (1.3, 1.4, 1.5)
    for name, want, args in (
            ("flat", "stable", dict(temp_at=lambda m: 65.6)),
            ("warming", "stable", dict(temp_at=lambda m: 65 + m / 100)),
            ("flat, cooling speed known", "stable", dict(temp_at=lambda m: 65.6, rates=fast)),
            ("warming, cooling speed known", "stable", dict(temp_at=lambda m: 65 + m / 100, rates=fast)),
            ("just restarted", "calculating…", dict(temp_at=lambda m: 65.6, minutes=5)),
            ("cooling 1 F/h, 1 F to go", "~1 h", dict(temp_at=lambda m: 66.5 - m / 60)),
            ("cooling, speed known", "~30 min", dict(temp_at=lambda m: 66.5 - m / 60, rates=(2.0, 2.0, 2.0))),
            ("slow cooling between 0.2 F steps", "over 3 h", dict(temp_at=lambda m: 66 - m / 60 * 0.3)),
            ("steady, one step up for 2 min", "stable", dict(temp_at=lambda m: 65.4 if 85 <= m < 87 else 65.2)),
            ("below the setpoint", "—", dict(temp_at=lambda m: 63.8)),
            ("AC season, room cooling", "stable", dict(temp_at=lambda m: 75 - m / 100, mode="COOL")),
            ("AC season, 1 F/h up, 1 F to go", "~1 h", dict(temp_at=lambda m: 73.5 + m / 60, mode="COOL"))):
        got = shown(**args)
        check(f"{name}: {want}", got == want, got)
    shown(lambda m: 66, rates=fast)
    shown(lambda m: 64 + m / 20, minutes=20, op="HEATING", keep=True)
    got = shown(lambda m: 65 + m / 50, minutes=5, keep=True)
    check("right after a run, speed known: a time", got == "~1 h", got)


def real(s, *names):
    """Put back functions of keenect that Sim replaces."""
    for n in ast.parse(SRC.read_text().replace("await ", "")).body:
        if isinstance(n, ast.FunctionDef) and n.name in names:
            n.decorator_list = []
            exec(compile(ast.Module([n], []), str(SRC), "exec"), s.g)


def heartbeats(s, every=60):
    """Record (time, payload) of every heartbeat sent."""
    out = []
    s.g["_zone_temp"] = lambda z: 64.0
    s.g["mqtt"] = types.SimpleNamespace(
        publish=lambda topic, payload, **k: payload and out.append((s.c.now, json.loads(payload))))
    s.every(every, "keenect_heartbeat", 5)
    return out


def mode_off(s):
    """30. OFF chosen while heating, ESP32 reachable, then not reachable by HA"""
    for api in (True, False):
        s = Sim(); real(s, "_hvac_turn_off", "_hvac_push"); out = heartbeats(s)
        get, up = s.g["state"].get, [True]
        s.g["state"].get = lambda e: (get(e) if not str(e).startswith("switch.hvac_controller")
                                      else "unavailable" if not up[0] else "on" if s.st["hvac_on"] and "bypass" not in e else "off")
        s.temps["gene"] = "HEATING"; s.c.run(600)
        check("heat asked for while heating", out[-1][1]["heat"])
        up[0] = api; s.mode = s.states["input_select.hvac_mode"] = "OFF"; s.temps["gene"] = "IDLE"; t = s.c.now
        s.c.spawn(s.g["on_mode_change"]); s.c.run(170)
        after = [p for x, p in out if x > t]
        check("no heat asked for after OFF", after and not any(p["heat"] or p["cool"] for p in after), after)
        check("vent still open during blower spin-down", s.v("gene").level == 100, s.v("gene").level)
        if not api:
            s.c.run(600)
            check("vent stays open until the shutoff works", s.v("gene").level == 100, s.v("gene").level)
            up[0] = True; s.c.run(180)
            check("still open in the delay after that", s.v("gene").level == 100, s.v("gene").level)
        s.c.run(60)
        check("closed after the delay", s.v("gene").level == 0, s.v("gene").level)
        check("no crashes", not s.crashes, s.crashes[:2])


def crash_recovery(s):
    """31. Crashing evaluations lead to bypass; control comes back once they work"""
    def run(bad_for, total):
        s = Sim(); out = heartbeats(s); start, ev = s.c.now, []

        def track():
            if 300 <= s.c.now - start < 300 + bad_for:
                raise RuntimeError("test")
        s.g["_track_cost"] = track

        def esp():
            s.c.at(s.c.now + 30, esp)
            age = s.c.now - (out[-1][0] if out else start)
            if s.bypass != (age > 300 if not s.bypass else age > 35):
                s.bypass = not s.bypass
                ev.append((round(s.c.now - start), s.bypass))
        s.c.at(s.c.now + 20, esp)
        s.c.run(total)
        return s, ev
    s, ev = run(540, 7200)
    check("bypass, then back in control within 20 min", len(ev) == 2 and ev[1][0] - ev[0][0] < 1200 and not s.bypass, ev)
    check("wait back to normal", s.st["crash_retry_wait"] == s.g["CRASH_RETRY_SECONDS"], s.st["crash_retry_wait"])
    s, ev = run(1e9, 86400)
    on = sum(b - a for (a, x), (b, _) in zip(ev, ev[1:] + [(86400, None)]) if x)
    check("still broken after a day: few retries, backup thermostat in charge > 90%",
          3 <= len([1 for e in ev if not e[1]]) <= 10 and on > 0.9 * 86400, (ev, on))


def bare_startup(s):
    """Leave only the furnace and vent parts of on_startup."""
    for f in ("_build_user_cache _populate_dropdowns _restore_zone_selects _load_zone_config _build_derived_maps "
              "_restore_setpoint_log _restore_vent_health_state _restore_saved_setpoints_state _restore_cost_state "
              "_restore_rejoin_times _restore_eta_learned _update_setpoint_log_sensor _update_cost_sensors "
              "_check_consistency _learn_drift_rates").split():
        s.g[f] = lambda *a, **k: None
    s.g["_float"] = lambda e, d=None: d
    for z in s.g["ZONES"]:
        s.states[f"input_boolean.away_{z}"] = "off"


def reload_after_heat(s):
    """32. Script reload 20 s after heat off, and one while idle with a vent left open"""
    for pending in (True, False):
        s = Sim(); s.c.run(30); s.temps["gene"] = "HEATING"; s.c.run(600); s.temps["gene"] = "IDLE"
        while s.st["hvac_on"]:
            s.c.run(1)
        off = s.c.now; s.c.run(20)
        ot = s.st["hvac_off_time"] if pending else None
        bare_startup(s)
        s.g["_load_state"] = lambda: s.st.update(main_state="IDLE", hvac_on=False, hvac_off_time=ot,
                                                 vents_closed_after_off=not pending)
        s.states["switch.hvac_controller_cool"] = "off"
        s.c.spawn(s.g["on_startup"]); s.c.run(off + 170 - s.c.now)
        want = 100 if pending else 0
        check(f"{'delay pending: open until it ends' if pending else 'no delay pending: closed at once'}",
              s.v("gene").level == want, s.v("gene").level)
        s.c.run(60)
        check("closed in the end", s.v("gene").level == 0, s.v("gene").level)
        check("no crashes", not s.crashes, s.crashes[:2])


def disabled_mid_retry(s):
    """33. Disabled while a failed vent command waits for its retry"""
    s.c.run(60); v = s.v("gene"); v.reach = False
    s.g["_set_vent"]("gene", 100); s.c.run(2); n = len(v.sends)
    check("first try was sent", n >= 1, v.sends)
    s.enabled = False; v.reach = True; s.c.run(700)
    check("no command after disabling", len(v.sends) == n and v.level == 0, v.sends)
    check("fault cleared by asking", not s.st["vent_fault"], s.st["vent_fault"])


def relay_name(entity_id):
    return str(entity_id).split("hvac_controller_")[-1]


def esp32(s, out):
    """The ESP32's side: bypass after 5 min without a heartbeat, else it obeys.
    s.relay = [heat, cool]; HA sees it only while s.api is True."""
    s.relay, s.api, s.esp_bypass, seen, start = [False, False], True, False, [0], s.c.now
    s.mqtt, last = True, [start]
    get = s.g["state"].get

    def see(e):
        if str(e).startswith("switch.hvac_controller"):
            on = {"heat": s.relay[0], "cool": s.relay[1], "bypass": s.esp_bypass}.get(relay_name(e), False)
            return "unavailable" if not s.api else "on" if on else "off"
        return get(e)
    s.g["state"].get = see

    s.cooldown_until = 0

    def relay(i, on):
        if on == s.relay[i] or on and s.c.now < s.cooldown_until:
            return
        s.relay[i] = on
        if s.api and "on_relay_change" in s.g:
            new, old = ("on", "off") if on else ("off", "on")
            s.c.spawn(lambda: s.g["on_relay_change"](
                var_name="switch.hvac_controller_" + ("cool" if i else "heat"), value=new, old_value=old))
    s.set_relay = relay

    def push(entity_id, on):
        if relay_name(entity_id) in ("heat", "cool"):
            relay(entity_id.endswith("cool"), on)
    s.g["switch"] = types.SimpleNamespace(turn_on=lambda entity_id: push(entity_id, True),
                                          turn_off=lambda entity_id: push(entity_id, False))

    def tick():
        s.c.at(s.c.now + 5, tick)
        new = len(out) > seen[0]
        seen[0] = len(out)
        if new and s.mqtt:
            last[0] = out[-1][0]
            if s.esp_bypass:
                s.esp_bypass = False
            else:
                relay(0, out[-1][1]["heat"]); relay(1, out[-1][1]["cool"])
        if not s.esp_bypass and s.c.now - last[0] > 300:
            s.esp_bypass = True; relay(0, False); relay(1, False)
    s.c.at(s.c.now + 1, tick)


def link_lost(s):
    """34. HA loses the ESP32 but MQTT works: while heating, and while idle; short and long"""
    def start():
        s = Sim(); real(s, "_hvac_turn_off", "_hvac_turn_on", "_hvac_push", "_bypass_active"); s.states["input_select.hvac_mode"] = "HEAT"
        esp32(s, heartbeats(s)); s.c.run(200)
        return s
    s = start(); s.temps["gene"] = "HEATING"; s.c.run(600)
    check("heating", s.relay[0] and s.st["main_state"] == "HEATING")
    s.api = False; s.temps["gene"] = "IDLE"; s.c.run(600)
    check("heat off and backup thermostat connected within 10 min", s.esp_bypass and not s.relay[0])
    s.c.run(60)
    check("all vents open for it", all(v.level == 100 for v in s.vents.values()), [v.level for v in s.vents.values()])
    s.c.run(36000); check("still so after 10 h", s.esp_bypass and not s.relay[0])
    s.api = True; s.c.run(400)
    check("link back: keenect in control, vents closed", not s.esp_bypass and all(v.level == 0 for v in s.vents.values()))
    s.temps["gene"] = "HEATING"; s.c.run(60); check("and heats again", s.relay[0])
    check("no crashes", not s.crashes, s.crashes[:2])
    s = start(); s.api = False; s.temps["gene"] = "HEATING"; s.c.run(600)
    check("lost while idle: backup thermostat connected within 10 min", s.esp_bypass)
    s = start(); s.temps["gene"] = "HEATING"; s.c.run(600); s.api = False; s.c.run(180); s.api = True; s.c.run(120)
    check("3 min outage: heat goes on, other vents stay closed", s.relay[0] and not s.esp_bypass
          and [p for _, p in s.v("ben").sends] in ([], [0]), (s.relay, s.v("ben").sends))
    check("no crashes", not s.crashes, s.crashes[:2])


def mode_flip(s):
    """35. HEAT to COOL and back 90 s after a start, with a room calling in the new mode"""
    for a, b, i in (("HEAT", "COOL", 0), ("COOL", "HEAT", 1)):
        s = Sim(); real(s, "_hvac_turn_off", "_hvac_turn_on", "_hvac_push")
        s.g["_outdoor_temp"], s.g["_cool_lockout_temp"] = lambda: None, lambda: 50
        esp32(s, heartbeats(s)); s.mode = s.states["input_select.hvac_mode"] = a; s.c.run(30)
        s.temps["gene"] = a + "ING"; s.c.run(90)
        check(f"{a} running", s.relay[i])
        s.mode = s.states["input_select.hvac_mode"] = b; s.temps["gene"], s.temps["ben"] = "IDLE", b + "ING"
        s.c.spawn(s.g["on_mode_change"]); s.c.run(120)
        check(f"{a} off within 210 s of its start", not s.relay[i])
        s.c.run(330)
        check(f"then {b} runs", s.relay[1 - i] and not s.relay[i], s.relay)
        check("no crashes", not s.crashes, s.crashes[:2])


def entity_missing(s):
    """36. A relay entity does not exist for a moment when a room starts calling"""
    def start(mode):
        s = Sim(); real(s, "_hvac_turn_off", "_hvac_turn_on", "_hvac_push"); esp32(s, heartbeats(s))
        s.g["_outdoor_temp"], s.g["_cool_lockout_temp"] = lambda: None, lambda: 50
        s.mode = s.states["input_select.hvac_mode"] = mode; s.c.run(30)
        see, s.missing = s.g["state"].get, ""

        def get(e):
            if s.missing and str(e).endswith("controller_" + s.missing):
                raise NameError(e)
            return see(e)
        s.g["state"].get = get
        return s
    for mode, i, name in (("HEAT", 0, "heat"), ("COOL", 1, "cool"), ("HEAT", 0, "fan"), ("COOL", 1, "fan")):
        s = start(mode); s.missing = name; s.temps["gene"] = mode + "ING"; s.c.run(20)
        s.missing = ""; s.c.run(60)
        check(f"{mode}, {name} entity missing for 20 s: runs within a minute after", s.relay[i], s.st["main_state"])
        s.c.run(600); check("and still 10 min later", s.relay[i] and s.st["main_state"] == mode + "ING", s.relay)
    s = start("HEAT"); s.missing = "fan"; s.temps["gene"] = "HEATING"; s.c.run(60); seen = []
    for _ in range(60):
        s.c.run(10); seen.append(s.relay[0])
    check("fan entity missing for good: heat runs without a break", all(seen), seen.count(False))
    s = start("HEAT"); s.st["hvac_on"] = True; s.temps["gene"] = "HEATING"; s.c.run(60)
    check("start cut off halfway: done again", s.relay[0] and s.st["main_state"] == "HEATING", s.st["main_state"])


def cool_lockout(s):
    """37. Too cold for the AC, outdoor reading unchanged for hours: real, or a dead station"""
    for what, station, forecast, want in (
            ("cold, forecast agrees", "40.0", 41, False), ("station stuck at 38.5, forecast 76", "38.5", 76, True),
            ("stuck, no forecast", "38.5", None, True), ("station gone, forecast cold", "unavailable", 41, False),
            ("station gone, no forecast", "unavailable", None, True), ("warm", "80.0", 78, True)):
        s = Sim(); real(s, "_hvac_turn_off", "_hvac_turn_on", "_hvac_push", "_update_status"); esp32(s, heartbeats(s))
        s.mode = s.states["input_select.hvac_mode"] = "COOL"
        s.states["sensor.weewx_outdoor_temperature"], s.states["input_number.cool_lockout_temp"] = station, "50"
        old = s.g["state"].getattr
        s.g["state"].getattr = lambda e: (old(e) if e != "weather.forecast_home"
                                          else {} if forecast is None else {"temperature": forecast})
        s.temps["gene"] = "COOLING"; s.c.run(600)
        first = s.relay[1]; s.c.run(3 * 3600)
        check(f"{what}: AC {'runs' if want else 'stays off'}", s.relay[1] == want, s.relay)
        if station not in ("80.0", "unavailable"):
            check("a fresh cold reading blocks it at first", not first)
        shown = [a["cool_lockout"] for _, a in s.published.values() if "cool_lockout" in a]
        check("status shows the same", shown == [not want], shown)
        check("no crashes", not s.crashes, s.crashes[:2])


def reload_fan(s):
    """38. Reload: the fan is switched off only when nothing runs"""
    for saved, heat, cool, want in (("COOLING", "off", "on", False), ("HEATING", "on", "off", False),
                                    ("IDLE", "off", "on", False), ("IDLE", "off", "off", True),
                                    ("COOLING", "off", "off", False), ("IDLE", "off", "unavailable", False)):
        s = Sim(); real(s, "_hvac_push"); bare_startup(s); sent = []
        s.g["_load_state"] = lambda: s.st.update(main_state=saved, hvac_on=saved != "IDLE")
        states = {"heat": heat, "cool": cool, "fan": "on"}; get = s.g["state"].get
        s.g["state"].get = lambda e: states.get(relay_name(e)) if str(e).startswith("switch.hvac_controller_") else get(e)
        s.g["switch"] = types.SimpleNamespace(turn_on=lambda entity_id: None,
                                              turn_off=lambda entity_id: sent.append(relay_name(entity_id)))
        s.c.spawn(s.g["on_startup"]); s.c.run(10)
        check(f"saved {saved}, heat {heat}, cool {cool}: fan off {'sent' if want else 'not sent'}",
              ("fan" in sent) == want, sent)
        check("no crashes", not s.crashes, s.crashes[:2])


def min_run_restart(s):
    """39. The ESP32 ends a 4 h run by itself and starts again 10 min later"""
    for mode, i in (("COOL", 1), ("HEAT", 0)):
        for ends in ("after the restart", "during the pause"):
            s = Sim(); real(s, "_hvac_turn_off", "_hvac_turn_on", "_hvac_push"); esp32(s, heartbeats(s))
            s.g["_outdoor_temp"], s.g["_cool_lockout_temp"] = lambda: None, lambda: 50
            s.mode = s.states["input_select.hvac_mode"] = mode; s.c.run(30)
            s.temps["gene"] = mode + "ING"; s.c.run(4 * 3600)
            s.cooldown_until = s.c.now + 600; s.set_relay(i, False); s.c.run(300)
            check(f"{mode}: off during the pause", not s.relay[i])
            if ends == "during the pause":
                s.temps["gene"] = "IDLE"; s.c.run(20)
                check("room satisfied then: keenect lets go at once", not s.st["hvac_on"])
                s.c.run(900); check("and it does not start again", not s.relay[i])
                continue
            while not s.relay[i]:
                s.c.run(1)
            on = s.c.now; s.c.run(15); s.temps["gene"] = "IDLE"
            while s.relay[i] and s.c.now < on + 900:
                s.c.run(1)
            check("room satisfied 15 s after the restart: runs 180-200 s", 180 <= s.c.now - on <= 200, s.c.now - on)
            check("no crashes", not s.crashes, s.crashes[:2])


def silent_sensor(s):
    """40. The GW1000 stops hearing Ben's sensor; HA keeps showing its last temperature"""
    class Value(str):
        last_changed = None

    def start(temp):
        s = Sim(); real(s, "_eval_zone", "_hvac_turn_off", "_hvac_turn_on", "_hvac_push"); esp32(s, heartbeats(s))
        real(s, "_zone_temp"); s.states["input_select.hvac_mode"] = "HEAT"
        s.g["_get_climate_attr"] = lambda e, a: 64.0 if a == "temperature" else None
        s.g["_hysteresis"] = lambda: 1.0
        s.states["sensor.gw1000_barometric_pressure"] = "29.4"
        for zn, ch, t in (("ben", 7, temp), ("gene", 6, "65"), ("mbr", 4, "65")):
            s.g["ZONES"][zn].update(temp_sensor=f"sensor.gw1000_temp_ch{ch}", thermostat=zn)
            s.states[f"sensor.gw1000_temp_ch{ch}"] = t
            signal(s, ch, "4")
        apply = s.g["_apply_zone_vents"]

        def vents(results):
            apply(results)
            for zn, r in results.items():
                if r["op"] == "IDLE" and r["old"] != "IDLE":
                    s.g["_set_vent"](zn, 0)
        s.g["_apply_zone_vents"] = vents
        s.c.run(120)
        return s

    def signal(s, ch, v):
        v = Value(v); t = s.c.now; v.last_changed = types.SimpleNamespace(timestamp=lambda: t)
        s.states[f"sensor.gw1000_signal_ch{ch}"] = v
    s = start("63.0"); check("Ben heats", s.relay[0])
    signal(s, 7, "0"); s.c.run(600); signal(s, 7, "4"); s.c.run(1800)
    check("one missed check: heat goes on", s.relay[0])
    signal(s, 7, "0"); s.c.run(1190); check("still on after 19 min of silence", s.relay[0])
    s.c.run(40); check("off after 20 min", not s.relay[0])
    n = len(s.v("ben").sends); t = s.c.now; s.c.run(400); moves = [(x - t, p) for x, p in s.v("ben").sends[n:]]
    check("its vent goes once, straight to fan position, after the blower delay",
          [p for _, p in moves] == [30] and moves[0][0] >= 140, moves)
    s.c.run(600); check("vent at fan position, room not shown as heating",
                        (s.v("ben").level, s.st["zone_states"]["ben"]) == (30, "IDLE"), (s.v("ben").level, s.st["zone_states"]))
    s.states["sensor.gw1000_temp_ch6"] = "63"; s.c.run(300)
    check("Gene heats as usual", s.relay[0] and s.v("gene").level == 100 and s.v("ben").level == 30)
    s.states["sensor.gw1000_temp_ch6"] = "65.2"; s.c.run(300); check("and stops", not s.relay[0])
    check("backup thermostat not called in", not s.esp_bypass)
    signal(s, 7, "4"); s.c.run(200); check("sensor heard again: Ben heats", s.relay[0] and s.v("ben").level == 100)
    check("no crashes", not s.crashes, s.crashes[:2])


def linked(mode="HEAT"):
    """keenect's own relay, bypass and heartbeat code against a simulated ESP32.
    s.missing: names of relay entities that HA does not have."""
    s = Sim(); real(s, "_hvac_turn_off", "_hvac_turn_on", "_hvac_push", "_bypass_active"); esp32(s, heartbeats(s))
    s.g["_outdoor_temp"], s.g["_lockout_temp"], s.g["_cool_lockout_temp"] = lambda: None, lambda: None, lambda: 50
    s.mode = s.states["input_select.hvac_mode"] = mode
    see, s.missing = s.g["state"].get, ()

    def get(e):
        if str(e).startswith("switch.hvac_controller") and relay_name(e) in s.missing:
            raise NameError(e)
        return see(e)
    s.g["state"].get = get
    s.c.run(200)
    return s


def set_mode(s, mode):
    s.mode = s.states["input_select.hvac_mode"] = mode
    if mode in ("HEAT", "COOL", "OFF"):
        s.c.spawn(s.g["on_mode_change"])


def control_lost(s):
    """41. One relay entity or the mode stays unknown: backup thermostat, or heat goes on"""
    s = linked(); s.api = False; s.c.run(900); check("link lost: backup thermostat", s.esp_bypass)
    s.missing = ("bypass",); s.api = True; s.temps["gene"] = "HEATING"; seen = []
    for _ in range(360):
        s.c.run(10); seen.append(s.esp_bypass or s.relay[0])
    check("link back without the bypass entity: somebody can heat all the time", all(seen), seen.count(False))
    s.missing = (); s.c.run(900); check("entity back: keenect heats", s.relay[0] and not s.esp_bypass)
    s = linked("COOL"); s.temps["gene"] = "COOLING"; s.c.run(600); check("cooling", s.relay[1])
    s.missing = ("cool",); s.temps["gene"] = "IDLE"; s.c.run(660)
    check("cool entity gone, room satisfied: AC off within 11 min", not s.relay[1])
    s.temps["gene"] = "HEATING"; set_mode(s, "HEAT"); s.c.run(1200)
    check("then HEAT: heats, still without the cool entity", s.relay[0] and not s.esp_bypass, (s.relay, s.esp_bypass))
    s = linked(); s.missing = ("cool",); s.temps["gene"] = "HEATING"; s.c.run(3600)
    check("cool entity gone in winter: heat is not disturbed", s.relay[0] and not s.esp_bypass)
    for api in (False, True):
        s = linked(); s.temps["gene"] = "HEATING"; s.c.run(600); check("heating", s.relay[0])
        s.api = api; set_mode(s, "unavailable"); s.temps["gene"] = "IDLE"; s.c.run(660)
        check(f"mode unavailable, link {'fine' if api else 'lost'}: backup thermostat within 11 min",
              s.esp_bypass and not s.relay[0], (s.esp_bypass, s.relay))
        s.api = True; set_mode(s, "HEAT"); s.temps["gene"] = "HEATING"; s.c.run(600)
        check("mode back: keenect heats", s.relay[0] and not s.esp_bypass)
    s = linked(); s.c.run(600); set_mode(s, "unknown"); s.c.run(60); set_mode(s, "HEAT"); s.c.run(600)
    check("mode unknown for a minute: no handover", not s.esp_bypass)
    check("no crashes", not s.crashes, s.crashes[:2])


def handover_vents(s):
    """42. Link lost while idle: vents are open before the backup thermostat gets the furnace"""
    for mqtt in (True, False):
        for phase in range(0, 60, 4):
            s = linked(); s.c.run(phase); s.api, s.mqtt = False, mqtt
            while not s.esp_bypass and s.c.now < 1e12:
                s.c.run(1)
            check(f"MQTT {'works' if mqtt else 'lost too'}, phase {phase}: all open at the handover",
                  all(v.level == 100 for v in s.vents.values()), [v.level for v in s.vents.values()])
    s = linked(); real(s, "_hvac_mode"); del s.states["input_select.hvac_mode"]
    while not s.esp_bypass and s.c.now < 1e12:
        s.c.run(1)
    s.c.run(30); check("no mode entity at all: open too", all(v.level == 100 for v in s.vents.values()), [v.level for v in s.vents.values()])


def after_bypass(s):
    """43. Control comes back while a room calls: the backup thermostat may have run until then"""
    for mode, i, least in (("COOL", 1, 300), ("HEAT", 0, 120)):
        s = linked(mode); s.api = False; s.c.run(900); check("bypass", s.esp_bypass)
        s.temps["gene"] = mode + "ING"; s.api = True
        while s.esp_bypass:
            s.c.run(1)
        t = s.c.now
        while not s.relay[i] and s.c.now < t + 1200:
            s.c.run(1)
        check(f"{mode} starts {least}-{least + 60} s after bypass", least - 5 <= s.c.now - t <= least + 60, s.c.now - t)


def reload_link_down(s):
    """44. Reload during a heat run while HA cannot see the relays; the room is warm by now"""
    s = Sim(); real(s, "_hvac_push"); s.temps["gene"] = "HEATING"; s.c.run(300); s.temps["gene"] = "IDLE"
    bare_startup(s); get = s.g["state"].get
    s.g["_load_state"] = lambda: s.st.update(main_state="HEATING", hvac_on=True, hvac_off_time=None, vents_closed_after_off=True)
    s.g["state"].get = lambda e: "unavailable" if str(e).startswith("switch.hvac_controller_") and "bypass" not in e else get(e)
    s.c.spawn(s.g["on_startup"]); s.c.run(230)
    check("vent open until the next heartbeat plus the blower delay", s.v("gene").level == 100, s.v("gene").level)
    s.g["state"].get = get; s.c.run(60); check("then closed", s.v("gene").level == 0, s.v("gene").level)
    check("no crashes", not s.crashes, s.crashes[:2])
    s = linked(); s.temps["gene"] = "HEATING"; s.c.run(600); s.temps["gene"] = "IDLE"; s.api = s.mqtt = False
    bare_startup(s)
    s.g["_load_state"] = lambda: s.st.update(main_state="HEATING", hvac_on=True, hvac_off_time=None, vents_closed_after_off=True)
    s.c.spawn(s.g["on_startup"]); shut = []
    for _ in range(900):
        s.c.run(1); shut.append(s.relay[0] and not any(v.level for v in s.vents.values()))
    check("ESP32 off the network: never heat with all vents closed", not any(shut), sum(shut))


def lost_off_command(s):
    """45. The direct "heat off" gets lost, the next heartbeat stops the furnace"""
    for off in ("OFF", "satisfied"):
        for phase in (0, 20, 40):
            s = linked(); s.temps["gene"] = "HEATING"; s.c.run(600 + phase); check("heating", s.relay[0])
            s.g["switch"].turn_off = lambda entity_id: None
            s.temps["gene"] = "IDLE"
            if off == "OFF":
                set_mode(s, "OFF")
            while s.relay[0]:
                s.c.run(1)
            t = s.c.now
            while s.v("gene").level and s.c.now < t + 900:
                s.c.run(1)
            check(f"{off}, phase {phase}: vents close 175-200 s after the real stop", 175 <= s.c.now - t <= 200, s.c.now - t)
    s = linked(); s.temps["gene"] = "HEATING"; s.c.run(600); s.g["switch"].turn_off = lambda entity_id: None
    set_mode(s, "OFF"); s.temps["gene"] = "IDLE"; s.c.run(3); s.api = False
    while s.relay[0]:
        s.c.run(1)
    t = s.c.now; s.c.run(20); s.api = True
    s.c.spawn(lambda: s.g["on_relay_change"](var_name="switch.hvac_controller_heat", value="off", old_value="unavailable"))
    while s.v("gene").level and s.c.now < t + 900:
        s.c.run(1)
    check("link gone meanwhile: vents close 175-220 s after the real stop", 175 <= s.c.now - t <= 220, s.c.now - t)


def failed_start_delay(s):
    """46. A start that fails does not cancel the blower delay of the run before"""
    s = linked(); s.temps["gene"] = "HEATING"; s.c.run(600); s.temps["gene"] = "IDLE"
    while s.relay[0]:
        s.c.run(1)
    on = s.g["switch"].turn_on; s.sent = []
    s.g["switch"].turn_on = lambda entity_id: (s.sent.append(relay_name(entity_id)), on(entity_id))
    t = s.c.now; s.c.run(121); s.missing = ("heat",); s.temps["gene"] = "HEATING"; s.c.run(20)
    check("no fan either", "fan" not in s.sent, s.sent)
    s.temps["gene"] = "IDLE"; set_mode(s, "OFF"); s.c.run(t + 170 - s.c.now)
    check("vent open at 170 s", s.v("gene").level == 100, s.v("gene").level)
    s.missing = (); s.c.run(60); check("closed after the delay", s.v("gene").level == 0, s.v("gene").level)


def mode_change_now(s):
    """47. HEAT<->COOL 90 s after a start stops the old mode at once, like OFF does"""
    for a, b, i in (("HEAT", "COOL", 0), ("COOL", "HEAT", 1)):
        s = linked(a); s.temps["gene"] = a + "ING"; s.c.run(90); check(f"{a} running", s.relay[i])
        s.temps["gene"], s.temps["ben"] = "IDLE", b + "ING"; set_mode(s, b); s.c.run(3)
        check(f"{a} off", not s.relay[i])
        s.c.run(420); check(f"then {b} runs", s.relay[1 - i] and not s.relay[i], s.relay)


def stuck_station_reload(s):
    """48. Reload with a weather station stuck at 70°F for hours, forecast 39°F: AC stays off"""
    class Value(str):
        last_changed = types.SimpleNamespace(timestamp=lambda: 0)
    s = Sim(); real(s, "_hvac_turn_off", "_hvac_turn_on", "_hvac_push"); esp32(s, heartbeats(s))
    s.mode = s.states["input_select.hvac_mode"] = "COOL"
    s.states["sensor.weewx_outdoor_temperature"], s.states["input_number.cool_lockout_temp"] = Value("70.0"), "50"
    old = s.g["state"].getattr
    s.g["state"].getattr = lambda e: {"temperature": 39} if e == "weather.forecast_home" else old(e)
    s.temps["gene"] = "COOLING"; s.c.run(600); check("AC stays off", not s.relay[1])
    s.states["sensor.weewx_outdoor_temperature"] = "71.0"; s.c.run(600); check("station moves again: AC runs", s.relay[1])


def failed_stop(s):
    """49. A shutoff HA cannot send: the next heartbeat stops the furnace"""
    s = linked(); s.temps["gene"] = "HEATING"; s.c.run(600); s.api = False; s.temps["gene"] = "IDLE"; t = s.c.now
    while s.relay[0]:
        s.c.run(1)
    check("room satisfied, link just lost: off within 80 s", s.c.now - t <= 80, s.c.now - t)
    s.api = True; s.c.run(30); s.temps["gene"] = "HEATING"; s.c.run(300); check("link back: heats again", s.relay[0])
    s = linked("COOL"); s.temps["gene"] = "COOLING"; s.c.run(700); s.cooldown_until = s.c.now + 300; s.set_relay(1, False)
    s.c.run(280); s.missing = ("cool",); s.temps["gene"] = "IDLE"; ran = []
    for _ in range(900):
        s.c.run(1); ran.append(s.relay[1])
    check("cool entity lost and room satisfied during the ESP32's pause: AC does not start", not any(ran), sum(ran))


def lockout_in_pause(s):
    """50. It gets too cold while the ESP32 pauses the AC (coil freeze, 4 h limit)"""
    s = linked("COOL"); cold = [55.0]; s.g["_lockout_temp"] = lambda: cold[0]
    s.temps["gene"] = "COOLING"; s.c.run(700); check("AC runs at 55°F", s.relay[1])
    cold[0] = 49.0; s.c.run(300); check("a run in progress goes on at 49°F", s.relay[1])
    s.cooldown_until = s.c.now + 600; s.set_relay(1, False); s.c.run(1800)
    check("after the pause it stays off", not s.relay[1] and s.st["main_state"] == "IDLE", (s.relay, s.st["main_state"]))
    cold[0] = 55.0; s.c.run(60); check("55°F again: runs", s.relay[1])


def refused_start(s):
    """52. The ESP32 refuses a start (off time after a boot HA did not see); the room stops calling"""
    s = linked(); s.cooldown_until = s.c.now + 120; s.temps["gene"] = "HEATING"; s.c.run(60)
    check("refused", not s.relay[0]); s.temps["gene"] = "IDLE"; ran = []
    for _ in range(600):
        s.c.run(1); ran.append(s.relay[0])
    check("no heat for nobody afterwards", not any(ran), sum(ran))
    s = linked(); s.cooldown_until = s.c.now + 120; s.temps["gene"] = "HEATING"; s.c.run(200)
    check("still calling: heats once the off time is over", s.relay[0])


def safety_pause(s):
    """53. Overheat: 15 min pause, then bypass; the room is satisfied meanwhile"""
    for api_lost in (False, True):
        s = linked(); s.temps["gene"] = "HEATING"; s.c.run(600)
        s.states["binary_sensor.hvac_controller_safety_fault"] = "on"; s.cooldown_until = s.c.now + 1e6; s.set_relay(0, False)
        s.c.run(40); s.temps["gene"] = "IDLE"; low = []
        for k in range(1500):
            s.c.run(1); low.append(min(v.level for v in s.vents.values()))
            if k == 750 and api_lost:
                s.api = False
            if k == 860:
                s.esp_bypass = True
        check(f"all vents open through pause and handover{', link lost before it' if api_lost else ''}", min(low) == 100, min(low))
    s.states["binary_sensor.hvac_controller_safety_fault"] = "off"; s.cooldown_until = 0; s.api, s.esp_bypass = True, False
    s.temps["gene"] = "HEATING"; s.c.run(300); check("fault cleared: keenect heats", s.relay[0])


def blind(s):
    """55. The link drops at a bad moment (MQTT still works)"""
    s = linked(); s.cooldown_until = s.c.now + 120; s.temps["gene"] = "HEATING"; s.c.run(60); s.api = False
    s.c.run(5); s.temps["gene"] = "IDLE"; ran = []
    for _ in range(600):
        s.c.run(1); ran.append(s.relay[0])
    check("refused start, link lost, room satisfied: no heat afterwards", not any(ran), sum(ran))
    s = linked(); s.temps["gene"] = "HEATING"; s.c.run(600); s.api = False; s.c.run(100); s.mqtt = False; s.c.run(115)
    s.temps["gene"] = "IDLE"; s.c.run(5); s.api = True; s.c.run(20)
    check("link back after 220 s, room satisfied, MQTT gone: heat off within 20 s", not s.relay[0])
    ran = []
    for at in range(0, 64, 2):
        s = linked("COOL"); cold = [51.0]; s.g["_lockout_temp"] = lambda: cold[0]
        s.temps["gene"] = "COOLING"; s.c.run(700); s.cooldown_until = s.c.now + 600; s.set_relay(1, False)
        s.c.run(598 + at); on = s.relay[1]; s.api = False; cold[0] = 49.0; s.c.run(100); s.api = True; s.c.run(200)
        ran.append(s.relay[1] and not on)
    check("AC pause ends without a link at 49°F: stays off", not any(ran), sum(ran))


def cold_snap(s):
    """54. 51°F to 49°F between the last evaluation and the heartbeat that would restart the AC"""
    ran = []
    for at in range(0, 64, 2):
        s = linked("COOL"); cold = [51.0]; s.g["_lockout_temp"] = lambda: cold[0]
        s.temps["gene"] = "COOLING"; s.c.run(700); s.cooldown_until = s.c.now + 600; s.set_relay(1, False)
        s.c.run(598 + at); on = s.relay[1]; cold[0] = 49.0; s.c.run(300); ran.append(s.relay[1] and not on)
    check("AC does not start at 49°F, whatever the timing", not any(ran), ran)


def vents_in_delay(s):
    """51. Real vent logic: vents wait for the blower after a mode change and with a silent room"""
    def start(mode):
        s = linked(mode); real(s, "_apply_zone_vents"); s.g["_calc_opening"] = lambda *a: 100
        s.g["_is_warming_up"] = lambda: False
        s.g["_eval_zone"] = lambda zn: None if zn in s.dead else {
            "op": s.temps[zn], "old": s.st["zone_states"].get(zn, "IDLE"), "temp": 64.0, "hyst": 1, "heat_sp": 64, "cool_sp": 76}
        s.temps["gene"] = mode + "ING"; s.c.run(400)
        return s
    for a, b, i in (("HEAT", "COOL", 0), ("COOL", "HEAT", 1)):
        for lost in (False, True, "entity"):
            s = start(a); check(f"{a} runs", s.relay[i]); s.v("ben").reach = False
            if lost == "entity":
                s.missing = (a.lower(),)
            elif lost:
                s.g["switch"].turn_off = lambda entity_id: None
            s.temps["gene"], s.temps["ben"] = "IDLE", b + "ING"; set_mode(s, b); shut = off = 0
            for k in range(175):
                s.c.run(1); off = 0 if s.relay[i] else off + 1
                shut += not any(v.level for v in s.vents.values()) and not s.relay[1 - i]  # then _airflow_guard decides
            check(f"{a}->{b}, new vent unreachable{f', off command lost ({lost})' if lost else ''}: old vent open for the blower", not shut, shut)
            s.v("ben").reach = True; s.missing = (); s.c.run(400)
            check(f"then {b} runs with the right vents", s.relay[1 - i] and s.v("ben").level == 100 and s.v("gene").level == 0,
                  (s.relay, s.v("ben").level, s.v("gene").level))
    s = linked(); s.temps["gene"] = "HEATING"; s.c.run(100)
    s.dead.add("gene"); s.g["_hvac_turn_off"], off = (lambda **k: None), s.g["_hvac_turn_off"]; s.c.run(200)
    check("only this room, furnace still on: its vent stays", s.v("gene").level == 100, s.v("gene").level)
    s.g["_hvac_turn_off"] = off; s.c.run(400); check("later at fan position", s.v("gene").level == 30, s.v("gene").level)
    check("no crashes", not s.crashes, s.crashes[:2])


for f in (normal, lost_pairing, lost_dead, acked_not_moved, stuck_closed, obstructed, dead_sensors,
          one_dead_sensor, bypass, silent, superseded, disabled,
          closes_early, stranger, rejoin_vent_new, limit_survives_restart,
          permit_error, permit_error_open, phone_error,
          strain_other, strain_cooling, hold_basic, hold_warming, hold_open_vent, hold_cold, hold_power_cycle,
          hold_not_burning, warmup_optional, eta_to_start,
          mode_off, crash_recovery, reload_after_heat, disabled_mid_retry, link_lost, mode_flip,
          entity_missing, cool_lockout, reload_fan, min_run_restart, silent_sensor,
          control_lost, handover_vents, after_bypass, reload_link_down, lost_off_command, failed_start_delay,
          mode_change_now, stuck_station_reload, failed_stop, lockout_in_pause, vents_in_delay,
          refused_start, safety_pause, cold_snap, blind):
    scenario(f)
print(f"\n{SRC}: {'all checks passed' if not fails else str(fails) + ' FAILED'}")
sys.exit(bool(fails))
