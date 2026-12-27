#!/usr/bin/env python3
"""Offline simulation of keenect's Keen vent handling: fake HA, fake vents, virtual clock.

    python3 ha/tests/sim_vents.py [path/to/keenect_ha.py]

Runs in a few seconds and talks to nothing. Exit code 1 if a check fails.
"""
import ast, heapq, sys, threading, types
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


for f in (normal, lost_pairing, lost_dead, acked_not_moved, stuck_closed, obstructed, dead_sensors,
          one_dead_sensor, bypass, silent, superseded, disabled,
          closes_early, stranger, rejoin_vent_new, limit_survives_restart,
          permit_error, permit_error_open, phone_error,
          strain_other, strain_cooling, hold_basic, hold_warming, hold_open_vent, hold_cold, hold_power_cycle,
          hold_not_burning, warmup_optional, eta_to_start):
    scenario(f)
print(f"\n{SRC}: {'all checks passed' if not fails else str(fails) + ' FAILED'}")
sys.exit(bool(fails))
