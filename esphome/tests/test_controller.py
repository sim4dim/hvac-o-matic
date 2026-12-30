"""Runs the logic of hvac-controller.yaml as a program on this computer, with real ESPHome
code, a clock that runs 100x faster and simulated sensors and heartbeats. Never contacts
the controller. Needs g++ and its own ESPHome (its clock gets patched):

    python3 -m venv DIR/v && DIR/v/bin/pip install esphome==2026.12.3
    python3 esphome/tests/test_controller.py DIR [other-controller.yaml]

Commands in a scenario are "second:command": wantheat/wantcool/idle set what the
heartbeats ask for, heat/cool also switch directly, tN = supply °C, pN = pressure hPa,
sens0/hb0 stop the readings/heartbeats, byp1/tog1 = Bypass switch/toggle on.
"""
import concurrent.futures as F, glob, os, re, subprocess, sys
from pathlib import Path

HERE = Path(__file__).parent
DIR = Path(sys.argv[1]).resolve()
SRC = Path(sys.argv[2] if len(sys.argv) > 2 else HERE.parent / "hvac-controller.yaml").resolve()
SPEED = 100
fails = 0


def patch_clock():
    p = Path(glob.glob(f"{DIR}/v/lib/python3*/site-packages/esphome/components/host/hal.cpp")[0])
    s = p.read_text()
    if "T_SPEED" in s:
        return
    a, b = s.index("uint32_t IRAM_ATTR HOT millis() {"), s.index("void HOT delay(uint32_t ms) {")
    p.write_text(s[:a] + """static uint64_t test_ms() {  // starts at T_START ms, runs T_SPEED times faster
  static uint64_t t0 = 0, start = 0; static double speed = 1;
  struct timespec spec; clock_gettime(CLOCK_MONOTONIC, &spec);
  uint64_t us = (uint64_t) spec.tv_sec * 1000000ULL + spec.tv_nsec / 1000;
  if (t0 == 0) { t0 = us; const char *e = getenv("T_SPEED"); if (e) speed = atof(e); e = getenv("T_START"); if (e) start = strtoull(e, nullptr, 10); }
  return start + (uint64_t) ((us - t0) * speed / 1000.0);
}
uint32_t IRAM_ATTR HOT millis() { return (uint32_t) test_ms(); }
uint64_t millis_64() { return test_ms(); }
""" + s[b:])


def build():
    w = DIR / "host"; w.mkdir(exist_ok=True); (DIR / "tmp").mkdir(exist_ok=True)
    env = dict(os.environ, TMPDIR=str(DIR / "tmp"))
    subprocess.run([sys.executable, HERE / "make_host_config.py", SRC, w / "hvac-test.yaml"], check=True)
    r = subprocess.run([DIR / "v/bin/esphome", "compile", w / "hvac-test.yaml"], env=env, capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stdout[-3000:])
    return w / ".esphome/build/hvac-test/.pioenvs/hvac-test/program"


def run(prog, script, start=0):
    """[(second, state words)] and [(second, pin)] for every relay pin that goes active."""
    env = dict(os.environ, T_SPEED=str(SPEED), T_SCRIPT=script, T_START=str(start))
    r = subprocess.run([prog], env=env, capture_output=True, text=True, timeout=110, cwd=DIR / "tmp")
    out = r.stdout
    if r.returncode or "> end" not in out:
        sys.exit(f"scenario did not finish (exit {r.returncode}): {script}\n{out[-800:]}")
    states, pins, now = [], [], 0
    for l in out.splitlines():
        m = re.match(r"@(\d+) ([=>]) (.*)", l)
        if m:
            now = int(m[1])
            if m[2] == "=":
                states.append((now, m[3].split()))
        elif states and re.search(r"Setting pin [45] to LOW", l):
            pins.append((now, "HEAT" if "pin 4" in l else "COOL"))
    return states, pins


def at(states, t):
    return [s for x, s in states if x <= t][-1]


def first(states, word, after=0):
    return next((x for x, s in states if word in s and x >= after), None)


def check(name, what, ok, detail=""):
    global fails
    fails += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {name}: {what}{'' if ok else f'  -> {detail}'}")


HOT, PRESS = "1:wantheat;400:t75;520:t50", "1:wantheat;400:p12;520:p1"
RUNS = {
    "overheat": HOT + ";2400:end", "pressure": PRESS + ";2400:end",
    "wrap": HOT + ";2400:end", "hb": "1:wantheat;400:t75;470:hb0;520:t50;2400:end",
    "bypass": HOT + ";700:byp1;900:byp0;1400:end", "toggle": HOT + ";700:tog1;900:tog0;1400:end",
    "manual": HOT + ";1700:byp0;2100:end", "brief": "1:wantheat;400:t75;425:t50;900:end",
    "bootcool": "1:wantcool;700:end", "bootheat": "1:wantheat;500:end",
    "back": "1:wantcool;900:hb0;1500:hb1;2100:end", "restart": "1:wantcool;900:idle;960:cool;1000:cool;1500:end",
    "freeze": "1:wantcool;900:t2;1300:t12;1700:end", "dead": "1:wantcool;900:t2;935:sens0;2400:end",
    "deadfreeze": "1:wantcool;900:t2;1200:sens0;1500:t12;1600:sens1;2000:end",
    "cancel": HOT + ";650:byp0;2000:end", "deadlate": "1:wantcool;900:t2;1065:sens0;2400:end",
    "ylate": "1:wantcool;900:hb0;1100:idle;1700:end", "yrun": "1:wantcool;900:hb0;1700:end",
    "flip": "1:wantheat;400:cool;600:end", "inbypass": "400:byp1;420:heat;460:idle;500:byp0;900:end",
}


