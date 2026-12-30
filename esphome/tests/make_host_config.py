"""Real controller logic on the ESPHome 'host' platform: hardware blocks out, test driver in."""
import sys,re
src,out=sys.argv[1:3]; s=open(src).read()
def cut(a,b):
    global s
    i=s.index(a); j=s.index(b,i+5); s=s[:i]+s[j:]
s=s[:0]+"esphome:\n  name: hvac-test\nhost:\n  mac_address: \"02:00:00:00:00:01\"\nlogger:\n  level: DEBUG\n  logs:\n    interval: NONE\n"+s[s.index("api:\n"):]
s=s.replace('''  encryption:
    key: !secret hvac_api_key
''','')
cut("ota:\n","# ---------------------------------------------------------------------------\n# Globals")
# heartbeat: same lambda, called by the driver with a JSON text
i=s.index("mqtt:\n"); j=s.index("# ---------------------------------------------------------------------------\n# Watchdog",i)
lam=s[s.index("- lambda: |-\n",i)+len("- lambda: |-\n"):j]
s=s[:i]+"json:\nscript:\n  - id: heartbeat\n    parameters:\n      h: bool\n      c: bool\n      f: bool\n    then:\n        - lambda: |-\n            JsonDocument doc; JsonObject x = doc.to<JsonObject>(); x[\"heat\"] = h; x[\"cool\"] = c; x[\"fan\"] = f;\n"+lam+s[j:]
cut("  # Low memory warning\n","  # Safety checks\n"); cut("  # Display page toggle\n","# ---------------------------------------------------------------------------\n# I2C")
cut("i2c:\n","# ---------------------------------------------------------------------------\n# Relay switches")
s=re.sub(r"  - platform: restart\n    name: \"Restart\"\n","",s)
cut("light:\n","# ---------------------------------------------------------------------------\n# Warning LED")
i=s.index("  - platform: gpio\n    pin:\n      number: GPIO11"); j=s.index("    on_state:",i)
s=s[:i]+"  - platform: template\n    name: \"Bypass Toggle\"\n    id: bypass_toggle\n    trigger_on_initial_state: true\n"+s[j:]
s=s.replace("  - platform: status\n    name: \"Status\"\n","")
i=s.index("bme68x_bsec2_i2c:")
tail=s[i:]
s=s[:i]+'''sensor:
  - platform: template
    id: supply_temp
    name: "Supply Temperature"
    update_interval: never
    on_value:
      - lambda: "uint32_t _t = millis(); id(supply_last_read) = (_t != 0) ? _t : 1;"
  - platform: template
    id: pressure_delta
    name: "Pressure Delta"
    update_interval: never
'''
if "Safety Fault Reason" in tail:
    s+='text_sensor:\n'+re.search(r'  - platform: template\n    name: "Safety Fault Reason".*?update_interval: never\n',tail,re.S).group(0)
# driver: environment T_SCRIPT = "sec:command;..." in seconds since boot
drv='''  - interval: 1s
    then:
      - lambda: |-
          static std::vector<std::pair<uint32_t, std::string>> todo; static bool init = false;
          static float t_c = 45.0f, dp = 1.0f; static bool sens = true, hb = true, h = false, c = false; static uint32_t nhb = 20, nread = 5;
          static std::string last;
          uint32_t sec = (millis() - T0) / 1000;
          if (!init) { init = true; std::string e = getenv("T_SCRIPT"); size_t p = 0;
            while (p < e.size()) { size_t q = e.find(';', p); if (q == std::string::npos) q = e.size(); std::string x = e.substr(p, q - p); size_t k = x.find(':');
              todo.push_back({(uint32_t) atoi(x.substr(0, k).c_str()), x.substr(k + 1)}); p = q + 1; } id(bypass_toggle).publish_state(false); }
          while (!todo.empty() && sec >= todo[0].first) { std::string x = todo[0].second; todo.erase(todo.begin()); printf("@%u > %s\\n", sec, x.c_str());
            if (x == "end") { fflush(stdout); _exit(0); }
            if (x == "heat") { h = true; c = false; id(heat_sw).turn_on(); } if (x == "cool") { c = true; h = false; id(cool_sw).turn_on(); }
            if (x == "idle") { h = c = false; id(heat_sw).turn_off(); id(cool_sw).turn_off(); }
            if (x == "wantcool") { c = true; h = false; } if (x == "wantheat") { h = true; c = false; }
            if (x == "hb0") hb = false; if (x == "hb1") hb = true; if (x == "sens0") sens = false; if (x == "sens1") sens = true;
            if (x[0] == 't') t_c = atof(x.substr(1).c_str()); if (x[0] == 'p') dp = atof(x.substr(1).c_str());
            if (x == "byp1") id(bypass_sw).turn_on(); if (x == "byp0") id(bypass_sw).turn_off();
            if (x == "tog1") id(bypass_toggle).publish_state(true); if (x == "tog0") id(bypass_toggle).publish_state(false); }
          if (sec >= nread) { nread = sec + 30; if (sens) id(supply_temp).publish_state(t_c); id(pressure_delta).publish_state(dp); }
          if (sec >= nhb) { nhb = sec + 60; if (hb) id(heartbeat).execute(h, c, h || c); }
  - interval: 200ms
    then:
      - lambda: |-
          static int prev = -1;
          int now_ = id(RH).state | id(RC).state << 1 | id(fan_sw).state << 2 | id(changeover_w).state << 3 | id(changeover_g).state << 4 | id(bypass_sw).state << 5 | id(safety_fault) << 6 | id(heat_sw).state << 7 | id(cool_sw).state << 8 | id(changeover_y).state << 9;
          if (now_ != prev) { prev = now_; printf("@%u = %s%s%s%s%s%s%s\\n", (unsigned) ((millis() - T0) / 1000), id(RH).state ? "HEAT " : "", id(RC).state ? "COOL " : "", id(fan_sw).state ? "fan " : "",
              id(changeover_w).state ? "esp " : "pearl ", id(changeover_y).state ? "Y-esp " : "", id(bypass_sw).state ? "bypass " : "", id(safety_fault) ? "FAULT" : ""); }
'''
new="heat_relay" in s
drv=drv.replace("RH","heat_relay" if new else "heat_sw").replace("RC","cool_relay" if new else "cool_sw")
s=s.replace("interval:\n  - interval: 30s","interval:\n"+drv+"  - interval: 30s",1)
s=s.replace("(millis() - T0)","(millis() - ([]{ static uint32_t b = getenv(\"T_START\") ? (uint32_t) strtoull(getenv(\"T_START\"), nullptr, 10) : 0u; return b; }()))")
open(out,'w').write(s)
