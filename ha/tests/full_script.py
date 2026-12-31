"""Offline harness (used by test_full_script.py): real keenect_ha.py control code + a Python transliteration of the
hvac-controller.yaml lambdas, separate API / MQTT links, 1 s steps. Talks to nothing."""
import ast, types, json, sys
from pathlib import Path
SRC = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parents[1] / "pyscript/keenect_ha.py")
Z = {"ben": ("sensor.gw1000_temp_ch7", 62), "gene": ("sensor.gw1000_temp_ch6", 62),
     "mbr": ("sensor.gw1000_temp_ch4", 64), "first_floor": ("sensor.gw1000_indoor_temperature", 69)}

class ESP:
    """Mirrors esphome/hvac-controller.yaml. ms-resolution not needed: t in seconds since boot."""
    def __init__(s, sim): s.sim = sim; s.boot()
    def boot(s):
        s.t0 = s.sim.now; s.heat = s.cool = s.fan = False
        s.on_since = {"heat": 0, "cool": 0}; s.last_off = {"heat": 0, "cool": 0}; s.cd = {"heat": 0, "cool": 0}
        s.bypass, s.from_hb, s.tripped, s.hb, s.api_t = True, True, False, 0, 0
        s.sim.ev("ESP boot (bypass)")
    def ms(s): return (s.sim.now - s.t0) or 0.001
    def turn(s, k, on):
        if getattr(s, k) == on: return
        setattr(s, k, on)
        if k == "fan": return
        guard = 120 if k == "heat" else 300
        if on:
            other = "cool" if k == "heat" else "heat"
            if getattr(s, other): s.turn(other, False)
            if s.cd[k] > s.ms() or (s.last_off[k] > 0 and s.ms() - s.last_off[k] < guard):
                s.sim.ev(f"ESP blocks {k}"); s.turn(k, False); return
            s.on_since[k] = s.ms(); s.fan = True; s.sim.ev(f"ESP {k} ON")
        else:
            if s.on_since[k]: s.last_off[k] = s.ms(); s.sim.ev(f"ESP {k} OFF")
            s.on_since[k] = 0; s.fan = False
    def set_bypass(s, on):
        if on:
            for k in ("heat", "cool", "fan"): s.turn(k, False)
        else: s.from_hb = False
        if s.bypass != on: s.sim.ev(f"ESP bypass {'ON' if on else 'off'}")
        s.bypass = on
    def heartbeat(s, p):
        s.hb = s.ms()
        if s.tripped: return
        if s.from_hb and s.bypass: s.set_bypass(False); return   # delays: relays follow on the next one
        if s.bypass: return
        for k in ("heat", "cool", "fan"):
            if getattr(s, k) != p[k]: s.turn(k, p[k])
    def tick(s):
        if s.sim.api: s.api_t = s.ms(); s.tripped = False
        elif s.ms() - s.api_t > 3600: s.sim.ev("ESP api reboot_timeout"); s.boot(); return
        if int(s.ms()) % 30: return
        if s.api_t and not s.sim.api and s.ms() - s.api_t > 3600: s.tripped = True; s.from_hb |= not s.bypass; s.set_bypass(True)
        for k in ("heat", "cool"):
            if s.cd[k] and s.ms() >= s.cd[k]: s.cd[k] = 0
            if s.on_since[k] and s.ms() - s.on_since[k] > 14400:
                s.sim.ev(f"ESP max-run {k}"); s.turn(k, False); s.cd[k] = s.ms() + 600
        if not s.bypass and (s.hb == 0 or s.ms() - s.hb > 300): s.from_hb = True; s.set_bypass(True)