EXITS = [f"exit{k}" for k in range(40)]
RUNS.update({n: "1:idle;" + "".join(f"{t}:byp1;{t + 5}:byp0;" for t in range(340, 3200, 325)) + "3250:end" for n in EXITS})


def main():
    patch_clock()
    prog = build()
    with F.ThreadPoolExecutor(len(RUNS)) as p:
        R = dict(zip(RUNS, p.map(lambda n: run(prog, RUNS[n], 2**32 - 1000000 if n == "wrap" else 0), RUNS)))
    for n in ("overheat", "pressure", "wrap", "hb"):
        st, pins = R[n]
        trip = first(st, "FAULT")
        check(n, "trips after about a minute", trip and 455 <= trip <= 500, trip)
        p = first(st, "pearl", trip)
        check(n, "everything off, Pearl disconnected for 15 min", p and 895 <= p - trip <= 940
              and all("esp" in s and "HEAT" not in s for x, s in st if trip <= x < p), (trip, p))
        check(n, "then the Pearl keeps the furnace", "bypass" in at(st, 2390) and not [x for x, _ in pins if x > trip])
    st, _ = R["brief"]; check("brief", "one hot reading does not trip", first(st, "FAULT") is None)
    for n in ("bypass", "toggle"):
        st, _ = R[n]
        check(n, "a person can hand over to the Pearl early", "pearl" in at(st, 800), at(st, 800))
        h = first(st, "HEAT", 900); check(n, "and take control back: heat 2 min later", h and 1020 <= h <= 1090, h)
    st, _ = R["manual"]; h = first(st, "HEAT", 1700)
    check("manual", "Bypass off after the pause: fault cleared, heat 2 min later", h and "FAULT" not in at(st, h) and 1820 <= h <= 1890, h)
    for n, w, lo, hi in (("bootcool", "COOL", 320, 390), ("bootheat", "HEAT", 140, 210)):
        t = first(R[n][0], w); check(n, f"starts {lo}-{hi} s after boot", t and lo <= t <= hi, t)
    st, _ = R["back"]; b = first(st, "bypass", 1000); c = first(st, "COOL", b)
    e = next(x for x, s in st if x > b and "bypass" not in s)
    check("back", "AC waits 300 s after a bypass", c and 300 <= c - e <= 370, (e, c))
    c = first(R["restart"][0], "COOL", 910); check("restart", "AC off 300 s before the next start", c and 1200 <= c <= 1270, c)
    st, _ = R["freeze"]; off = next(x for x, s in st if x > 900 and "COOL" not in s)
    check("freeze", "AC off after 3 min below 38°F, fan stays on", 1080 <= off <= 1150 and "fan" in at(st, off), off)
    c = first(st, "COOL", off); check("freeze", "and back once warm and 300 s off", c and c - off >= 300, c)
    check("dead", "a sensor that dies cold does not stop the AC", "COOL" in at(R["dead"][0], 2390))
    st, _ = R["deadfreeze"]; c = first(st, "COOL", 1150)
    check("deadfreeze", "real freeze, then no readings: off until a warm reading", c and 1600 <= c <= 1730, c)
    # The 30 s safety check falls at a random moment of each of these 360 exits.
    bad = [(n, x) for n in EXITS for x, w in R[n][0] if "esp" in w and "bypass" not in w and "Y-esp" not in w]
    check("exit", "leaving bypass never leaves Y with the Pearl", not bad, bad[:4])
    st, _ = R["cancel"]; p = first(st, "pearl", 500)
    check("cancel", "Bypass off during the pause changes nothing", p and 1350 <= p <= 1430 and first(st, "HEAT", 500) is None, p)
    check("deadlate", "sensor dies after 2.5 min of cold: no lockout", "COOL" in at(R["deadlate"][0], 2390))
    for n in ("ylate", "yrun"):
        st, _ = R[n]; off = next(x for x, s in st if x > 900 and "COOL" not in s)
        b = first(st, "bypass", 1000); y = next((x for x, s in st if x >= b and "Y-esp" not in s), None)
        check(n, "Pearl gets the compressor wire 5 min after cooling stopped", y and 295 <= y - off <= 340, (off, b, y))
        check(n, "and heat and fan at once", "pearl" in at(st, b), at(st, b))
    st, _ = R["bypass"]; b = first(st, "bypass", 700); check("bypass", "no cooling before: Y goes at once", "Y-esp" not in at(st, b + 3), at(st, b + 3))
    st, pins = R["flip"]; check("flip", "never heat and cool together", all(not ("HEAT" in s and "COOL" in s) for _, s in st))
    check("flip", "both ran", first(st, "HEAT") and first(st, "COOL"))
    check("inbypass", "no relay moves while the Pearl has the furnace", not R["inbypass"][1], R["inbypass"][1])
    for n, (st, pins) in R.items():
        starts = len([1 for a, b in zip([(0, [])] + st, st) for w in ("HEAT", "COOL") if w in b[1] and w not in a[1]])
        check(n, "no relay pulse on a blocked start", len(pins) == starts, (len(pins), starts))
    print(f"\n{SRC}: {'all checks passed' if not fails else str(fails) + ' FAILED'}")
    sys.exit(bool(fails))


main()
