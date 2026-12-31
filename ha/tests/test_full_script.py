#!/usr/bin/env python3
"""Rare cases, run on the complete keenect_ha.py against a fake Home Assistant and ESP32.

    python3 ha/tests/test_full_script.py [path/to/keenect_ha.py]

Talks to nothing. Exit code 1 if a check fails.
"""
from full_script import *

fails = 0


def check(what, ok, detail=""):
    global fails
    fails += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {what}{'' if ok else '  -> ' + str(detail)}")


def no_crash(s):
    bad = [m for _, lvl, m in s.log if "crashed" in m or "failed to restore" in m or "check failed" in m]
    check("no crashes", not bad, bad[:2])


CFG = {1: ("ben", "sensor.gw1000_temp_ch7", "climate.ben_s_room", "cover.keen_ben_zha", "(none)", "cover"),
       2: ("gene", "sensor.gw1000_temp_ch6", "climate.gene_s_room", "cover.keen_gene_zha", "(none)", "cover"),
       3: ("mbr", "sensor.gw1000_temp_ch4", "climate.master_bedroom", "cover.keen_mbr_1_zha", "cover.keen_mbr_2_zha", "cover"),
       4: ("first_floor", "sensor.gw1000_indoor_temperature", "climate.first_floor",
           "number.hvac_1st_floor_register_servo_angle", "(none)", "number")}


def zones_start(change=None, records=None, slow=False):
    """Startup with the real zone loading. change(s) removes entities, records replaces
    saved records, slow: dropdown selections arrive after the zones were loaded."""
    s = Sim(); S = s.states; opts = {}; s.phone = []
    for cfg in CFG.values():
        S[cfg[2]] = "heat"
    for n, (nm, ts, th, v1, v2, vt) in CFG.items():
        p = f"keenect_zone_{n}"; S[f"input_boolean.{p}_enabled"] = "on"; S[f"input_text.{p}_name"] = nm
        S[f"input_text.{p}_persist"] = json.dumps({"ts": ts, "th": th, "v1": v1, "v2": v2})
        for k in ("temp_sensor", "thermostat", "vent_1", "vent_2"):
            S[f"input_select.{p}_{k}"] = "(none)"
        S[f"input_select.{p}_vent_type"] = vt; S[f"input_select.{p}_vent_control"] = "Aggressive"
        top = 45 if vt == "number" else 100
        for k, v in (("heat_min_vo", 7), ("heat_max_vo", top), ("cool_min_vo", 7), ("cool_max_vo", top), ("fan_vo", 15),
                     ("heat_default", 62), ("cool_default", 76)):
            S[f"input_number.{p}_{k}"] = str(v)
    for n in range(1, 5):
        S[f"input_boolean.keenect_passive_{n}_enabled"] = "off"; S[f"input_text.keenect_passive_{n}_persist"] = ""
    S.update(records or {})
    if change:
        change(s)
    s.load()

    def set_options(entity_id, options):       # as in HA: a selection that is gone becomes the first option
        opts[entity_id] = options
        if S.get(entity_id) not in options:
            S[entity_id] = options[0]

    def select_option(entity_id, option):      # an invalid option fails in the background
        if not slow and option in opts.get(entity_id, []):
            S[entity_id] = option
    s.g["input_select"] = types.SimpleNamespace(set_options=set_options, select_option=select_option)
    s.g["service"].__class__.call = staticmethod(lambda d, n, **k: s.phone.append(k.get("message")) if d == "notify" else None)
    s.g["on_startup"]()
    if "_check_zone_setup" in s.g:
        s.g["_check_zone_setup"]()
    s.t0 = s.now; s.last_byp = "off"; s.follow = None
    return s


def heats(s, zone, sensor, temp):
    s.states[sensor] = str(temp); on = [0]
    s.run(1800, lambda s: on.__setitem__(0, on[0] + s.esp.heat))
    return on[0] > 1200