class Sim:
    def __init__(s, mode="HEAT", temps=None, pearl=None):
        s.now, s.api, s.mqtt, s.log, s.events, s.notes = 1_800_000_000.0, True, True, [], [], []
        s.verbose = False; s.q = []; s.pearl = pearl or (lambda s: (False, False))
        s.states = {"input_select.hvac_mode": mode, "input_boolean.keenect_enabled": "on",
            "input_number.keenect_hysteresis": "1.0", "input_number.vent_closure_delay": "180",
            "input_number.recirculation_delay": "15", "input_boolean.enable_recirculation": "off",
            "input_boolean.enable_circulation": "off", "input_boolean.circ_peak_lockout": "off",
            "input_number.away_heat_setpoint": "55", "input_number.away_cool_setpoint": "85",
            "input_number.cool_lockout_temp": "50", "sensor.weewx_outdoor_temperature": "30" if mode == "HEAT" else "85",
            "sensor.gw1000_barometric_pressure": "29.9", "sensor.hvac_controller_supply_temperature": "125",
            "sensor.hvac_controller_return_temperature": "68", "sensor.hvac_controller_pressure_delta": "0.7",
            "input_text.keenect_persisted_state": "", "input_text.keenect_saved_setpoints": " ",
            "input_text.keenect_vent_health_state": " "}
        for z, (e, sp) in Z.items():
            s.states[e] = str((temps or {}).get(z, sp + 3))
            s.states[f"input_number.{z}_heat_setpoint"] = str(sp); s.states[f"input_number.{z}_cool_setpoint"] = "76"
            s.states[f"input_boolean.away_{z}"] = "off"; s.states[f"input_boolean.circ_optout_{z}"] = "off"
        s.pos = {f"cover.keen_{v}_zha": 0 for v in ("ben", "gene", "mbr_1", "mbr_2")}
        s.pos["number.hvac_1st_floor_register_servo_angle"] = 0
        s.attrs, s.vlog = {}, []
        s.esp = ESP(s); s.esp.set_bypass(False); s.esp.api_t = .001; s.esp.hb = .001
        s.load(); s.boot_script(first=True)
    def ev(s, m): s.events.append((s.now, m))
    # --- HA facade
    def get(s, e):
        e = str(e)
        for k, a in (("heat", "heat"), ("cool", "cool"), ("fan", "fan"), ("bypass", "bypass")):
            if e == f"switch.hvac_controller_{k}":
                return ("on" if getattr(s.esp, a) else "off") if s.api else "unavailable"
        if e in s.pos: return str(s.pos[e]) if e.startswith("number") else ("open" if s.pos[e] else "closed")
        if e not in s.states: raise NameError(e)
        return s.states[e]
    def getattr(s, e):
        if e in s.pos: return {"current_position": s.pos[e]}
        return s.attrs.get(e, {})
    def sw(s, entity_id, on):
        if s.api: s.esp.turn(entity_id.rsplit("_", 1)[1], on)
    def setv(s, entity_id=None, value=None, **k):
        if entity_id in s.pos: s.move(entity_id, value)
        if entity_id.startswith("number."): return      # a missing one is not created
        s.states[entity_id] = str(value)
    def move(s, v, lvl, *a):
        if v not in s.pos: return
        if s.pos[v] != lvl: s.vlog.append((s.now, v, lvl)); s.pos[v] = lvl
    def load(s):
        tree = ast.parse(SRC.read_text().replace("await ", ""))
        tree.body = [n for n in tree.body if not (isinstance(n, (ast.Import, ast.ImportFrom)) and
                     ("home" in ast.unparse(n) or "zigpy" in ast.unparse(n)[:12]))]
        class Any:
            def __getattr__(_, k): return lambda *a, **kw: None
        class St:
            get = staticmethod(s.get); getattr = staticmethod(s.getattr)
            names = staticmethod(lambda domain=None: [e for e in list(s.states) + list(s.pos) if e.startswith((domain or "") + ".")])
            persist = staticmethod(lambda e, default_value=None: s.states.setdefault(e, default_value))
            @staticmethod
            def set(e, v, attrs=None, **k): s.states[e] = v; s.attrs[e] = attrs or {}
        class Log:
            def __getattr__(_, l): return lambda m: s.log.append((s.now, l, m))
        deco = lambda *a, **k: (lambda f: f)
        class Svc:
            def __call__(_, *a, **k): return a[0]
            call = staticmethod(lambda d, n, **k: s.notes.append((s.now, d, k.get("title"))))
        def publish(topic, payload, **k):
            if payload and s.mqtt: s.esp.heartbeat(json.loads(payload)); s.hb_payload = json.loads(payload)
        g = {n: Any() for n in "light input_boolean cover climate homeassistant event".split()}
        g.update(state=St(), log=Log(), hass=None, service=Svc(), time_trigger=deco, state_trigger=deco, event_trigger=deco,
                 task=types.SimpleNamespace(create=lambda f, *a: s.q.append((f, a)), sleep=lambda d: None, unique=lambda *a, **k: None, executor=lambda *a, **k: None),
                 switch=types.SimpleNamespace(turn_on=lambda entity_id: s.sw(entity_id, True), turn_off=lambda entity_id: s.sw(entity_id, False)),
                 number=types.SimpleNamespace(set_value=s.setv), input_number=types.SimpleNamespace(set_value=s.setv),
                 input_text=types.SimpleNamespace(set_value=s.setv), input_select=Any(), mqtt=types.SimpleNamespace(publish=publish),
                 persistent_notification=types.SimpleNamespace(create=lambda **k: s.notes.append((s.now, "bell", k["title"])), dismiss=lambda **k: None))
        exec(compile(tree, str(SRC), "exec"), g)
        g["time_mod"] = types.SimpleNamespace(time=lambda: s.now)
        g["_start_delivery"] = lambda v, l, d=None: s.move(v, l)
        g["_poll_keen_real_status"] = g["_learn_drift_rates"] = lambda *a: {}
        g["_zigbee_ieees"] = lambda: []
        g["_st"]["last_eval_ok"] = s.now
        s.g, s.st, s.q = g, g["_st"], []
    def boot_script(s, first=False):
        s.t0 = s.now; s.last_byp = "x"; s.follow = None
        s.g["_populate_dropdowns"] = s.g["_restore_zone_selects"] = lambda: None
        s.g["_load_zone_config"] = lambda: None        # -> hardcoded fallback zones
        s.g["on_startup"]()
    def reload(s): s.load(); s.boot_script()
    def run(s, seconds, each=None):
        for _ in range(int(seconds)):
            s.now += 1; s.esp.tick(); el = int(s.now - s.t0)
            if el % 15 == 0: s.g["periodic_eval"]()
            if el % 60 == 0: s.g["keenect_heartbeat"]()
            if el % 300 == 0: s.g["periodic_consistency"]()
            if el % 180 == 0: s.g["periodic_recirc"]()
            b = s.get("switch.hvac_controller_bypass")
            if b != s.last_byp: s.last_byp = b; s.g["on_bypass_change"]()
            s.q, q = [], s.q
            if any(f.__name__ == "_eval_followup" for f, a in q): s.follow = s.st["debounce_until"]
            if s.follow and s.now >= s.follow: s.follow = None; s.g["_eval_master"]()
            if each: each(s)
    def t(s, z, v): s.states[Z[z][0]] = str(round(v, 1))
    def furnace(s):   # what W / Y really get
        return s.pearl(s) if s.esp.bypass else (s.esp.heat, s.esp.cool)
    def show(s, since=0, words=None):
        for t, m in s.events:
            if t >= since: print(f"    +{t - s.t_ref:7.0f}s {m}")