def missing_entities():
    """1. Entities missing or a saved record damaged at startup"""
    ALL = ["ben", "gene", "mbr", "first_floor"]
    s = zones_start(); check("normal start: 4 rooms, no alert", list(s.g["ZONES"]) == ALL and not s.phone, (list(s.g["ZONES"]), s.phone)); no_crash(s)
    good = {z: dict(v) for z, v in s.g["ZONES"].items()}
    s = zones_start(slow=True); check("dropdowns filled late: the same 4 rooms", s.g["ZONES"] == good, s.g["ZONES"])

    def gone(e):
        return lambda s: (s.pos.pop(e, None), s.states.pop(e, None))
    for zone, e, sensor in (("gene", "cover.keen_gene_zha", "sensor.gw1000_temp_ch6"),
                            ("first_floor", "number.hvac_1st_floor_register_servo_angle", "sensor.gw1000_indoor_temperature"),
                            ("mbr", "cover.keen_mbr_2_zha", "sensor.gw1000_temp_ch4"),
                            ("ben", "climate.ben_s_room", "sensor.gw1000_temp_ch7")):
        s = zones_start(gone(e))
        check(f"{e} missing: room stays, phone alert names it", list(s.g["ZONES"]) == ALL and len(s.phone) == 1 and e in s.phone[0],
              (list(s.g["ZONES"]), s.phone))
        check("and it gets heat", heats(s, zone, sensor, 55)); no_crash(s)
    s = zones_start(gone("sensor.gw1000_temp_ch6"))
    check("room sensor missing: phone alert", len(s.phone) == 1 and "gw1000_temp_ch6" in s.phone[0], s.phone)
    check("the other rooms get heat", heats(s, "ben", "sensor.gw1000_temp_ch7", 55)); no_crash(s)
    for what, raw in (("damaged", '{"ts":'), ("empty", ""), ("unknown", "unknown"), ("not a record", "[]"), ("null", "null")):
        for slow in (False, True):
            s = zones_start(records={"input_text.keenect_zone_4_persist": raw}, slow=slow)
            check(f"record {what}: the same 4 rooms, no alert", s.g["ZONES"] == good and not s.phone,
                  (s.g["ZONES"].get("first_floor"), s.phone)); no_crash(s)
    s = zones_start(records={"input_text.keenect_zone_4_persist": "", "input_text.keenect_zone_4_name": "attic"})
    check("room nobody knows: left out, but reported", "attic" not in s.g["ZONES"] and s.phone and "attic" in s.phone[0], s.phone)
    s = zones_start(records={"input_boolean.keenect_zone_2_enabled": "off"})
    check("room switched off on purpose: no alert", "gene" not in s.g["ZONES"] and not s.phone, s.phone)
    s = zones_start(); s.states["input_select.keenect_zone_3_vent_2"] = "(none)"
    old = s.states["input_text.keenect_zone_3_persist"]
    s.g["_persist_zone_config"] = lambda: None     # the save has not arrived yet
    s.g["_on_apply_config"]()
    check("vent removed with Apply: gone, although the old record still has it",
          s.g["ZONES"]["mbr"]["vents"] == ["cover.keen_mbr_1_zha"] and "mbr_2" in old, s.g["ZONES"]["mbr"]["vents"])


def away_over():
    """2. Away switched off while the script is not running"""
    H, C, A, REC = ("input_number.first_floor_heat_setpoint", "input_number.first_floor_cool_setpoint",
                    "input_boolean.away_first_floor", "input_text.keenect_saved_setpoints")

    def start():
        s = Sim(); s.run(60); s.states[A] = "on"; s.g["on_away_change"](var_name=A, value="on"); s.run(60)
        check("away: 55/85", (float(s.states[H]), float(s.states[C])) == (55, 85), (s.states[H], s.states[C]))
        return s
    s = start(); s.states[A] = "off"; s.reload(); s.run(60)
    check("off during a reload: back to 69/76", (float(s.states[H]), float(s.states[C])) == (69, 76), (s.states[H], s.states[C]))
    check("record cleared", not s.states[REC].strip(), s.states[REC])
    s.states[H] = "55"; s.reload(); s.run(60); check("55 chosen by hand later is left alone", float(s.states[H]) == 55, s.states[H]); no_crash(s)
    s = start(); s.states[A] = "off"; s.states[H] = "66"; s.reload(); s.run(60)
    check("heat set by hand meanwhile stays, cool comes back", (float(s.states[H]), float(s.states[C])) == (66, 76), (s.states[H], s.states[C]))
    s = start(); s.reload(); s.run(60); check("still away after a reload: 55", float(s.states[H]) == 55, s.states[H])
    s.states[A] = "off"; s.g["on_away_change"](var_name=A, value="off"); s.run(60); check("then off: 69", float(s.states[H]) == 69, s.states[H])
    s = start(); s.states[A] = "unknown"; s.reload(); s.run(60); s.states[A] = "off"; s.g["on_away_change"](var_name=A, value="off")
    check("away state unknown at startup, off later: 69", float(s.states[H]) == 69, s.states[H]); no_crash(s)


def vents_after_circulation():
    """3. Circulation and recirculation end while the blower runs down, or later"""
    CIRC, REC = "input_boolean.enable_circulation", "input_boolean.enable_recirculation"

    def flip(s, on):
        s.states[CIRC] = "on" if on else "off"; s.g["on_circ_change"]()

    def cycle(circ):
        s = Sim(temps={"gene": 61.8})
        if circ:
            flip(s, True)
        s.run(600); s.t("gene", 63.1)
        while s.esp.heat:
            s.run(1)
        s.t_ref = s.now; return s

    def shut(s):      # seconds after heat off when the last open vent closed
        for k in range(900):
            if not any(s.pos.values()):
                return s.now - s.t_ref
            s.run(1)
    s = cycle(False); t = shut(s); check("normal: closed 180 to 200 s after heat off", t and 180 <= t <= 200, t)
    for circ in (False, True):
        for after in (5, 30, 100, 170):
            s = cycle(circ); flip(s, True); s.run(after); check("fan on", s.esp.fan); flip(s, False); t = shut(s)
            check(f"circulation {'on all along' if circ else 'started at heat off'}, ends {after} s after it: not before 180 s",
                  t and 180 <= t <= 200, t)
            check("fan off", not s.esp.fan); no_crash(s)
    s = cycle(True); s.run(1500); low = min(v for k, v in s.pos.items())
    check("circulation goes on: vents stay at fan position", low >= 15, s.pos)
    s.vlog.clear(); s.run(1500); check("and do not move", not s.vlog, s.vlog[:3])
    s.t_ref = s.now; flip(s, False); t = shut(s); check("ends much later: closed at once", t is not None and t <= 20, t)
    s = Sim(); s.states[REC] = "on"; s.run(1500); check("recirculation runs", s.esp.fan and s.st["recirc_active"])
    s.states[REC] = "off"; s.g["periodic_recirc"](); s.run(70)
    check("switched off: fan off, vents closed", not s.esp.fan and not any(s.pos.values()), (s.esp.fan, s.pos)); no_crash(s)
    s = Sim(); s.states[REC] = "on"; s.run(1500); s.states[REC] = "off"; s.run(200)
    check("also without the switch's own trigger", not s.esp.fan)
    s = Sim(); s.states[REC] = "on"; s.run(1500); s.reload(); s.states[REC] = "off"; s.run(260); check("also after a reload", not s.esp.fan)
    s.states[REC] = "on"; s.run(1000); check("on again: waits its 15 min first", not s.esp.fan or s.st["recirc_active"])


def temperature_gap():
    """4. Room temperatures missing for a moment while the furnace runs"""
    def gap(zones, seconds, evals=False, mode="HEAT", run=600):
        s = Sim(mode=mode, temps={"gene": 61.8 if mode == "HEAT" else 77.5, **({} if mode == "HEAT" else {"ben": 70, "mbr": 70, "first_floor": 70})})
        s.run(run); k = "heat" if mode == "HEAT" else "cool"; check(f"{mode} runs", getattr(s.esp, k))
        keep = {z: s.states[Z[z][0]] for z in zones}; off = [0]
        for z in zones:
            s.states[Z[z][0]] = "unavailable"

        def each(s):
            off[0] += not getattr(s.esp, k)
            if evals and int(s.now) % 3 == 0:
                s.g["_eval_master"]()               # as when many entities change at once
        s.run(seconds, each); at_end = getattr(s.esp, k)
        for z in zones:
            s.states[Z[z][0]] = keep[z]
        s.run(120, each)
        return s, off[0], at_end
    for phase in range(0, 15, 3):
        for zones in (list(Z), ["gene"]):
            for n in (5, 16, 31):
                s, off, _ = gap(zones, n, evals=phase % 2 == 0, run=600 + phase)
                check(f"{'all rooms' if len(zones) > 1 else 'the calling room'} missing for {n} s, phase {phase}: heat never stops", off == 0, off)
    no_crash(s)
    s, off, _ = gap(["ben"], 300); check("another room missing for 5 min: heat never stops", off == 0, off)
    s, off, _ = gap(list(Z), 30, mode="COOL"); check("all missing for 30 s: AC never stops", off == 0, off)
    for zones in (list(Z), ["gene"]):
        s, off, on = gap(zones, 90); check(f"{len(zones)} room(s) missing for 90 s: heat is off by then", not on)
        s.run(600); check("heats again once it is back", s.esp.heat); no_crash(s)
    s = Sim(temps={"gene": 61.8}); s.run(600)
    for z in Z:
        s.states[Z[z][0]] = "unavailable"
    s.run(30); s.states["input_select.hvac_mode"] = "OFF"; s.g["on_mode_change"](); s.run(2); check("OFF during the gap: off at once", not s.esp.heat)
    s = Sim(temps={"gene": 61.8}); s.run(600); s.vlog.clear()
    for z in Z:
        s.states[Z[z][0]] = "unavailable"
    while s.esp.heat:
        s.run(1)
    t = s.now; s.run(400); early = [v for v in s.vlog if v[2] == 0 and v[0] - t < 175]
    check("temperatures gone for good: no vent closes before the blower is done", not early, early)
    check("one emergency notice", len([1 for n in s.notes if "EMERGENCY" in str(n[2])]) == 1, s.notes); no_crash(s)


for f in (missing_entities, away_over, vents_after_circulation, temperature_gap):
    print(f.__doc__)
    try:
        f()
    except Exception as e:
        check("scenario ran", False, repr(e))
print(f"\n{SRC}: {'all checks passed' if not fails else str(fails) + ' FAILED'}")
sys.exit(bool(fails))
