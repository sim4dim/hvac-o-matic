"""
Keenect HA - Keen Vent Zone Control for Home Assistant (pyscript)
Replaces Hubitat KeenectLiteMaster + KeenectLiteZone

Controls Keen smart vents as ZHA covers (HA's own Zigbee radio).
HVAC furnace controlled via the ESP32 ESPHome switches.
First floor servo register controlled via ESPHome native API (number entity).

Version: 2.8.9 — four rare cases from the outside reviews (2026-12-31):
- A room stays in control when one of its entities is missing at startup or its saved
  record is damaged: the saved entity, else the built-in one, is used. What is still
  missing after ZONE_CHECK_SECONDS is reported by phone.
- Away switched off while the script was not running: the setpoints from before Away
  come back at startup. They used to stay at the Away values.
- Vents wait for the blower also when circulation ends shortly after heat or AC.
  Recirculation switched off stops at once; it used to run until the next heat call.
- The room that calls loses its temperature for up to TEMP_GAP_SECONDS (one MQTT
  hiccup): the furnace stays on. One missed reading used to stop it.

Version: 2.8.8 — the rest of that review, mostly AC (2026-12-30):
- A shutoff that HA could not send is also taken out of the heartbeat, so MQTT stops
  the furnace or AC. Before, the heartbeat asked for it until the bypass.
- The AC lockout also holds when the ESP32 ended a run by itself (coil freeze, 4 h)
  and would start it again: too cold by then counts as the end of the run.
- The minimum run needs a relay that is on. A start the ESP32 refused (off time after a
  boot or bypass) could otherwise begin after the room had stopped calling.
- A safety shutdown (overheat, pressure) counts as bypass: all vents open at once, for
  the hot furnace and for the backup thermostat 15 min later.
- Vents stay as they are during the blower delay: a mode change no longer closes the
  room that just ran, and a silent room keeps its vent while it is the last one heated.

Version: 2.8.7 — fixes from a review of 2.8.4 to 2.8.6 (2026-12-30):
- The heartbeat is also held when HA has no bypass switch, no relay switch for the
  current mode, or no valid mode. Each of these could leave the house without heat
  while the heartbeat kept the backup thermostat away.
- Link to the ESP32 lost: vents open before the backup thermostat takes over, not
  1-2 min after.
- After a bypass the off-time guard starts new (cool 300 s, heat 120 s): the backup
  thermostat may have run until then.
- Blower delay: counts from the relay's real stop, survives a start that fails and a
  reload without a link to the relays, and a silent room's vent waits for it too.
- HEAT<->COOL stops the old mode at once, like OFF. The heartbeat did that anyway
  within 60 s, while the vents had already changed.
- A reload no longer makes a stuck weather station look fresh for 45 min.

Version: 2.8.6 — a silent bedroom sensor is not trusted (2026-12-30):
- HA keeps the last temperature of a dead GW1000 sensor (37.2°F for 61 h in Nov
  2026), so its room heated without end or never. When the GW1000 has not heard it
  for SENSOR_SILENT_SECONDS, the room counts as having no temperature: no heat call,
  vent at fan position, other rooms as usual. The phone alert is housekeeping's.

Version: 2.8.5 — fixes from a third outside review (2026-12-30):
- A relay entity missing in HA at the moment of a start (reload of the ESPHome
  integration) left hvac_on=True without heat until a restart, while the heartbeat
  looked healthy. A missing entity now counts as offline, and an unfinished start
  is done again. A fan push that fails no longer cancels the start: the ESP32 turns
  the fan on with heat and cool.
- The AC lockout ended after 45 min of an unchanged outdoor reading, also when it
  really was that cold. When the station cannot be trusted, the forecast decides.
- A reload during a run no longer switches the fan off.
- The minimum run counts from the relay's real start, also when the ESP32 ended a
  run by itself (4 h limit, coil freeze) and started again later.

Version: 2.8.4 — fixes from two outside reviews (2026-12-29):
- HA loses the ESP32 while MQTT still works: the heartbeat is held after
  RELAYS_LOST_SECONDS, so the backup thermostat takes over. Before, heat that was
  on stayed on without end, and heat that was off could not start.
- HEAT<->COOL within MIN_RUN_TIME of a start: the old mode is switched off once
  that time is over, also while a room calls in the new mode.
- The heartbeat never asks for heat or cool that the selected mode does not allow.
  OFF chosen while HA had lost the ESP32 kept sending heat:true over MQTT.
- OFF closes the vents after the blower delay, not at once, and not before the
  shutoff worked. A reload during that delay no longer closes them early either.
- Bypass caused by crashing evals is retried (CRASH_RETRY_SECONDS, doubling up to
  CRASH_RETRY_MAX). It used to last until a reload, even with the error gone.
- A vent command waiting for its retry is dropped once keenect is disabled.

Version: 2.8.3 — ETA to Start needs ETA_TREND_SETTLE_MIN since the room's turning
point before it shows a time (2026-12-27). A sensor that flicked up one 0.2 F step
and back looked like fast cooling: "~15 min" for a room 2 F above its setpoint.

Version: 2.8.2 — ETA to Start says "stable" again for a room that is not heading
for a cycle (2026-12-27). 2.8.0 showed "calculating…" there, for hours, and with
three learned periods would have shown a time for a room that is flat or warming.
The trend now comes from the last ETA_TREND_MIN minutes of idle, not from 10: the
room sensors move in 0.2 F steps, so a slowly cooling room looks flat for 20 min.

Version: 2.8.1 — vents open fully at the start of a heat cycle (user, 2026-12-27).
The 2 min warm-up at minimum opening (heat_min_vo) is now optional:
input_boolean.keenect_vent_warmup, off by default. Missing helper = off.

Version: 2.8.0 — dashboard indicators that mean something (2026-12-27).
Checked against 9.6 days of history. No change to heating control, except that a
crash in the ETA code can no longer stop the control loop.
- ETA to Target: a room whose recent runs took about equally long counts down from
  their median; otherwise the measured slope, as before.
- ETA to Start: rough ("~1 h"), from how fast the room cooled in its last idle
  periods. The 10-minute slope was 10-25 min early and blank half the time.
- Anomalies: checks rooms that do not warm, lost/stuck vents, duct pressure, high
  fire and jumping sensors. It used to look only for a room cooling during heat,
  about 10% of the time, and never reported anything but OK.
- Heat loss: from furnace-off stretches, shown as the 8 h drop at a fixed 35 F
  difference, so it compares rooms and not the weather.

Version: 2.7.1 — duct pressure strain limit 1.5 -> 2.0 hPa (user, 2026-12-25).
With the humidifier bypass closed, pressure peaked at 1.36 hPa in 7 heat cycles
(1.14 before), too close to 1.5.

Version: 2.7.0 — a stuck vent no longer overheats the house (user, 2026-12-25).
Many vents here are not controlled and the first-floor register is about 15% open
at angle 0, so closed Keens do not mean no airflow.
(1) Heating: the airflow guard opens the other rooms only when the furnace shows
strain (_furnace_strain). In 145 heat cycles (2026-12-15 to 25) supply air peaked
at 138°F and pressure at 1.14 hPa. Cooling still opens them at once (coil freeze).
(2) Heating: a calling room without a confirmed open vent that does not warm up is
put on hold for an hour (_hold_stuck_zones), so it cannot run the furnace forever.

Version: 2.6.27 — joining windows fail safe.
(1) A window is counted and watched before joining is opened, so an open call that
reports an error after taking effect is not missed; joining is then closed again.
(2) An unknown-device alert that could not be sent is retried for a day.

Version: 2.6.26 — tighter Zigbee joining windows for auto-rejoin.
(1) Joining is closed as soon as the lost vent answers, not after the full window.
(2) Any other new Zigbee device that shows up during a window, or in the 2 min
after it, raises a phone alert.
(3) The daily limit is kept in REJOIN_STATE_ENTITY, so a restart does not reset it.

Version: 2.6.25 — vent commands are verified (2026-12-24: Gene stayed open and
off the mesh while HA showed "closed").
(1) ZHA updates current_position as soon as a vent acknowledges a command, so it
does not prove the vent moved, and a failed delivery was never seen at all
(service calls do not block by default). Every cover command now runs in its own
task (_deliver_vent): send, wait, read the level back from the vent, retry.
(2) A vent that keeps failing is a fault: it no longer counts as open for the
airflow guard, and sensor.keenect_vent_real_<x> shows OFFLINE (no contact) or
STUCK (answers but is in the wrong position), which drives the phone alerts.
(3) Auto-rejoin: a Keen that lost its network waits in pairing mode (blinking
green), so keenect opens ZHA joining for a short, limited window and then
re-sends the position. A vent silent for 60 min is asked directly first.
(4) While a room sensor was dead, "park at fan position" and "close idle vents"
undid each other every 15s (14 open/close pairs per Keen in the 2026-12-24 MQTT
outage). Zones parked for a dead sensor are now left alone until it returns.

Version: 2.6.24 — update_gas_price stores the all-in rate (DTE supply price plus
delivery) instead of the supply price alone, and rejects implausible values.

Version: 2.6.23 — loss-of-control fixes from the 2026-12-21 review.
(1) Runaway heat: disabling keenect inside MIN_RUN_TIME, or while the ESP32 was
offline, left main_state=HEATING and the 60s heartbeat kept re-asserting
heat:true forever. Disabling now bypasses min-run, a failed shutoff is retried
every eval, and the heartbeat never asks for heat/cool while disabled.
(2) Failed relay pushes no longer turn keenect_enabled off (~30s of ESP32
outage used to stop heating for good); it keeps retrying and notifies.
(3) Heat/cool START compares the raw sensor with the setpoint instead of
trusting the climate entity's hvac_action, and falls back to the setpoint
input_numbers, so a broken climate_template no longer stops heating.
(4) One missing away_/circ_optout_ helper (renamed zone) or one bad zone no
longer crashes the whole eval. If evals do keep failing, or every room
temperature is lost/frozen, the heartbeat stops so the ESP32 hands over to the
backup thermostat (its 5 min watchdog, which also triggers the bypass alert).
The heartbeat is no longer retained, so an old one cannot undo that.
(5) Airflow guard: if no calling zone has a vent confirmed open, the other
zones open to fan position. In bypass all vents open and stay open.

Version: 2.6.22 — the heating/cooling runtime and cost counters (hr/hc/cr/cc)
moved out of STATE_ENTITY into their own input_text (COST_STATE_ENTITY). The
main blob had grown to 256-263 chars, so _save_state dropped them and the
counters restarted from 0 after an HA restart. On startup each counter takes
the highest of the new entity, the old blob keys and the live sensor.

Version: 2.6.21 — vent health check no longer reports false "stale" for
ZHA Keens: pressure is compared at 3 decimals instead of as an integer
(_round_health_value). ZHA pressure is ~14.25, so the integer rounding
made it look frozen.

Version: 2.6.20 — the per-vent status rows (sensor.keenect_vent_real_<x>) now
refresh as soon as a Keen cover's current_position changes
(on_keen_position_change), not just every 10 min. The dashboard showed MBR
"closed" while both vents were at 100% and the furnace was heating
(2026-11-25 14:04-14:10).

Version: 2.6.19 — InfluxDB gone (add-on not installed, found 2026-11-24), so
history now comes from HA's own recorder (_history_series). The anomaly check
("Anomalies" row) and the overnight heat-loss analysis read the recorder; the
anomaly check now reports "No data" for a demanding zone it could not check,
instead of a false "OK" (it silently skipped every zone while InfluxDB was
missing). Zone learning (_learn_zone_rates/_compute_vent_factors and
sensor.keenect_zone_rates/keenect_rate_*) is deleted: its vent factors have
not been applied since 2.6.x full-open vents (75a18ed, 2026-06-29).

Version: 2.6.18 — Hubitat retired (2026-11-24). Removed the dead Hubitat-only
code: the eventsJson real-status poll (HUBITAT_HOST/_KEEN_HUBITAT_ID), the
clearObstruction recovery loop (_clear_obstruction, _scan_obstructed_vents,
_scan_silent_vents, on_vent_obstructed and the sensor.keen_*_ventstatus
trigger). All of it was already unreachable: it only ran for vent_type
"light", and since 2.6.17 every Keen is vent_type "cover". Real status for
covers (_cover_real_entry) and the phone alerts are unchanged. The generic
"light" vent_type (light.turn_on/off) is kept for any non-Hubitat light vent.

Version: 2.6.17 — MBR 1/2 also on ZHA (re-paired 2026-11-24 13:02) and
switched to cover.keen_mbr_{1,2}_zha; no Keen is on Hubitat any more.
Measured on them (furnace not forced): device Level/OnOff matched 0/15/50/100;
MBR 2 commands take 4-9s (vs 1-4s for Ben/Gene), consistent with its weaker
link (LQI ~112-124, RSSI ~-70).

Version: 2.6.16 — ZHA cover vents. Keen Ben and Gene were factory reset and
re-paired from Hubitat onto HA's own ZHA network on 2026-11-24 (SONOFF MG24,
ch 15) and now appear as cover.keen_{ben,gene}_zha. New vent_type "cover":
commands go through cover.set_cover_position, read-back uses the
current_position attribute ONLY, and real status comes from HA (ZHA
availability + the vent's own temperature/pressure reports), not Hubitat.
Quirks measured live 2026-11-24 (furnace off): the device Level/OnOff
attributes matched every command (0/15/50/100); current_position updated
within 1-4s; the cover's open/closed STATE was wrong for 13-15s+ (Gene showed
"open" at position 0 and "closed" at 50), so the state is never used; each
call takes 1-4s (ZHA waits for the vent's ack); back-to-back commands apply in
order. The vents report power source "Battery or Unknown" (AC eliminator,
battery firmware), so ZHA only marks them unavailable after 6h — the 60-min
real-status check stays the primary offline signal. No clearObstruction for
covers (that was a Hubitat lgk driver command); MBR 1/2 remain on Hubitat.

Version: 2.6.15 — vent-offline alerting loop. 2026-11-23: keen_gene had been
OFFLINE since 11-12 and keen_ben since 11-15, both correctly detected, but the
only alerts were HA persistent notifications, which nobody saw for days. Phone
push + twice-daily reminders now live in ha/packages/keen_vent_alerts.yaml
(plain YAML, independent of this script). Changes here: (1) the real-status
poll no longer stops when keenect_enabled is off (recovery stays gated), so
vent state is still known while control is disabled; (2) sensor.keenect_vent_
real_* gets a checked_at attribute, so last_updated always advances and the
YAML watchdog can tell a dead poll from a quiet one; (3) a vent that reports
again on its own now dismisses its leftover "Vent Offline" notification (one
for keen_mbr_1 had stayed up after it recovered).

Version: 2.6.14 — space out clearObstruction retries. 2.6.13 sent all 3
attempts ~2 min apart (19:33/19:35/19:37 on 2026-11-09), then nothing for an
hour, so a vent that came back a little later was never retried. Sends are
now >= 20 min apart (recovery still rechecked every 2 min) and the cap window
is 6h, so 3 attempts span ~40 min before the "giving up" notification.

Version: 2.6.13 — real Keen status + silent-vent recovery. Investigation
2026-11-09 found keen_mbr_2 had sent NOTHING device-side (no Zigbee report)
since 2026-11-08 11:03 — over 24h — while light.keen_mbr_2 and
sensor.keen_mbr_2_ventstatus both kept showing a normal commanded
open/closed the whole time. Root cause: the Hubitat Keen driver (type 1801)
calls sendEvent() for level/switch/contact/ventStatus INSIDE setLevel()/
on()/off(), before the Zigbee command goes out — those HA entities are a
command echo, not a device report, so 2.6.12's obstruction watch (which only
fires on ventStatus=="obstructed") can never catch this failure mode; the
vent just goes quiet and HA never notices. keenect now polls each Keen's
real Zigbee event history straight from Hubitat's LAN admin API (same
unauthenticated access used for device management; bypasses the Maker API/
HA layer entirely) every 10 min (+ once at startup), filtering out command
and Maker-API-echoed events to find the last genuine device report, and
publishes sensor.keenect_vent_real_<ben|gene|mbr_1|mbr_2> ("open 100%" /
"partial N%" / "closed" / "OFFLINE", with reported_level/reported_at/
last_device_report/silent_minutes/commanded_level/mismatch attributes).
_clear_obstruction() is refactored to take a reason ("obstructed" or
"silent") so a silent vent now gets the same clearObstruction recovery
attempts, attempt cap, and persistent-notification handling the obstructed
path already had — no duplicated logic. Dashboard's four
sensor.keen_*_ventstatus rows (command echoes) are replaced with the new
real-status sensors.

Version: 2.6.12 — auto-clear obstructed Keens. keen_mbr_2 reported
"obstructed" (2026-11-08), then ignored all commands until Hubitat's
clearObstruction was sent by hand. keenect now watches
sensor.keen_*_ventstatus, sends clearObstruction via hubitat.send_command
(max 3 per vent per hour), re-sends the last level on recovery and notifies.

Version: 2.6.11 — honor vent_closure_delay. 7 days of history (2026-10-23..30,
23 single-zone heating cycles) showed vents closing 2-28s after heat-relay-off
in 21/24 closures instead of after the 120s blower spin-down, causing end-of-
cycle whistling. Cause: _eval_master's idle-reconciliation branch fired on the
tick after _hvac_turn_off() with no regard for the pending delayed closure.
It now waits until vents_closed_after_off is True.

Version: 2.6.10 — two Away-mode fixes. FIX A: 2.6.9's "Away" attribution in
sensor.keenect_setpoint_log was racy — confirmed live 2026-07-31 17:21, a
manual setpoint change got logged as "Away" and the reclamp that immediately
corrected it got logged as "System" (inverted). Root cause: on_setpoint_change
calls _eval_master() (which ran _enforce_away_setpoints()) BEFORE resolving
its own attribution, and _enforce_away_setpoints() was stashing "Away" into
the SAME setpoint_user_pending[zone] slot on_climate_set_temperature uses for
real users — clobbering the real user's stash before the outer call could
read it, then the inner reclamp's own on_setpoint_change call found the slot
already emptied by the outer call and fell back to "System". Fixed by making
_enforce_away_setpoints() stop touching setpoint_user_pending entirely;
on_setpoint_change now resolves the real user first (untouched pending
mechanism), and only relabels a still-"System" result as "Away" when the zone
is currently in away mode AND the new value exactly equals the away setpoint
for that heat/cool attribute — deterministic, no shared timing-sensitive
slot. on_away_change's away→off restore writes get an analogous "Away off"
label via the pending stash (safe there since the zone's away boolean is
already off by the time those writes land, so _enforce_away_setpoints can't
clobber it). FIX B: _st["saved_setpoints"] (pre-away setpoints) was in-memory
only, so an HA restart mid-away-mode lost the true pre-away values and a
later away-off restored ZONE_DEFAULTS instead. Now persisted to its own
input_text.keenect_saved_setpoints (mirrors VENT_HEALTH_ENTITY's dedicated-
helper pattern exactly — STATE_ENTITY has no headroom left), saved whenever
saved_setpoints changes and restored at startup into memory only (applied
solely at the away→off transition, same as before).

Version: 2.6.9 — away-mode setpoint enforcement is now continuous, not just
at startup/toggle. Confirmed live 2026-07-31: away_gene (away_cool_setpoint=
78) let a manual setpoint change sit at 79 for 17 minutes, only silently
snapped back by a deploy-driven pyscript.reload landing on on_startup's
one-shot check — which also mislogged the correction as "System", sending
the user hunting for a rogue writer. _eval_master() now calls a new
_enforce_away_setpoints() right after the debounce gate is set (before any
zone's demand math runs), reasserting each away zone's heat/cool setpoint
every ~15s pass. Per-setpoint equality check keeps steady state silent (no
write, no log line, when already correct). The reclamp write re-enters
_eval_master() via on_setpoint_change, but that call always lands inside the
debounce window this pass just opened, so it can only spawn a follow-up
(task.unique-collapsed) — never recurse into the reclamp itself — and that
follow-up finds the value already correct and no-ops. Attributed as "Away"
in sensor.keenect_setpoint_log by stashing setpoint_user_pending[zone] before
each write, reusing the same pending mechanism on_climate_set_temperature
uses, instead of logging as unexplained "System". on_away_change's existing
save/restore-on-toggle-off behavior is unchanged.

Version: 2.6.8 — closes the debounce gap 2.6.7 FIX 4 left open: a debounced
_eval_master() call (periodic_eval landed <2s earlier) was silently dropped
with nothing to replay it, so the "immediate eval on setpoint change" fix did
nothing ~2s out of every 15s (measured live: 14.9s to COOLING, i.e. the old
behavior). A debounced call now spawns _eval_followup() via task.create(),
which waits out the remaining debounce window (re-checking, since a real eval
running in the meantime can push debounce_until further out) and then calls
_eval_master() once. task.unique("keenect_eval_followup") at its top collapses
a burst of these (e.g. a slider drag) down to the single most-recently-spawned
instance, so N rapid debounced calls still produce exactly one follow-up eval.
No change to the debounce gate itself or its re-entrancy guarantee.

Version: 2.6.7 — four fixes from a vent-traffic/staleness audit. (1) _set_vent()
now dedupes level==0 the same as level>0, so circ-reconciliation's per-15s
_set_vent(zn, 0) for circ-excluded zones (e.g. MBR) stops re-sending an
already-off vent every cycle (~100 redundant Zigbee commands/24min, confirmed).
_verify_vents()/_check_vent_health() are unaffected — both already clear/bypass
the vent_levels cache before any corrective re-send, so drift is still
corrected. (2) last_hvac_on_time/last_hvac_off_time (wall-clock epoch, not
monotonic) now persist across HA restarts with bounds-checked restore
(future/negative/>4h-old restored values are treated as unset), so
MIN_RUN_TIME/SHORT_CYCLE_* survive a restart instead of silently resetting;
on_startup still zeroes the restored on-time specifically when the live relay
disagrees with persisted main_state (true on-time unknown in that case, same
reasoning as 2.6.6). (3) _check_vent_health() no longer trusts a sensor's
last_updated (Hubitat re-stamps a fresh last_updated on a cached, days-stale
reading across restarts — confirmed on keen_mbr_2_pressure) or pressure alone
— it now tracks VALUE CHANGE per sensor (persisted in
input_text.keenect_vent_health_state) and calls a zone healthy if EITHER its
pressure or temperature sensor changed recently. (4) Setpoint edits now call
_eval_master() immediately from on_setpoint_change instead of waiting up to
15s for periodic_eval, reusing _eval_master()'s own debounce_until gate for
concurrency safety — no new locking added.

Version: 2.6.6 — circ-during-min-run-hold fix, in three parts (real incident
2026-07-31: HA restarted mid-MIN_RUN_TIME-hold, inside the ESPHome
re-initialization window). (1) _circ_start_effects() refuses to run while
hvac_on is True, and on_startup routes through it instead of a duplicated
inline loop. (2) on_startup no longer blindly forces hvac_on=False from the
persisted blob — it reconciles hvac_on/main_state against the live
switch.hvac_controller_heat/cool first, so (1)'s guard sees the truth after a
restart too; the heatOff/coolOff safety-sync pushes now require both a
confirmed "off" read and persisted-state agreement, to avoid the documented
short-cycle livelock on an ambiguous read. (3) hvac_on reconciliation still
fails toward False on an ambiguous read (protects the push_fail_count
auto-disable path), so it alone can't gate circulation-start; added
_relays_confirmed_off() (requires both relays read a definite "off") and used
it everywhere circulation actually starts. Full reasoning is in each
function's docstring/comments.

Version: 2.6.5 — NIT-1 concurrency hardening: _hvac_turn_on() now sets
_st["hvac_on"] = True before pushing the heat/cool/fan relays (each push is an
await point) instead of after, so a concurrent trigger (on_electricity_price_
change -> _reconcile_peak_lockout, or on_circ_change) that interleaves during
turn-on sees hvac_on=True and no-ops its fanOff/vent-close path instead of
racing in while heat/cool is being asserted. Reverted to False on push
failure. _hvac_turn_off() is unchanged (see NIT-1 review notes) — its flip to
False already happens after its pushes, which is the safe direction.

Version: 2.6.4 — on-peak circulation lockout: Periodic/Continuous circulation and
smart recirculation are suppressed during on-peak TOU windows (input_boolean.
circ_peak_lockout + sensor.electricity_price period=on-peak) to avoid running the
blower at peak electric rates. Fails open (circulation runs normally) if the price
signal is missing/unavailable. Heat/cool demand is never gated by this.
"""

import datetime as dt_mod
import json as json_mod
import time as time_mod
import re as re_mod
import urllib.request
import urllib.parse

from homeassistant.components.zha.helpers import get_zha_gateway as _zha_gateway
from homeassistant.helpers import entity_registry as _entity_registry
from zigpy.types import EUI64 as _EUI64

# ---------------------------------------------------------------------------
# Zone configuration — hardcoded fallback (Phase 1)
# ---------------------------------------------------------------------------
_HARDCODED_ZONES = {
    "ben": {
        "thermostat": "climate.ben_s_room",
        "temp_sensor": "sensor.gw1000_temp_ch7",
        "vents": ["cover.keen_ben_zha"],
        "vent_type": "cover",
        "health_sensors": ["sensor.keen_ben_zha_pressure"],
        "health_sensors_temp": ["sensor.keen_ben_zha_temperature"],
        "heat_min_vo": 15, "heat_max_vo": 100,
        "cool_min_vo": 15, "cool_max_vo": 100,
        "fan_vo": 30,
        "vent_control": "Aggressive",
    },
    "gene": {
        "thermostat": "climate.gene_s_room",
        "temp_sensor": "sensor.gw1000_temp_ch6",
        "vents": ["cover.keen_gene_zha"],
        "vent_type": "cover",
        "health_sensors": ["sensor.keen_gene_zha_pressure"],
        "health_sensors_temp": ["sensor.keen_gene_zha_temperature"],
        "heat_min_vo": 15, "heat_max_vo": 100,
        "cool_min_vo": 15, "cool_max_vo": 100,
        "fan_vo": 30,
        "vent_control": "Aggressive",
    },
    "mbr": {
        "thermostat": "climate.master_bedroom",
        "temp_sensor": "sensor.gw1000_temp_ch4",
        "vents": ["cover.keen_mbr_1_zha", "cover.keen_mbr_2_zha"],
        "vent_type": "cover",
        "health_sensors": ["sensor.keen_mbr_1_zha_pressure", "sensor.keen_mbr_2_zha_pressure"],
        "health_sensors_temp": ["sensor.keen_mbr_1_zha_temperature", "sensor.keen_mbr_2_zha_temperature"],
        "heat_min_vo": 15, "heat_max_vo": 100,
        "cool_min_vo": 15, "cool_max_vo": 100,
        "fan_vo": 30,
        "vent_control": "Aggressive",
    },
    "first_floor": {
        "thermostat": "climate.first_floor",
        "temp_sensor": "sensor.gw1000_indoor_temperature",
        "vents": ["number.hvac_1st_floor_register_servo_angle"],
        "vent_type": "number",
        "health_sensors": [],
        "health_sensors_temp": [],
        "heat_min_vo": 7, "heat_max_vo": 45,  # servo: 7°≈15% of 45° max
        "cool_min_vo": 7, "cool_max_vo": 45,
        "fan_vo": 15,  # ~33% of 45
        "vent_control": "Aggressive",
    },
}

_HARDCODED_PASSIVE = {
    "master_bath": {
        "temp_sensor": "sensor.master_bathroom_temperature_temperature",
    },
    "office": {
        "temp_sensor": "sensor.office_temperature_sonoff_temperature",
    },
    "basement": {
        "temp_sensor": "sensor.basement_sonoff_temperature",
    },
    "guest_bedroom": {
        "temp_sensor": "sensor.guest_bedroom_sonoff_temperature",
    },
}

_HARDCODED_DEFAULTS = {
    "ben": {"heat": 62, "cool": 76},
    "gene": {"heat": 62, "cool": 76},
    "mbr": {"heat": 64, "cool": 76},
    "first_floor": {"heat": 69, "cool": 76},
}

# ---------------------------------------------------------------------------
# Zone configuration — loaded from HA helpers at startup
# ---------------------------------------------------------------------------
ZONES = {}
PASSIVE_ZONES = {}
ZONE_DEFAULTS = {}


def _populate_dropdowns():
    """Populate config dropdown options from available HA entities."""
    try:
        # Temperature sensors
        all_sensors = state.names(domain="sensor")
        temp_sensors = sorted([s for s in all_sensors
                               if "temperature" in s.lower() or "temp" in s.lower()])
        # Also include any sensor with device_class temperature
        for s in all_sensors:
            attrs = state.getattr(s)
            if attrs and attrs.get("device_class") == "temperature" and s not in temp_sensors:
                temp_sensors.append(s)
        temp_sensors = sorted(set(temp_sensors))

        # Thermostats
        thermostats = sorted(state.names(domain="climate"))

        # Vents — lights (Hubitat Keens), covers (ZHA Keens) and numbers (servo registers)
        lights = sorted(state.names(domain="light"))
        covers = sorted(state.names(domain="cover"))
        numbers = sorted(state.names(domain="number"))
        vent_options = sorted(lights + covers + numbers)

        for slot in range(1, 5):
            pfx = f"keenect_zone_{slot}"
            input_select.set_options(
                entity_id=f"input_select.{pfx}_temp_sensor",
                options=["(none)"] + temp_sensors)
            input_select.set_options(
                entity_id=f"input_select.{pfx}_thermostat",
                options=["(none)"] + thermostats)
            input_select.set_options(
                entity_id=f"input_select.{pfx}_vent_1",
                options=["(none)"] + vent_options)
            input_select.set_options(
                entity_id=f"input_select.{pfx}_vent_2",
                options=["(none)"] + vent_options)

        for slot in range(1, 5):
            pfx = f"keenect_passive_{slot}"
            input_select.set_options(
                entity_id=f"input_select.{pfx}_temp_sensor",
                options=["(none)"] + temp_sensors)

        log.info(f"keenect: populated dropdowns — {len(temp_sensors)} temp sensors, "
                 f"{len(thermostats)} thermostats, {len(vent_options)} vent entities")
    except Exception as e:
        log.error(f"keenect: failed to populate dropdowns: {e}")


def _zone_record(pfx):
    """What _persist_zone_config saved for this slot; {} if missing or damaged."""
    try:
        data = json_mod.loads(state.get(f"input_text.{pfx}_persist"))
        return data if isinstance(data, dict) and data.get("ts") else {}
    except Exception:
        return {}


def _first_entity(*candidates):
    """The first real entity id as a plain string, or None."""
    for c in candidates:
        if c and "." in str(c):
            return str(c)
    return None


def _load_zone_config(use_saved=True):
    """Load zone configuration from HA helper entities. A dropdown only offers
    entities that exist right now, so with use_saved an empty one is filled from
    the saved record, and without a usable record from _HARDCODED_ZONES."""
    global ZONES, PASSIVE_ZONES, ZONE_DEFAULTS
    zones = {}
    passive = {}
    defaults = {}

    all_sensor_names = state.names(domain="sensor")

    for slot in range(1, 5):
        pfx = f"keenect_zone_{slot}"
        enabled = state.get(f"input_boolean.{pfx}_enabled")
        if enabled != "on":
            continue
        name = str(state.get(f"input_text.{pfx}_name") or "").strip().lower().replace(" ", "_")
        if not name or name in ("unknown", ""):
            log.warning(f"keenect: zone slot {slot} enabled but no name set")
            continue

        temp_sensor = state.get(f"input_select.{pfx}_temp_sensor")
        thermostat = state.get(f"input_select.{pfx}_thermostat")
        vent_1 = state.get(f"input_select.{pfx}_vent_1")
        vent_2 = state.get(f"input_select.{pfx}_vent_2")
        vent_type = state.get(f"input_select.{pfx}_vent_type") or "light"
        vent_control = state.get(f"input_select.{pfx}_vent_control") or "Aggressive"

        rec = _zone_record(pfx) if use_saved else {}
        builtin = _HARDCODED_ZONES.get(name) if use_saved and not rec else None
        if builtin:
            log.warning(f"keenect: zone '{name}' has no usable saved record, built-in entities fill the gaps")
            rec = {"ts": builtin["temp_sensor"], "th": builtin["thermostat"], "v1": builtin["vents"][0],
                   "v2": builtin["vents"][1] if len(builtin["vents"]) > 1 else "(none)"}

        # Plain strings: state.get() returns StateVal objects that carry the
        # input_select's attributes; state.getattr() on one returns the
        # helper's attributes instead of the vent's.
        temp_sensor = _first_entity(temp_sensor, rec.get("ts"))
        thermostat = _first_entity(thermostat, rec.get("th"))
        if not temp_sensor:
            log.warning(f"keenect: zone '{name}' has no temp sensor")
            continue
        if not thermostat:
            log.warning(f"keenect: zone '{name}' has no thermostat")
            continue
        vents = [v for v in [_first_entity(vent_1, rec.get("v1")), _first_entity(vent_2, rec.get("v2"))] if v]
        if not vents:
            log.warning(f"keenect: zone '{name}' has no vents")
            continue

        # Auto-discover health sensors by convention: light.keen_X -> sensor.keen_X_pressure
        # / sensor.keen_X_temperature. Both are used for liveness (see
        # _check_vent_health) — pressure alone was found to under-report
        # freshness since both are timer-driven, continuously-drifting signals.
        health_sensors = []
        health_sensors_temp = []
        for v in vents:
            if vent_type in ("light", "cover"):
                # light.keen_X -> sensor.keen_X_*, cover.keen_X_zha -> sensor.keen_X_zha_*
                vent_suffix = v.split(".", 1)[1]
                health_entity = f"sensor.{vent_suffix}_pressure"
                if health_entity in all_sensor_names:
                    health_sensors.append(health_entity)
                temp_entity = f"sensor.{vent_suffix}_temperature"
                if temp_entity in all_sensor_names:
                    health_sensors_temp.append(temp_entity)

        heat_min = int(float(state.get(f"input_number.{pfx}_heat_min_vo") or 15))
        heat_max = int(float(state.get(f"input_number.{pfx}_heat_max_vo") or 100))
        cool_min = int(float(state.get(f"input_number.{pfx}_cool_min_vo") or 15))
        cool_max = int(float(state.get(f"input_number.{pfx}_cool_max_vo") or 100))
        fan_vo = int(float(state.get(f"input_number.{pfx}_fan_vo") or 30))
        heat_def = int(float(state.get(f"input_number.{pfx}_heat_default") or 62))
        cool_def = int(float(state.get(f"input_number.{pfx}_cool_default") or 76))

        zones[name] = {
            "thermostat": thermostat,
            "temp_sensor": temp_sensor,
            "vents": vents,
            "vent_type": vent_type,
            "health_sensors": health_sensors,
            "health_sensors_temp": health_sensors_temp,
            "heat_min_vo": heat_min,
            "heat_max_vo": heat_max,
            "cool_min_vo": cool_min,
            "cool_max_vo": cool_max,
            "fan_vo": fan_vo,
            "vent_control": vent_control,
        }
        defaults[name] = {"heat": heat_def, "cool": cool_def}

    # Passive zones
    for slot in range(1, 5):
        pfx = f"keenect_passive_{slot}"
        enabled = state.get(f"input_boolean.{pfx}_enabled")
        if enabled != "on":
            continue
        name = str(state.get(f"input_text.{pfx}_name") or "").strip().lower().replace(" ", "_")
        if not name or name in ("unknown", ""):
            continue
        temp_sensor = state.get(f"input_select.{pfx}_temp_sensor")
        if not temp_sensor or temp_sensor == "(none)":
            continue
        passive[name] = {"temp_sensor": temp_sensor}

    ZONES = zones
    PASSIVE_ZONES = passive
    ZONE_DEFAULTS = defaults

    log.info(f"keenect: loaded {len(ZONES)} active zones: {list(ZONES.keys())}")
    log.info(f"keenect: loaded {len(PASSIVE_ZONES)} passive zones: {list(PASSIVE_ZONES.keys())}")
    return len(ZONES) > 0


def _check_zone_setup():
    """Some minutes after a start: report rooms that were left out and entities
    that HA does not have. Later than the start, because some load slowly."""
    task.unique("keenect_check_zone_setup")
    task.sleep(ZONE_CHECK_SECONDS)
    problems = []
    try:
        for slot in range(1, 5):
            if not _is_on(f"input_boolean.keenect_zone_{slot}_enabled"):
                continue
            name = str(state.get(f"input_text.keenect_zone_{slot}_name") or "").strip().lower().replace(" ", "_")
            if name not in ZONES:
                problems.append(f"room {slot} ({name or 'no name'}) is not controlled, check its settings")
        for zn, zone in ZONES.items():
            for e in [zone["temp_sensor"], zone["thermostat"]] + zone["vents"]:
                try:
                    state.get(e)
                except NameError:
                    problems.append(f"{zn}: {e} does not exist")
        if not problems:
            return
        title, text = "Heating: room setup problem", "; ".join(problems)
        log.error(f"keenect: zone setup - {text}")
        persistent_notification.create(title=title, message=text, notification_id="keenect_zone_setup")
        service.call("notify", "mobile_app_itelephone", title=title, message=text,
                     data={"push": {"interruption-level": "time-sensitive"}}, blocking=True)
    except Exception as e:
        log.error(f"keenect: zone setup check failed: {e}")


def _build_derived_maps():
    """Build setpoint map, zone codes, trigger entity lists from loaded config."""
    global _SETPOINT_MAP, _ZONE_TO_CODE, _CODE_TO_ZONE
    global _HEALTH_SENSOR_CODE, _HEALTH_CODE_SENSOR
    _SETPOINT_MAP = {}
    for zn in ZONES:
        _SETPOINT_MAP[f"input_number.{zn}_heat_setpoint"] = (zn, "heat")
        _SETPOINT_MAP[f"input_number.{zn}_cool_setpoint"] = (zn, "cool")

    _ZONE_TO_CODE = {}
    _CODE_TO_ZONE = {}
    used = set()
    for zn in ZONES:
        display = zn.replace("_", " ").title()
        code = display[0].lower()
        i = 1
        while code in used or not code.isalpha():
            if i >= len(display):
                code = zn[0]  # ultimate fallback to raw zone name char
                break
            code = display[i].lower()
            i += 1
        used.add(code)
        _ZONE_TO_CODE[display] = code
        _CODE_TO_ZONE[code] = display

    # Vent-health liveness codes (FIX 3): <zone_code><vent_index><p|t>, e.g.
    # "m2t" = mbr's 2nd vent's temperature sensor. Built from the live ZONES
    # config so it works whether zones come from HA helpers or the hardcoded
    # fallback, rather than hardcoding sensor entity ids here.
    _HEALTH_SENSOR_CODE = {}
    _HEALTH_CODE_SENSOR = {}
    for zn, zone in ZONES.items():
        zcode = _ZONE_TO_CODE.get(zn.replace("_", " ").title(), zn[0])
        for i, sid in enumerate(zone.get("health_sensors", [])):
            code = f"{zcode}{i + 1}p"
            _HEALTH_SENSOR_CODE[sid] = code
            _HEALTH_CODE_SENSOR[code] = sid
        for i, sid in enumerate(zone.get("health_sensors_temp", [])):
            code = f"{zcode}{i + 1}t"
            _HEALTH_SENSOR_CODE[sid] = code
            _HEALTH_CODE_SENSOR[code] = sid


def _persist_zone_config():
    """Save current input_select values to input_text for restart survival."""
    for slot in range(1, 5):
        pfx = f"keenect_zone_{slot}"
        data = {
            "ts": state.get(f"input_select.{pfx}_temp_sensor") or "(none)",
            "th": state.get(f"input_select.{pfx}_thermostat") or "(none)",
            "v1": state.get(f"input_select.{pfx}_vent_1") or "(none)",
            "v2": state.get(f"input_select.{pfx}_vent_2") or "(none)",
        }
        val = json_mod.dumps(data, separators=(',', ':'))
        input_text.set_value(entity_id=f"input_text.{pfx}_persist", value=val)

    for slot in range(1, 5):
        pfx = f"keenect_passive_{slot}"
        data = {
            "ts": state.get(f"input_select.{pfx}_temp_sensor") or "(none)",
        }
        val = json_mod.dumps(data, separators=(',', ':'))
        input_text.set_value(entity_id=f"input_text.{pfx}_persist", value=val)

    log.info("keenect: zone config persisted to input_text backing store")


def _restore_zone_selects():
    """Restore input_select values from persisted input_text after restart."""
    restored = 0
    for slot in range(1, 5):
        pfx = f"keenect_zone_{slot}"
        raw = state.get(f"input_text.{pfx}_persist")
        if not raw or raw in ("unknown", "", "unavailable"):
            continue
        try:
            data = json_mod.loads(raw)
            for key, entity_suffix in [("ts", "temp_sensor"), ("th", "thermostat"),
                                        ("v1", "vent_1"), ("v2", "vent_2")]:
                val = data.get(key, "(none)")
                if val and val != "(none)":
                    try:
                        input_select.select_option(
                            entity_id=f"input_select.{pfx}_{entity_suffix}",
                            option=val)
                        restored += 1
                    except Exception as e:
                        log.warning(f"keenect: failed to restore {pfx}_{entity_suffix}={val}: {e}")
        except Exception as e:
            log.warning(f"keenect: failed to parse {pfx}_persist: {e}")

    for slot in range(1, 5):
        pfx = f"keenect_passive_{slot}"
        raw = state.get(f"input_text.{pfx}_persist")
        if not raw or raw in ("unknown", "", "unavailable"):
            continue
        try:
            data = json_mod.loads(raw)
            val = data.get("ts", "(none)")
            if val and val != "(none)":
                try:
                    input_select.select_option(
                        entity_id=f"input_select.{pfx}_temp_sensor",
                        option=val)
                    restored += 1
                except Exception as e:
                    log.warning(f"keenect: failed to restore {pfx}_temp_sensor={val}: {e}")
        except Exception as e:
            log.warning(f"keenect: failed to parse {pfx}_persist: {e}")

    log.info(f"keenect: restored {restored} dropdown selections from backing store")


# HVAC Flask server - direct HTTP control (bypasses Hubitat driver)
HVAC_SERVER = "http://192.168.1.123:5000"
# Servo register now controlled via ESPHome native API (number entity)
# Button-to-URL path mapping (matches HVACdriver.groovy push commands)
HVAC_COMMANDS = {
    1: "/off",        # off
    2: "/HEAT/on",    # heatOn
    3: "/HEAT/off",   # heatOff
    4: "/COOL/on",    # coolOn
    5: "/COOL/off",   # coolOff
    6: "/FAN/on",     # fanOn
    7: "/FAN/off",    # fanOff
}

# ESPHome controller mirror: button → switch service calls
ESPHOME_MIRROR_MAP = {
    1: [("turn_off", "switch.hvac_controller_heat"), ("turn_off", "switch.hvac_controller_cool"), ("turn_off", "switch.hvac_controller_fan")],
    2: [("turn_on", "switch.hvac_controller_heat")],
    3: [("turn_off", "switch.hvac_controller_heat")],
    4: [("turn_on", "switch.hvac_controller_cool")],
    5: [("turn_off", "switch.hvac_controller_cool")],
    6: [("turn_on", "switch.hvac_controller_fan")],
    7: [("turn_off", "switch.hvac_controller_fan")],
}

OUTDOOR_TEMP_ENTITY = "sensor.weewx_outdoor_temperature"
OUTDOOR_STUCK_SECONDS = 2700  # unchanged this long -> ask the forecast instead
WEATHER_ENTITY = "weather.forecast_home"

# Supply/return duct sensors (ESPHome hvac-controller)
SUPPLY_TEMP_ENTITY = "sensor.hvac_controller_supply_temperature"
RETURN_TEMP_ENTITY = "sensor.hvac_controller_return_temperature"
PRESSURE_DELTA_ENTITY = "sensor.hvac_controller_pressure_delta"
SAFETY_FAULT_ENTITY = "binary_sensor.hvac_controller_safety_fault"
SUPPLY_FAULT_ENTITY = "binary_sensor.hvac_controller_supply_sensor_fault"
HEAT_SWITCH_ENTITY = "switch.hvac_controller_heat"
# Warmup: hold vents at minimum until supply air is conditioned (optional, heat only)
VENT_WARMUP_ENTITY = "input_boolean.keenect_vent_warmup"
WARMUP_HEAT_DELTA = 15  # supply must be this much warmer than return (°F)
WARMUP_COOL_DELTA = 10  # supply must be this much cooler than return (°F)
WARMUP_FIXED_DELAY = 120  # fallback/max delay (seconds)

# Safety: short-cycle protection and sensor failure thresholds
SHORT_CYCLE_COOL_MIN = 300  # minimum seconds between cool off and next cool on
SHORT_CYCLE_HEAT_MIN = 120  # minimum seconds between heat off and next heat on
MIN_RUN_TIME = 180          # minimum seconds HVAC must run before turning off
ZONE_CHECK_SECONDS = 300    # after a start: report missing rooms and entities
TEMP_GAP_SECONDS = 45       # furnace on: the calling room may miss its temperature this long
SENSOR_FAIL_ALERT = 3       # consecutive None readings before alert (~45s at 15s eval)
SENSOR_FAIL_NEUTRAL = 10    # consecutive None readings before moving vents to neutral (~2.5min)

# Loss-of-control detection (2.6.23)
EVAL_STALE_SECONDS = 180     # no completed eval for this long -> stop the heartbeat
CRASH_RETRY_SECONDS = 900    # crashed evals led to bypass: first retry after this long
CRASH_RETRY_MAX = 14400      # the wait doubles after each retry, up to this
RELAYS_LOST_SECONDS = 120    # HA cannot reach the furnace relays this long -> same
# HA cannot see the ESP32 this long: act as if it is in bypass. It enters bypass 300 s
# after the last heartbeat it got, which can be 60 s old by now: the vents open before that.
BYPASS_ASSUMED_SECONDS = 200
TEMPS_LOST_SECONDS = 300     # every zone temp missing this long -> stop the heartbeat
AIRFLOW_GRACE_SECONDS = 60   # calling zone without a confirmed-open vent -> guard acts
# Heating: the guard acts only beyond these. The ESP32 cuts the heat at 160°F / 10 hPa.
STRAIN_SUPPLY_F = 145
STRAIN_PRESSURE_HPA = 2.0    # normal heating peaks at 1.36 (humidifier bypass closed)
# Calling room, furnace on, no confirmed open vent: hold it if it gains less than
# this. With an open vent the slowest 30 min was 0.4°F (master bedroom, 7 of 43).
HOLD_CHECK_SECONDS = 1800
HOLD_MIN_GAIN = 0.4
HOLD_SECONDS = 3600
HOLD_MIN_TEMP = 55           # never hold a room colder than this
BYPASS_OPEN_RETRY_SECONDS = 180  # keep re-sending "open" this long after bypass engages
# The room sensors have no expire_after, so they keep their last value when the
# GW1000 publisher dies. This one is in the same MQTT payload and does expire
# (180s): "unavailable" means the room temperatures are frozen.
GW1000_ALIVE_ENTITY = "sensor.gw1000_barometric_pressure"
GW1000_FROZEN_SECONDS = 300
# Signal 0 = the GW1000 does not hear that room's sensor. Read every 10 min; a single
# 0 is normal (Ben's room, twice in 10 days), so it has to last.
SENSOR_SILENT_SECONDS = 1200

# Setpoint change tracking — maps input_number to (zone, heat/cool)
# Populated dynamically by _build_derived_maps() at startup
_SETPOINT_MAP = {
    "input_number.ben_heat_setpoint": ("ben", "heat"),
    "input_number.ben_cool_setpoint": ("ben", "cool"),
    "input_number.gene_heat_setpoint": ("gene", "heat"),
    "input_number.gene_cool_setpoint": ("gene", "cool"),
    "input_number.mbr_heat_setpoint": ("mbr", "heat"),
    "input_number.mbr_cool_setpoint": ("mbr", "cool"),
    "input_number.first_floor_heat_setpoint": ("first_floor", "heat"),
    "input_number.first_floor_cool_setpoint": ("first_floor", "cool"),
}
_SETPOINT_LOG_MAX = 20
STATE_ENTITY = "input_text.keenect_persisted_state"
SETPOINT_LOG_ENTITY = "input_text.keenect_setpoint_log_data"
# Dedicated entity for vent-health liveness tracking (FIX 3) — kept separate
# from STATE_ENTITY, which was observed at 233/255 chars live with almost no
# headroom left. NOTE: like STATE_ENTITY/SETPOINT_LOG_ENTITY, this input_text
# helper is created via the HA WS API at deploy time, not via package YAML
# (see ha/packages/irrigation.yaml's comment on the same pattern) — it must
# exist (input_text, max: 255) before this will actually persist; until then
# _save_vent_health_state() fails silently (debug log only) and liveness
# tracking just restarts fresh each reload, same as before this fix.
VENT_HEALTH_ENTITY = "input_text.keenect_vent_health_state"

# Dedicated entity for away-mode pre-away setpoint persistence (FIX B,
# 2.6.10) — same rationale/pattern as VENT_HEALTH_ENTITY directly above:
# STATE_ENTITY has no headroom left, so _st["saved_setpoints"] (populated
# only for zones currently in away mode) gets its own tiny input_text, saved/
# restored by _save_saved_setpoints_state()/_restore_saved_setpoints_state().
# Also created via the HA WS API at deploy time, not package YAML — until it
# exists, save fails silently (debug log only), identical degrade to
# _save_vent_health_state().
SAVED_SETPOINTS_ENTITY = "input_text.keenect_saved_setpoints"

# Dedicated entity for the cost/runtime counters (2.6.22). They used to ride
# in STATE_ENTITY as hr/hc/cr/cc, but that blob reached 256-263 chars and
# _save_state dropped them every time. Same WS-API-created input_text pattern
# as the two entities above; until it exists the save fails silently (debug).
# Format: "hr:<h>;hc:<$>;cr:<h>;cc:<$>".
COST_STATE_ENTITY = "input_text.keenect_cost_state"
# (code, _st key, decimals, published sensor or None)
_COST_FIELDS = [
    ("hr", "heat_runtime", 4, "sensor.hvac_heat_runtime"),
    ("hc", "heat_cost", 2, "sensor.hvac_heat_cost"),
    ("cr", "cool_runtime", 4, "sensor.hvac_cool_runtime"),
    ("cc", "cool_cost", 2, None),
]

# Zone name <-> compact code for setpoint log persistence (255 char limit)
# Populated dynamically by _build_derived_maps() at startup; static values are fallback
_ZONE_TO_CODE = {"Ben": "b", "Gene": "g", "Mbr": "m", "First Floor": "f"}
_CODE_TO_ZONE = {"b": "Ben", "g": "Gene", "m": "Mbr", "f": "First Floor"}

# Sensor entity id <-> compact code for vent-health liveness persistence.
# Populated dynamically by _build_derived_maps() at startup; static values
# are fallback (matches the hardcoded ZONES fallback sensor ids).
_HEALTH_SENSOR_CODE = {
    "sensor.keen_ben_zha_pressure": "b1p", "sensor.keen_ben_zha_temperature": "b1t",
    "sensor.keen_gene_zha_pressure": "g1p", "sensor.keen_gene_zha_temperature": "g1t",
    "sensor.keen_mbr_1_zha_pressure": "m1p", "sensor.keen_mbr_1_zha_temperature": "m1t",
    "sensor.keen_mbr_2_zha_pressure": "m2p", "sensor.keen_mbr_2_zha_temperature": "m2t",
}
_HEALTH_CODE_SENSOR = {v: k for k, v in _HEALTH_SENSOR_CODE.items()}

# Vent health check - if pressure sensor hasn't reported in this many seconds,
# the vent is likely offline. Pressure reports every ~5 min, so 30 min = very stale.
VENT_STALE_SECONDS = 1800  # 30 minutes

# A healthy Keen reports pressure/temperature/level on the Zigbee mesh every
# ~5-10 min (observed live 2026-11-09 across keen_ben/gene/mbr_1: max gap
# 604s over several hours). >60 min with zero device-originated reports means
# the vent itself has gone silent on the mesh — the real 2026-11-08/09
# incident this fixes had keen_mbr_2 silent for over 24h. Generous margin
# over the observed ~10min worst case keeps this from false-triggering on a
# single missed report.
KEEN_REAL_STATUS_STALE_SECONDS = 3600
KEEN_REAL_STATUS_MISMATCH_POINTS = 10    # commanded vs. last-reported level delta
KEEN_REAL_STATUS_MISMATCH_SECONDS = 300  # how long a mismatch must persist before flagging

# Vent command verification and auto-rejoin (2.6.25)
VENT_SETTLE_SECONDS = 6         # command acknowledged -> read the level back
VENT_RETRY_DELAYS = [5, 20]     # waits before the 2nd and 3rd try of a command
VENT_BUSY_MAX_SECONDS = 180     # a delivery older than this no longer blocks a new one
VENT_FAULT_RETRY_EARLY = 60     # retry interval in the first 5 min of a fault
VENT_FAULT_RETRY_SECONDS = 300  # and after that
REJOIN_WINDOW_SECONDS = 120     # how long ZHA accepts joins, each time
REJOIN_RETRY_SECONDS = 30       # retry interval while a window is open
# Waits between the windows for one fault. Any Zigbee device nearby can join
# while one is open, so they are short, spaced out and capped per day.
REJOIN_BACKOFF = [600, 1800, 3600, 10800, 21600]
REJOIN_MAX_PER_DAY = 12
REJOIN_WATCH_SECONDS = 120      # keep looking for unknown devices after a window
REJOIN_ALERT_RETRY_SECONDS = 300  # an unknown-device alert that could not be sent
ETA_STATE_ENTITY = "pyscript.keenect_eta_learned"  # recent run lengths, kept over restarts
ETA_KEEP = 6               # runs and idle periods remembered per zone
ETA_MIN_RUNS = 3           # needed before they are used
ETA_TREND_MIN = 60         # idle readings used to tell a cooling room from a steady one
ETA_TREND_SETTLE_MIN = 10  # a room must have been past its turning point this long
ETA_TREND_MIN_F = 0.1      # F/h towards the setpoint; slower than this is "stable"
ETA_COAST_MIN = 20         # a room keeps warming about this long after its run
FURNACE_STAGE_ENTITY = "sensor.furnace_stage"
NOT_WARMING_MIN = 45       # minutes of heat without...
NOT_WARMING_F = 0.3        # ...this much gain = not warming
NO_HIGH_FIRE_MIN = 16      # the furnace switches to high fire after 10-11 min
SENSOR_JUMP_F = 2.5        # a room cannot change this much in 15 min
SENSOR_JUMP_SHOW = 6 * 3600  # how long a jump stays listed
REJOIN_STATE_ENTITY = "pyscript.keenect_rejoin_windows"  # window times, kept over restarts

# Keys persisted via input_text (survive HA restarts)
_PERSIST_KEYS = [
    "main_state", "hvac_on", "recirc_active", "zone_states",
    "hvac_off_time", "vents_closed_after_off",
    "sensor_fail_parked", "all_none_count",
    "last_hvac_on_time", "last_hvac_off_time",
]

# Sanity bound for restoring last_hvac_on_time/last_hvac_off_time (both
# wall-clock epoch via time.time(), NOT monotonic — see _load_state()). A
# restored timestamp older than this is treated as expired/unset rather than
# arming a stale MIN_RUN_TIME/SHORT_CYCLE guard.
_RESTORED_TS_MAX_AGE = 4 * 3600  # 4 hours

# ---------------------------------------------------------------------------
# Module-level state
# ---------------------------------------------------------------------------
_st = {
    "main_state": "IDLE",
    "zone_states": {},
    "vent_levels": {},
    "hvac_on": False,
    "recirc_active": False,
    "last_all_idle": None,
    "debounce_until": 0.0,
    "hvac_off_time": None,      # timestamp when HVAC was turned off
    "vents_closed_after_off": True,  # whether vents were closed after last HVAC off
    "_last_persisted": None,    # snapshot of last persisted state
    "setpoint_log": [],         # recent setpoint changes for activity panel
    # Cost tracking (monotonically increasing, reset by HA utility_meter)
    "last_cost_time": None,     # timestamp of last cost accumulation
    "heat_runtime": 0.0,        # cumulative heating hours
    "heat_cost": 0.0,           # cumulative heating cost ($)
    "cool_runtime": 0.0,        # cumulative cooling hours
    "cool_cost": 0.0,           # cumulative cooling cost ($)
    "warmup_start": None,       # timestamp when HVAC cycle started (for vent delay)
    # Safety: push failure tracking
    "push_fail_count": 0,
    # Safety: per-zone consecutive sensor failure counts
    "sensor_fail_count": {},
    # Safety: True when any vent was left at fan_vo due to sensor-failure neutral
    "sensor_fail_parked": False,
    # Safety: short-cycle and min-run protection timestamps
    "last_hvac_on_time": 0,
    "last_hvac_off_time": 0,
    # Warmup sensor health flag
    "_warmup_sensors_ok": True,
    # Outdoor temp freshness tracking
    "outdoor_temp_last_value": None,   # last seen outdoor temp value
    "outdoor_temp_last_changed": 0.0,  # timestamp when value last changed
    # Safety: consecutive all-None eval counter (debounce emergency shutoff)
    "all_none_count": 0,
    "temp_gap_since": None,     # furnace on, no temperature from the calling room since
    # ETA: per-zone rolling (timestamp, temp) buffer for rate/ETA computation
    "zone_temp_history": {},
    "idle_temps": {},           # zone -> [(time, temp)] of the current idle period
    "eta_track": {},            # zone -> current run or idle period, see _learn_zone_run
    "eta_learned": {},          # zone -> {"runs": [min], "rates": [F/h]}
    "eta_mode": None,           # HEAT/COOL the learned values belong to
    "sensor_jumps": {},         # zone -> {"at": time, "change": F}
    # Setpoint attribution: zone -> (user_name, timestamp) captured from climate.set_temperature
    # so the follow-on input_number change can be attributed to the real user.
    "setpoint_user_pending": {},
    # Vent-health liveness (FIX 3): sensor_id -> (rounded_value, wallclock_when_last_changed)
    "sensor_liveness": {},
    # Loss-of-control detection (2.6.23)
    "last_eval_ok": time_mod.time(),  # last completed eval (load time = grace period)
    "eval_crash_count": 0,      # consecutive crashed periodic evals
    "crash_retry_at": None,     # in bypass after crashed evals: when to try again
    "crash_retry_wait": CRASH_RETRY_SECONDS,
    "gw_lost_since": None,      # GW1000_ALIVE_ENTITY unavailable since
    "temps_lost_since": None,   # every zone temperature missing since
    "relay_seen": {},           # last definite state of the ESP32 switches
    "stop_wanted": False,       # a shutoff failed: do not ask for heat or cool meanwhile
    "relays_lost_since": None,  # furnace relays unavailable in HA since
    "heartbeat_held": False,
    "bypass_unseen_since": None,  # no state of the bypass switch in HA since
    "heartbeat_unretained": False,  # old retained heartbeat deleted from the broker
    "bypass_since": None,       # ESP32 bypass engaged since
    "airflow_bad_since": None,  # calling zones without a confirmed-open vent since
    "airflow_relief": False,    # other zones opened because of that
    "airflow_logged": False,    # "no open vent, but no strain" was logged
    "airflow_blind_since": None,  # furnace sensors missing since (_furnace_strain)
    "stall": {},                # zone -> {since, temp, seen}: heating without an open vent
    "heat_hold": {},            # zone -> {until, watch, lifted, final}, see _hold_stuck_zones
    # Vent command verification (2.6.25), all keyed by vent entity id
    "vent_gen": {},             # number of the newest command; older deliveries stop
    "vent_busy": {},            # delivery in progress since
    "vent_fault": {},           # vents that do not obey, see _vent_failed()
    "vent_ok_at": {},           # last time the vent itself answered a read
    "rejoin_opened": [],        # times ZHA joining was opened
    "rejoin_until": 0,          # our joining window ends at
    "rejoin_known": None,       # Zigbee devices known before it; None = not watching
    "rejoin_alerts": {},        # unknown devices not alerted yet: address -> {since, next}
}


# ---------------------------------------------------------------------------
# State persistence
# ---------------------------------------------------------------------------
def _persist_snapshot():
    """Return a string of the persisted fields for change detection."""
    return json_mod.dumps({k: _st.get(k) for k in _PERSIST_KEYS}, sort_keys=True)


def _save_state():
    """Persist critical state to an HA input_text entity."""
    # Use compact keys to fit in 255 chars
    # Collect number/servo vent levels (lights report their own state)
    sv = {}
    for zn, zone in ZONES.items():
        if zone.get("vent_type") in ("servo", "number"):
            for vid in zone["vents"]:
                key = f"{zn}:{vid}"
                val = _st["vent_levels"].get(key)
                if val is not None:
                    sv[key] = val
    data = {
        "ms": _st["main_state"],
        "ho": 1 if _st["hvac_on"] else 0,
        "ra": 1 if _st["recirc_active"] else 0,
        "zs": {k: v[:1] for k, v in _st["zone_states"].items()},  # I/H/C/F
        # FIX 2 (2.6.7): rounded to int seconds — this is a 120-300s delay
        # timer, sub-second precision was never needed and this recovers a
        # few chars of the now-tighter 255-char budget (see "lon"/"lof" below).
        "ot": int(_st["hvac_off_time"]) if _st["hvac_off_time"] is not None else None,
        "vc": 1 if _st["vents_closed_after_off"] else 0,
        "sv": sv,
        "sfp": 1 if _st.get("sensor_fail_parked") else 0,  # L8: sensor_fail_parked
        "anc": _st.get("all_none_count", 0),               # L8: all_none_count
        # FIX 2 (2.6.7): short-cycle/min-run timestamps, integer epoch seconds
        # (sub-second precision isn't needed against 120-300s thresholds).
        "lon": int(_st.get("last_hvac_on_time", 0) or 0),
        "lof": int(_st.get("last_hvac_off_time", 0) or 0),
    }
    # Cost counters live in COST_STATE_ENTITY since 2.6.22 (this blob had no
    # room left for them); saved at the same moments as the main state.
    _save_cost_state()
    try:
        val = json_mod.dumps(data, separators=(",", ":"))
        if len(val) > 255:
            log.error(f"keenect: state JSON {len(val)} chars > 255, input_text will reject it")
        input_text.set_value(entity_id=STATE_ENTITY, value=val)
    except Exception as e:
        log.error(f"keenect: failed to save state: {e}")


def _save_cost_state():
    """Persist the runtime/cost counters to COST_STATE_ENTITY (2.6.22).
    Writes only when a rounded value changed, so a steady state causes no
    recorder churn."""
    parts = []
    for code, key, nd, _sensor in _COST_FIELDS:
        parts.append(f"{code}:{round(float(_st.get(key) or 0), nd)}")
    val_str = ";".join(parts)
    if val_str == _st.get("_last_cost_saved"):
        return
    try:
        input_text.set_value(entity_id=COST_STATE_ENTITY, value=val_str)
        _st["_last_cost_saved"] = val_str
    except Exception as e:
        # Debug, not error: expected until the helper is created via the WS API
        # (see COST_STATE_ENTITY), same degrade as _save_vent_health_state().
        log.debug(f"keenect: failed to save cost state (helper may not exist yet): {e}")


def _restore_cost_state():
    """Restore the runtime/cost counters after a restart or reload (2.6.22).

    Each counter only ever increases, so every source below is a snapshot of
    the same counter and the highest one is the newest:
      - COST_STATE_ENTITY (written since 2.6.22);
      - the legacy hr/hc/cr/cc keys from STATE_ENTITY, already put into _st
        by _load_state() (0 when they were dropped for length);
      - the published sensor.hvac_* state, still present after a pyscript
        reload but gone after an HA restart.
    Must run after _load_state()."""
    saved = {}
    try:
        raw = state.get(COST_STATE_ENTITY)
        if raw not in (None, "", " ", "unknown", "unavailable"):
            for part in str(raw).split(";"):
                fields = part.split(":")
                if len(fields) == 2:
                    try:
                        saved[fields[0]] = float(fields[1])
                    except ValueError:
                        pass
    except Exception as e:
        log.debug(f"keenect: cost state entity not readable (may not exist yet): {e}")
    for code, key, _nd, sensor in _COST_FIELDS:
        best = float(_st.get(key) or 0)
        if code in saved:
            best = max(best, saved[code])
        if sensor:
            try:
                best = max(best, float(state.get(sensor)))
            except Exception:
                pass  # sensor missing/unknown after an HA restart
        _st[key] = best
    log.info(
        "keenect: restored cost counters - "
        + ", ".join([f"{key}={_st[key]}" for _c, key, _n, _s in _COST_FIELDS])
    )
    _save_cost_state()  # seed the entity now rather than at the next state change


def _save_if_changed():
    """Save state only when persisted fields have changed."""
    snap = _persist_snapshot()
    if snap != _st.get("_last_persisted"):
        _save_state()
        _st["_last_persisted"] = snap


# Zone state abbreviation mapping
_ZS_MAP = {"I": "IDLE", "H": "HEATING", "C": "COOLING", "F": "FAN ONLY"}


def _load_state():
    """Restore state from the HA input_text entity after restart."""
    try:
        raw = state.get(STATE_ENTITY)
        if raw in (None, "", "{}", "unknown", "unavailable"):
            log.info("keenect: no saved state (first run)")
            return
        data = json_mod.loads(raw)
        _st["main_state"] = data.get("ms", "IDLE")
        _st["hvac_on"] = bool(data.get("ho", 0))
        _st["recirc_active"] = bool(data.get("ra", 0))
        _st["zone_states"] = {
            k: _ZS_MAP.get(v, "IDLE") for k, v in data.get("zs", {}).items()
        }
        _st["hvac_off_time"] = data.get("ot")
        _st["vents_closed_after_off"] = bool(data.get("vc", 1))
        # Restore number/servo vent levels (lights report their own state)
        for key, val in data.get("sv", {}).items():
            _st["vent_levels"][key] = val
        # L8: Restore safety flags
        _st["sensor_fail_parked"] = bool(data.get("sfp", 0))
        _st["all_none_count"] = int(data.get("anc", 0))
        # FIX 2 (2.6.7): Restore short-cycle/min-run timestamps. Both are
        # wall-clock epoch via time.time() (NOT time.monotonic(), which would
        # be garbage after a restart) so restoring the raw value is valid —
        # but bound defensively: a restored timestamp that is in the future,
        # negative, or older than _RESTORED_TS_MAX_AGE is treated as
        # expired/unset (0). A wrongly-"recent" last_hvac_on_time would BLOCK
        # a needed shutoff (MIN_RUN_TIME), which is worse than the bug being
        # fixed, so anything implausible fails toward 0 (no guard armed).
        now_restore = time_mod.time()
        for src_key, dst_key in (("lon", "last_hvac_on_time"), ("lof", "last_hvac_off_time")):
            raw_ts = data.get(src_key, 0)
            try:
                ts = float(raw_ts)
            except (TypeError, ValueError):
                ts = 0
            if ts <= 0 or ts > now_restore + 60 or (now_restore - ts) > _RESTORED_TS_MAX_AGE:
                if ts:
                    log.warning(
                        f"keenect: discarding implausible restored {dst_key}={ts} "
                        f"(now={now_restore:.0f}) — treating as unset"
                    )
                ts = 0
            _st[dst_key] = ts
        # P7: Restore cost tracking counters (legacy keys, pre-2.6.22; the
        # real restore is _restore_cost_state(), which takes the max with these)
        _st["heat_runtime"] = data.get("hr", 0.0)
        _st["heat_cost"] = data.get("hc", 0.0)
        _st["cool_runtime"] = data.get("cr", 0.0)
        _st["cool_cost"] = data.get("cc", 0.0)
        _st["_last_persisted"] = _persist_snapshot()
        log.info(
            f"keenect: restored state - hvac_on={_st['hvac_on']} "
            f"main={_st['main_state']} recirc={_st['recirc_active']} "
            f"zones={_st['zone_states']}"
        )
    except Exception as e:
        log.warning(f"keenect: failed to load state: {e}")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _float(entity_id, default=None):
    """Read entity state as float."""
    try:
        val = state.get(entity_id)
    except Exception:
        return default
    if val in (None, "unknown", "unavailable", ""):
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _is_on(entity_id):
    """True if the entity is "on". A missing entity counts as off: state.get
    raises NameError on it, which used to crash every eval."""
    try:
        return state.get(entity_id) == "on"
    except Exception:
        return False


def _enabled():
    return state.get("input_boolean.keenect_enabled") == "on"


def _relay_state(name):
    """State of an ESP32 switch, or None if HA does not have the entity."""
    try:
        s = state.get(f"switch.hvac_controller_{name}")
    except NameError:
        return None
    if s in ("on", "off"):
        _st["relay_seen"][name] = str(s)
    return s


def _relay_last(name):
    """The same, but the last known state while HA cannot see the switch."""
    s = _relay_state(name)
    return s if s in ("on", "off") else _st["relay_seen"].get(name)


def _bypass_active():
    """True while the ESP32 has handed the furnace to the backup thermostat.
    Once bypass was seen, an unavailable switch still counts as bypass: a dead
    ESP32 leaves the backup thermostat connected."""
    s = _relay_state("bypass")
    if s in ("on", "off"):
        _st["bypass_unseen_since"] = None
        # After an overheat or overpressure the ESP32 keeps all off, then enters bypass.
        return s == "on" or _is_on(SAFETY_FAULT_ENTITY)
    now = time_mod.time()
    if _st["bypass_unseen_since"] is None:
        _st["bypass_unseen_since"] = now
    return _st["bypass_since"] is not None or now - _st["bypass_unseen_since"] >= BYPASS_ASSUMED_SECONDS


def _gw1000_frozen():
    """True when the GW1000 publisher has been silent long enough that the room
    temperatures can no longer be trusted (see GW1000_ALIVE_ENTITY)."""
    try:
        s = state.get(GW1000_ALIVE_ENTITY)
    except Exception:
        s = None  # entity missing: cannot tell, keep trusting the sensors
    now = time_mod.time()
    if s != "unavailable":
        _st["gw_lost_since"] = None
        return False
    if _st["gw_lost_since"] is None:
        _st["gw_lost_since"] = now
    return now - _st["gw_lost_since"] >= GW1000_FROZEN_SECONDS


def _sensor_silent(sensor):
    """True when the GW1000 no longer hears this room sensor (bedrooms only: the
    first floor is the GW1000's own probe, which has no signal reading)."""
    if not sensor.startswith("sensor.gw1000_temp_ch"):
        return False
    try:
        signal = state.get(sensor.replace("_temp_", "_signal_"))
    except NameError:
        return False  # cannot tell, keep trusting the sensor
    return signal == "0" and time_mod.time() - signal.last_changed.timestamp() >= SENSOR_SILENT_SECONDS


def _zone_temp(zone):
    """Room temperature, or None if missing or known to be frozen."""
    sensor = str(zone["temp_sensor"])
    if sensor.startswith("sensor.gw1000_") and _gw1000_frozen():
        return None
    if _sensor_silent(sensor):
        return None
    return _float(sensor)


def _hvac_mode():
    try:
        return state.get("input_select.hvac_mode") or "HEAT"
    except NameError:
        return "missing"  # the heartbeat is held: the backup thermostat takes over


def _vent_delay():
    return int(_float("input_number.vent_closure_delay", 120))


def _recirc_delay_min():
    return int(_float("input_number.recirculation_delay", 15))


def _recirc_enabled():
    return state.get("input_boolean.enable_recirculation") == "on"


def _peak_lockout():
    """True only when the on-peak circulation lockout is armed AND we are
    currently inside an on-peak TOU window (sensor.electricity_price is owned
    by the housekeeping project — read-only here).

    FAILS OPEN: if the lockout toggle is off, or the price sensor/attribute is
    missing, unavailable, or errors, returns False (circulation runs normally).
    A broken/absent housekeeping sensor must never suppress our fan behavior.
    """
    try:
        if state.get("input_boolean.circ_peak_lockout") != "on":
            return False
        attrs = state.getattr("sensor.electricity_price")
        period = attrs.get("period") if attrs else None
    except Exception as e:
        # ANY read failure (missing toggle entity, absent/unavailable price
        # sensor, missing attribute) must fail open — a broken helper must
        # never crash the master control loop or suppress our fan behavior.
        log.warning(f"keenect: peak lockout read failed, failing open: {e}")
        return False
    if period is None:
        return False
    return period == "on-peak"


def _circ_enabled():
    return state.get("input_boolean.enable_circulation") == "on" and not _peak_lockout()


def _zone_circ_excluded(zn):
    """Check if a zone has opted out of circulation via input_boolean."""
    return _is_on(f"input_boolean.circ_optout_{zn}")


def _hysteresis():
    return _float("input_number.keenect_hysteresis", 0.5)


def _cool_lockout_temp():
    return _float("input_number.cool_lockout_temp", 50.0)


_user_cache = {}


def _build_user_cache():
    """Build user_id -> name cache from person entities and HA auth users."""
    # Person entities (reliable, covers real users)
    try:
        for eid in state.names("person"):
            attrs = state.getattr(eid)
            uid = attrs.get("user_id") if attrs else None
            if uid:
                _user_cache[uid] = attrs.get("friendly_name", eid.split(".")[-1].title())
    except Exception as e:
        log.debug(f"keenect: person cache failed: {e}")

    # HA auth users (covers admin/system accounts without person entities)
    try:
        users = hass.auth.async_get_users()
        for u in users:
            if u.id not in _user_cache and u.name:
                _user_cache[u.id] = u.name
    except Exception as e:
        log.debug(f"keenect: auth user cache skipped: {e}")

    if _user_cache:
        log.info(f"keenect: user cache built with {len(_user_cache)} entries")


def _resolve_user(user_id):
    """Resolve HA user_id to friendly name."""
    if not user_id:
        return "System"
    name = _user_cache.get(user_id)
    if name:
        return name
    # Lazy lookup for users added after startup
    try:
        for eid in state.names("person"):
            attrs = state.getattr(eid)
            if attrs and attrs.get("user_id") == user_id:
                name = attrs.get("friendly_name", eid.split(".")[-1].title())
                _user_cache[user_id] = name
                return name
    except Exception:
        pass
    return "Admin"


def _update_setpoint_log_sensor():
    """Publish setpoint change log as a sensor entity."""
    entries = _st.get("setpoint_log", [])
    last = entries[0] if entries else None
    summary = (
        f"{last['user']}: {last['zone']} {last['type']} → {last['new']}°F"
        if last else "No changes"
    )
    state.set("sensor.keenect_setpoint_log", summary, {
        "friendly_name": "Setpoint Changes",
        "icon": "mdi:history",
        "entries": entries,
    })


def _save_setpoint_log():
    """Persist setpoint log to input_text (survives HA restarts).
    Compact pipe-delimited format to fit 255 char limit (~8 entries)."""
    entries = _st.get("setpoint_log", [])
    parts = []
    for e in entries:
        zc = _ZONE_TO_CODE.get(e["zone"], e["zone"][:1].lower())
        tc = e["type"][0].lower()
        ov = int(e["old"]) if e["old"] == int(e["old"]) else e["old"]
        nv = int(e["new"]) if e["new"] == int(e["new"]) else e["new"]
        u = e.get("user", "?")[:8]
        parts.append(f"{e['time']}|{zc}|{tc}|{ov}|{nv}|{u}")
    val = ";".join(parts)
    while len(val) > 255 and ";" in val:
        val = val[:val.rfind(";")]
    try:
        input_text.set_value(entity_id=SETPOINT_LOG_ENTITY, value=val if val else " ")
    except Exception as e:
        log.warning(f"keenect: failed to save setpoint log: {e}")


def _restore_setpoint_log():
    """Restore setpoint log — try sensor attributes (pyscript reload), then input_text (HA restart)."""
    # Try sensor attributes first (richer data, survives pyscript reload)
    try:
        prev = state.getattr("sensor.keenect_setpoint_log")
        if prev and "entries" in prev:
            entries = prev["entries"]
            if entries and isinstance(entries, list) and len(entries) > 0:
                _st["setpoint_log"] = entries[:_SETPOINT_LOG_MAX]
                log.info(f"keenect: restored {len(_st['setpoint_log'])} setpoint log entries from sensor")
                return
    except Exception as e:
        log.warning(f"keenect: sensor setpoint restore failed: {e}")

    # Fallback: input_text (compact format, survives HA restart)
    try:
        raw = state.get(SETPOINT_LOG_ENTITY)
        if raw in (None, "", " ", "unknown", "unavailable"):
            return
        entries = []
        for part in raw.split(";"):
            fields = part.split("|")
            if len(fields) >= 6:
                entries.append({
                    "time": fields[0],
                    "zone": _CODE_TO_ZONE.get(fields[1], fields[1].title()),
                    "type": "Heat" if fields[2] == "h" else "Cool",
                    "old": int(float(fields[3])) if float(fields[3]) % 1 == 0 else float(fields[3]),
                    "new": int(float(fields[4])) if float(fields[4]) % 1 == 0 else float(fields[4]),
                    "user": fields[5],
                })
        if entries:
            _st["setpoint_log"] = entries[:_SETPOINT_LOG_MAX]
            log.info(f"keenect: restored {len(entries)} setpoint log entries from input_text")
    except Exception as e:
        log.warning(f"keenect: input_text setpoint restore failed: {e}")


# ---------------------------------------------------------------------------
# HVAC furnace control
# ---------------------------------------------------------------------------
def _hvac_push(button):
    """Send HVAC command to ESPHome controller via HA switch entities."""
    actions = ESPHOME_MIRROR_MAP.get(button)
    if actions is None:
        log.error(f"keenect: unknown HVAC button {button}")
        return False
    failed = []
    for action, entity in actions:
        # L9: check switch availability before issuing command — unavailable switch
        # must count as a failure so the push_fail_count / auto-disable logic engages.
        try:
            sw_state = state.get(entity)
        except NameError:  # the entity does not exist, e.g. while ESPHome reloads
            sw_state = None
        if sw_state in ("unavailable", "unknown", None):
            log.error(f"keenect: ESPHome {entity} offline (state={sw_state}), treating as push failure")
            failed.append(entity)
            continue
        try:
            if action == "turn_on":
                switch.turn_on(entity_id=entity)
            else:
                switch.turn_off(entity_id=entity)
            log.info(f"keenect: ESPHome {action} {entity}")
        except Exception as e:
            log.error(f"keenect: ESPHome {action} {entity} FAILED: {e}")
            failed.append(entity)
    if failed:
        _st["push_fail_count"] = _st.get("push_fail_count", 0) + 1
        fc = _st["push_fail_count"]
        log.error(f"keenect: ESPHome push failed for {failed} (fail count: {fc})")
        # 2.6.23: this used to turn keenect_enabled off at 5 failures, so ~30s
        # of ESP32 outage during a heat call stopped heating until someone
        # noticed. Retrying is harmless: nothing is sent to an offline switch.
        if fc in (3, 20) or fc % 240 == 0:
            try:
                persistent_notification.create(
                    title="Keenect: ESPHome Push Failures",
                    message=f"{fc} consecutive HVAC push commands failed. Keenect keeps retrying. "
                            f"Check ESP32 hvac-controller.local.",
                    notification_id="keenect_push_fail")
            except Exception:
                pass
        return False
    if _st["push_fail_count"] >= 3:
        try:
            persistent_notification.dismiss(notification_id="keenect_push_fail")
        except Exception:
            pass
    _st["push_fail_count"] = 0
    return True


def _hvac_esphome_mirror(button):
    """No-op: ESPHome is now the primary control path (cutover from Flask)."""
    pass


def _outdoor_temp():
    val = _float(OUTDOOR_TEMP_ENTITY)
    if val is not None:
        prev = _st.get("outdoor_temp_last_value")
        if prev is None or abs(val - prev) >= 0.1:
            _st["outdoor_temp_last_value"] = val
            _st["outdoor_temp_last_changed"] = time_mod.time()
            if prev is None:  # after a reload: HA knows how old the reading is
                try:
                    _st["outdoor_temp_last_changed"] = state.get(OUTDOOR_TEMP_ENTITY).last_changed.timestamp()
                except Exception:
                    pass
    return val


def _lockout_temp():
    """Outdoor temperature for the AC lockout, or None if unknown (AC allowed).
    The station counts while its reading is plausible and moves: a dead one stuck at
    38.5°F once blocked the AC in warm weather. Otherwise the forecast decides.
    (HA ignores unchanged MQTT readings, so steady weather looks like a dead station.)"""
    ot = _outdoor_temp()
    if (ot is not None and -20 <= ot <= 130
            and time_mod.time() - _st["outdoor_temp_last_changed"] <= OUTDOOR_STUCK_SECONDS):
        return ot
    try:
        return float(state.getattr(WEATHER_ENTITY)["temperature"])
    except Exception:
        return None


def _cool_locked_out():
    """True while it is too cold outside to start the AC."""
    ot = _lockout_temp()
    return ot is not None and ot < _cool_lockout_temp()


def _hvac_turn_on():
    """Activate HVAC in current mode."""
    mode = _hvac_mode()
    if mode == "OFF":
        log.info("keenect: HVAC mode OFF, ignoring on request")
        return

    # Short-cycle protection: don't restart too soon after shutoff
    off_elapsed = time_mod.time() - _st["last_hvac_off_time"]
    sc_min = SHORT_CYCLE_COOL_MIN if mode == "COOL" else SHORT_CYCLE_HEAT_MIN
    if _st["last_hvac_off_time"] > 0 and off_elapsed < sc_min:
        log.warning(
            f"keenect: short-cycle blocked - only {off_elapsed:.0f}s since last off "
            f"(minimum {sc_min}s for {mode})"
        )
        return

    if mode == "COOL" and _cool_locked_out():
        log.warning(f"keenect: COOL blocked - outdoor temp {_lockout_temp()}°F < {_cool_lockout_temp()}°F")
        return
    # If already on in a different mode, turn off first
    if _st["hvac_on"] and (
        (mode == "HEAT" and _st["main_state"] == "COOLING") or
        (mode == "COOL" and _st["main_state"] == "HEATING")
    ):
        log.info(f"keenect: mode mismatch ({_st['main_state']} -> {mode}), turning off first")
        _hvac_turn_off()

    # Cancel any pending vent closure; a start that fails puts it back
    pending_off = _st["hvac_off_time"]
    pending_closed = _st["vents_closed_after_off"]
    _st["hvac_off_time"] = None
    _st["vents_closed_after_off"] = True

    # NIT-1: flip hvac_on True before the relay pushes below, each of which is
    # an await point (switch.turn_on/off) where a concurrent trigger (e.g.
    # on_electricity_price_change -> _reconcile_peak_lockout, or
    # on_circ_change) can interleave. Those triggers check `not
    # _st["hvac_on"]` before pushing fanOff/closing vents; if hvac_on were
    # still False while heatOn/coolOn had already been pushed, they'd race in
    # and kill the fan/vents under active heat/cool. Flipping it first makes
    # them see hvac_on=True and no-op instead. All prior branches in this
    # function (short-cycle, cool-lockout, mode-mismatch at line ~872) read
    # _st["hvac_on"] before this point, so they still see the pre-call value.
    # Reverted below on push failure so a failed turn-on doesn't leave
    # hvac_on=True with the relays not reliably engaged.
    _st["hvac_on"] = True

    if mode == "HEAT":
        if not _hvac_push(2):      # heatOn
            log.error("keenect: HVAC HEAT on push failed, not updating state")
            _st["hvac_on"] = False
            _st["hvac_off_time"] = pending_off
            _st["vents_closed_after_off"] = pending_closed
            return
        _hvac_push(6)              # fanOn; the ESP32 does it too
        _st["main_state"] = "HEATING"
    elif mode == "COOL":
        if not _hvac_push(4):      # coolOn
            log.error("keenect: HVAC COOL on push failed, not updating state")
            _st["hvac_on"] = False
            _st["hvac_off_time"] = pending_off
            _st["vents_closed_after_off"] = pending_closed
            return
        _hvac_push(6)              # fanOn; the ESP32 does it too
        _st["main_state"] = "COOLING"
    else:
        _st["hvac_on"] = False
        return
    _st["last_hvac_on_time"] = time_mod.time()
    _st["warmup_start"] = time_mod.time()
    log.info(f"keenect: HVAC ON in {mode} mode (warmup started)")


def _hvac_turn_off(emergency=False):
    """Shut down HVAC with proper sequence.
    emergency=True bypasses min-run check (keenect disabled, or mode changed)."""
    # Min-run protection: don't turn off too quickly after turning on
    relay = _relay_last({"HEATING": "heat", "COOLING": "cool"}.get(_st["main_state"], "heat"))
    if not emergency and _st["last_hvac_on_time"] > 0 and relay != "off":  # "off": start refused by the ESP32
        run_elapsed = time_mod.time() - _st["last_hvac_on_time"]
        mode = _hvac_mode()
        if run_elapsed < MIN_RUN_TIME and mode != "OFF":
            log.warning(
                f"keenect: min-run blocked - only {run_elapsed:.0f}s of {MIN_RUN_TIME}s minimum"
            )
            return

    log.info(f"keenect: HVAC shutdown{' (EMERGENCY)' if emergency else ''}")
    ms = _st["main_state"]
    if ms == "HEATING":
        ok = _hvac_push(3)   # heatOff
    elif ms == "COOLING":
        ok = _hvac_push(5)   # coolOff
    else:
        ok = _hvac_push(1)   # general off

    if not ok:
        log.error("keenect: HVAC mode-off push failed, not changing state")
        _st["stop_wanted"] = True  # the heartbeat tells the ESP32
        return
    _st["stop_wanted"] = False

    if _st["recirc_active"] or _circ_enabled():
        if not _hvac_push(6):   # keep fan
            log.warning("keenect: fan-on push failed during shutdown (non-critical)")
        log.info("keenect: keeping fan on (recirc/circ)")
    else:
        if not _hvac_push(7):   # fan off
            log.warning("keenect: fan-off push failed during shutdown (non-critical)")

    _st["main_state"] = "IDLE"
    _st["hvac_on"] = False
    _st["warmup_start"] = None
    _st["last_hvac_off_time"] = time_mod.time()

    # Schedule delayed vent closure (checked in periodic eval), also with circulation
    # on: it may end before the blower has run down.
    _st["hvac_off_time"] = time_mod.time()
    _st["vents_closed_after_off"] = False
    log.info(f"keenect: vent closure in {_vent_delay()}s (timer-based)")


# ---------------------------------------------------------------------------
# Supply air warmup check
# ---------------------------------------------------------------------------
def _is_warming_up():
    """Check if HVAC is still warming up (supply air not yet conditioned).

    Uses supply/return duct temp delta from ESPHome sensors when available,
    falls back to fixed 120s delay if sensors are offline.
    """
    if not _st["hvac_on"]:
        return False
    start = _st.get("warmup_start")
    if start is None:
        return False

    elapsed = time_mod.time() - start

    # Check timeout first (always works, even if sensors are missing)
    if elapsed >= WARMUP_FIXED_DELAY:
        _st["warmup_start"] = None
        log.info(f"keenect: warmup done (timeout, {elapsed:.0f}s)")
        return False

    # Sensor-based check: supply air is conditioned
    supply = _float(SUPPLY_TEMP_ENTITY)
    ret = _float(RETURN_TEMP_ENTITY)
    if supply is not None and ret is not None:
        _st["_warmup_sensors_ok"] = True
        mode = _hvac_mode()
        if mode == "HEAT" and supply >= ret + WARMUP_HEAT_DELTA:
            _st["warmup_start"] = None
            log.info(f"keenect: warmup done - supply {supply:.1f}°F >= return {ret:.1f}°F + {WARMUP_HEAT_DELTA} ({elapsed:.0f}s)")
            return False
        if mode == "COOL" and supply <= ret - WARMUP_COOL_DELTA:
            _st["warmup_start"] = None
            log.info(f"keenect: warmup done - supply {supply:.1f}°F <= return {ret:.1f}°F - {WARMUP_COOL_DELTA} ({elapsed:.0f}s)")
            return False
    else:
        # P8: Warmup sensor staleness — log once when sensors go missing
        if _st.get("_warmup_sensors_ok", True):
            log.warning(
                f"keenect: warmup sensors unavailable - supply={supply} return={ret}, "
                f"falling back to {WARMUP_FIXED_DELAY}s timeout"
            )
            _st["_warmup_sensors_ok"] = False

    return True


# ---------------------------------------------------------------------------
# Vent control
# ---------------------------------------------------------------------------
def _set_vent(zone_name, level, force=False):
    """Set vent opening for a zone (0-100). In bypass only _open_vents_for_bypass
    (force=True) may move vents: the backup thermostat can fire at any time."""
    if not force and _bypass_active():
        return
    zone = ZONES[zone_name]
    vtype = zone.get("vent_type", "light")
    mode = _hvac_mode()
    if mode == "COOL":
        max_level = zone.get("cool_max_vo", zone.get("heat_max_vo", 100))
    else:
        max_level = zone.get("heat_max_vo", 100)
    level = max(0, min(max_level, int(level)))

    for vent_id in zone["vents"]:
        key = f"{zone_name}:{vent_id}"
        current = _st["vent_levels"].get(key, -99)
        # Dedupe both directions: skip a re-send when already within tolerance
        # of a nonzero target, OR already exactly closed. current defaults to
        # -99 when unknown, so a first-ever call still sends either way.
        # _verify_vents()/_check_vent_health() correct real drift despite this
        # cache: _verify_vents() deletes the cache entry before re-calling
        # _set_vent(), and _check_vent_health() calls _command_vent() directly,
        # bypassing _set_vent() (and this cache) entirely. A command that fails
        # keeps its cache entry: retry_vent_faults() re-sends it.
        if level > 0 and abs(current - level) <= 4:
            continue
        if level == 0 and current == 0:
            continue

        try:
            _command_vent(vtype, vent_id, level)
            _st["vent_levels"][key] = level
            log.info(f"keenect: {zone_name} vent {vent_id} -> {level}")
        except Exception as e:
            log.error(f"keenect: failed {vent_id} -> {level}: {e}")


def _command_vent(vtype, vent_id, level):
    """Send one vent command. Raises on failure; callers own the try/except.
    Cover vents are sent, checked and retried in the background instead."""
    if vtype == "number":
        # ESPHome servo via native HA number entity
        number.set_value(entity_id=vent_id, value=level)
    elif vtype == "cover":
        _start_delivery(vent_id, level)
    elif vtype == "light":
        # Keen vents via Hubitat (light entities)
        if level == 0:
            light.turn_off(entity_id=vent_id)
        else:
            light.turn_on(entity_id=vent_id, brightness_pct=level)


def _read_vent(vent_id):
    """(is_on, raw level 0-255) read from the Keen itself, not from HA's cached
    state. Raises if the vent does not answer. The explicit awaits are needed
    for native coroutines (see _history_series)."""
    entry = _entity_registry.async_get(hass).async_get(vent_id)
    ieee = _EUI64.convert(entry.unique_id[:23])  # "<ieee>-<endpoint>"
    device = _zha_gateway(hass).devices[ieee]
    level_cluster = device.async_get_cluster(1, 8, cluster_type="in")
    res = await level_cluster.read_attributes([0], allow_cache=False, only_cache=False)
    raw = res[0].get(0)
    onoff_cluster = device.async_get_cluster(1, 6, cluster_type="in")
    res = await onoff_cluster.read_attributes([0], allow_cache=False, only_cache=False)
    is_on = res[0].get(0)
    if raw is None or is_on is None:
        raise RuntimeError("empty answer")
    return bool(is_on), int(raw)


def _vent_busy(vent_id):
    since = _st["vent_busy"].get(vent_id)
    return since is not None and time_mod.time() - since < VENT_BUSY_MAX_SECONDS


def _start_delivery(vent_id, level, delays=None):
    """Deliver a cover command in the background. A newer command for the same
    vent makes any older delivery stop."""
    gen = _st["vent_gen"].get(vent_id, 0) + 1
    _st["vent_gen"][vent_id] = gen
    _st["vent_busy"][vent_id] = time_mod.time()
    task.create(_deliver_vent, vent_id, level, gen,
                VENT_RETRY_DELAYS if delays is None else delays)


def _deliver_vent(vent_id, level, gen, delays):
    try:
        _deliver_vent_tries(vent_id, level, gen, delays)
    except Exception as e:
        log.error(f"keenect: delivery to {vent_id} crashed: {e!r}")
    if _st["vent_gen"].get(vent_id) == gen:
        _st["vent_busy"].pop(vent_id, None)


def _deliver_vent_tries(vent_id, level, gen, delays):
    problem = None
    for delay in [0] + delays:
        if delay:
            task.sleep(delay)
        if _st["vent_gen"].get(vent_id) != gen:
            return
        if delay and not (_enabled() or _bypass_active()):
            break  # disabled meanwhile: retry_vent_faults() asks, but does not move it
        problem = _try_vent(vent_id, level)
        if _st["vent_gen"].get(vent_id) != gen:
            return
        if problem is None:
            _vent_ok(vent_id)
            return
        log.warning(f"keenect: {vent_id} -> {level} failed: {problem[1]}")
    _vent_failed(vent_id, level, problem)


def _try_vent(vent_id, level):
    """Send one command and check it at the vent. None if it worked, else
    (kind, text); kind is "lost" (no contact) or "stuck" (answers, wrong position)."""
    try:
        # position 0 closes (device OnOff=off, Level=0)
        cover.set_cover_position(entity_id=vent_id, position=level, blocking=True)
    except Exception as e:
        return ("lost", f"command not delivered ({e})")
    task.sleep(VENT_SETTLE_SECONDS)
    try:
        is_on, raw = _read_vent(vent_id)
    except Exception as e:
        return ("lost", f"no answer from the vent ({e})")
    if raw == 255:
        # Keen's obstruction code; a vent that is fully open reports 254.
        return ("stuck", "obstructed, needs a power cycle")
    pct = round(raw * 100 / 254) if is_on else 0
    if abs(pct - level) > 10:
        return ("stuck", f"reports {pct}% instead of {level}%")
    return None


def _probe_vent(vent_id):
    """Ask a vent for its level without moving it."""
    _st["vent_busy"][vent_id] = time_mod.time()
    try:
        _read_vent(vent_id)
        _vent_ok(vent_id)
    except Exception as e:
        _vent_failed(vent_id, None, ("lost", f"no answer from the vent ({e})"))
    _st["vent_busy"].pop(vent_id, None)


def _vent_ok(vent_id):
    _st["vent_ok_at"][vent_id] = time_mod.time()
    fault = _st["vent_fault"].pop(vent_id, None)
    if fault is not None:
        mins = (time_mod.time() - fault["since"]) / 60
        log.warning(f"keenect: {vent_id} works again after {mins:.0f} min ({fault['text']})")
        _close_rejoin_window()
        _poll_keen_real_status()


def _vent_failed(vent_id, level, problem):
    """Record a vent that does not obey. retry_vent_faults() keeps trying."""
    now = time_mod.time()
    fault = _st["vent_fault"].get(vent_id)
    if fault is None:
        fault = {"since": now, "level": level, "windows": 0, "next_window": now, "window_until": 0}
        _st["vent_fault"][vent_id] = fault
        log.error(f"keenect: VENT FAULT {vent_id}: {problem[1]}")
    if level is not None:
        fault["level"] = level
    fault["kind"] = problem[0]
    fault["text"] = problem[1]
    if fault["kind"] == "lost":
        _open_rejoin_window(vent_id, fault, now)
    if now < fault["window_until"]:
        wait = REJOIN_RETRY_SECONDS
    elif now - fault["since"] < 300:
        wait = VENT_FAULT_RETRY_EARLY
    else:
        wait = VENT_FAULT_RETRY_SECONDS
    fault["next_retry"] = now + wait
    _poll_keen_real_status()


def _open_rejoin_window(vent_id, fault, now):
    """Let a Keen that lost the network (blinking green) join again."""
    recent = [t for t in _st["rejoin_opened"] if now - t < 86400]
    _st["rejoin_opened"] = recent
    if now < fault["next_window"] or len(recent) >= REJOIN_MAX_PER_DAY:
        return
    try:
        # Listed first: without it an unknown device could not be recognised.
        known = _zigbee_ieees()
        recent.append(now)
        _save_rejoin_times()
    except Exception as e:
        log.warning(f"keenect: Zigbee joining not opened: {e}")
        return
    # Recorded before the call: it can fail after joining was really opened.
    if _st["rejoin_known"] is None:
        _st["rejoin_known"] = known
    _st["rejoin_until"] = now + REJOIN_WINDOW_SECONDS
    wait = REJOIN_BACKOFF[min(fault["windows"], len(REJOIN_BACKOFF) - 1)]
    fault["windows"] += 1
    fault["next_window"] = now + wait
    fault["window_until"] = now + REJOIN_WINDOW_SECONDS
    try:
        service.call("zha", "permit", duration=REJOIN_WINDOW_SECONDS, blocking=True)
    except Exception as e:
        log.warning(f"keenect: could not open Zigbee joining: {e}")
        fault["window_until"] = 0
        _close_rejoin_window()
        return
    log.warning(f"keenect: Zigbee joining open for {REJOIN_WINDOW_SECONDS}s so {vent_id} can rejoin")


def _zigbee_ieees():
    """Addresses of all devices the Zigbee radio knows, set up in HA or not."""
    return [str(i) for i in _zha_gateway(hass).application_controller.devices]


def _close_rejoin_window():
    """Close joining early, unless another lost vent still needs it."""
    now = time_mod.time()
    if now >= _st["rejoin_until"]:
        return
    waiting = [v for v, f in _st["vent_fault"].items() if now < f["window_until"]]
    if waiting:
        return
    try:
        service.call("zha", "permit", duration=0, blocking=True)
    except Exception as e:
        log.warning(f"keenect: could not close Zigbee joining early: {e}")
        return
    _st["rejoin_until"] = now
    log.warning("keenect: Zigbee joining closed")


def _check_unknown_joins():
    """Queue an alert for any device that joined during our window and is not a vent."""
    known = _st["rejoin_known"]
    if known is None:
        return
    now = time_mod.time()
    new = [i for i in _zigbee_ieees() if i not in known]
    registry = _entity_registry.async_get(hass)
    vents = []
    for zone in ZONES.values():
        if zone.get("vent_type") == "cover":
            for vent_id in zone["vents"]:
                entry = registry.async_get(vent_id)
                if entry is not None:
                    vents.append(entry.unique_id[:23])
    for ieee in new:
        if ieee not in vents:
            log.error(f"keenect: UNKNOWN ZIGBEE DEVICE {ieee} joined during a vent rejoin window")
            _st["rejoin_alerts"][ieee] = {"since": now, "next": now}
    # Last: a device counts as known only once its alert is queued.
    if now > _st["rejoin_until"] + REJOIN_WATCH_SECONDS:
        _st["rejoin_known"] = None
    else:
        _st["rejoin_known"] = known + new


def _send_join_alerts():
    """Send the queued unknown-device alerts; one that fails is tried again."""
    now = time_mod.time()
    for ieee in list(_st["rejoin_alerts"].keys()):
        alert = _st["rejoin_alerts"][ieee]
        if now < alert["next"]:
            continue
        alert["next"] = now + REJOIN_ALERT_RETRY_SECONDS
        title = "Unknown Zigbee device joined"
        text = (f"{ieee} joined while keenect was letting a lost vent back in. "
                "If you did not add it, remove it in Settings > Devices > Zigbee.")
        try:
            persistent_notification.create(title=title, message=text,
                                           notification_id=f"keenect_join_{ieee.replace(':', '')}")
            service.call("notify", "mobile_app_itelephone", title=title, message=text,
                         data={"push": {"interruption-level": "time-sensitive"}}, blocking=True)
        except Exception as e:
            log.warning(f"keenect: alert for {ieee} not sent: {e}")
            if now - alert["since"] < 86400:
                continue
        _st["rejoin_alerts"].pop(ieee, None)


def _save_rejoin_times():
    state.set(REJOIN_STATE_ENTITY, ",".join([str(int(t)) for t in _st["rejoin_opened"]]) or "none")


def _restore_rejoin_times():
    """Restore the joining windows of the last 24 h, so a restart keeps the limit."""
    try:
        state.persist(REJOIN_STATE_ENTITY, default_value="none")
        saved = [float(t) for t in str(state.get(REJOIN_STATE_ENTITY)).split(",") if t.strip().isdigit()]
        _st["rejoin_opened"] = saved + [t for t in _st["rejoin_opened"] if int(t) not in saved]
        log.info(f"keenect: {len(saved)} joining windows restored, {len(_zigbee_ieees())} Zigbee devices known")
    except Exception as e:
        log.error(f"keenect: joining window restore failed: {e}")


def _retry_vent_faults():
    now = time_mod.time()
    for vent_id in list(_st["vent_fault"].keys()):
        fault = _st["vent_fault"][vent_id]
        if _vent_busy(vent_id) or now < fault["next_retry"]:
            continue
        if fault["level"] is not None and (_enabled() or _bypass_active()):
            _start_delivery(vent_id, fault["level"], [])
        else:
            task.create(_probe_vent, vent_id)  # not in control: do not move it


def _cover_position(vent_id):
    """current_position of a cover vent, or None if unavailable/unknown.
    Never use the cover's open/closed state: on ZHA Keens it lagged 13-15s+
    behind the real position (see 2.6.16 note). Never raises: it is called
    from the control loop, and state.get on a missing entity raises
    NameError (see the partial-deploy trap in the deploy runbook)."""
    try:
        # str(): a vent id read from an input_select helper is a pyscript
        # StateVal, and state.getattr(<StateVal>) returns the HELPER's
        # attributes (its options list), not the cover's — current_position
        # was always None until this (found live 2026-11-24).
        vent_id = str(vent_id)
        s = state.get(vent_id)
        if s in ("unavailable", "unknown", None):
            return None
        attrs = state.getattr(vent_id) or {}
        pos = attrs.get("current_position")
        return int(pos) if pos is not None else None
    except Exception as e:
        log.warning(f"keenect: _cover_position({vent_id}) failed: {e!r}")
        return None


def _uncached_open_covers():
    """Cover vents that are physically open (>10%) but have no commanded
    target in _st["vent_levels"] — e.g. opened by hand, or open across an HA
    restart (vent_levels isn't persisted for Keens). Idle reconciliation only
    looked at cached targets, so such a vent stayed open until the next
    cycle. Seen 2026-11-24: Ben/Gene hand-opened to 100% after the ZHA move
    were never closed by keenect while IDLE."""
    found = []
    for zn, zone in ZONES.items():
        if zone.get("vent_type") != "cover":
            continue
        for vent_id in zone["vents"]:
            key = f"{zn}:{vent_id}"
            if key in _st["vent_levels"]:
                continue  # cached: _verify_vents already reconciles these
            pos = _cover_position(vent_id)
            if pos is not None and pos > 10:
                found.append(key)
    return found


def _close_zone(zone_name):
    _set_vent(zone_name, 0)


def _close_all_vents():
    for zn in ZONES:
        _close_zone(zn)


def _vent_confirmed_open(vtype, vent_id):
    """True only if the vent itself reports being open."""
    if vtype == "cover":
        if vent_id in _st["vent_fault"]:
            return False  # current_position cannot be trusted
        pos = _cover_position(vent_id)
        return pos is not None and pos > 5
    if vtype == "number":
        angle = _float(vent_id)
        return angle is not None and angle > 2
    return _is_on(vent_id)


def _zone_confirmed_open(zn):
    zone = ZONES[zn]
    vtype = zone.get("vent_type", "light")
    return any([_vent_confirmed_open(vtype, v) for v in zone["vents"]])


def _airflow_guard(now, calling):
    """Protect the furnace/AC when no calling zone has a vent that reports open.

    After AIRFLOW_GRACE_SECONDS of that (dead or stuck Keen, first-floor register
    offline) open the other zones to their fan position: when cooling at once,
    when heating only if the furnace shows strain. The stale-vent sweep skips
    closing while this is active and closes them again once a calling zone's vent
    is confirmed open."""
    if (not _st["hvac_on"] or not calling
            or any([_zone_confirmed_open(zn) for zn in calling])):
        _st["airflow_bad_since"] = None
        _st["airflow_blind_since"] = None
        _st["airflow_logged"] = False
        if _st["airflow_relief"]:
            _st["airflow_relief"] = False
            log.warning("keenect: airflow guard cleared")
            try:
                persistent_notification.dismiss(notification_id="keenect_airflow")
            except Exception:
                pass
        return
    if _st["airflow_bad_since"] is None:
        _st["airflow_bad_since"] = now
        return
    if now - _st["airflow_bad_since"] < AIRFLOW_GRACE_SECONDS:
        return
    if not _st["airflow_relief"]:
        why = _furnace_strain(now) if _hvac_mode() == "HEAT" else "cooling"
        if not why:
            if not _st["airflow_logged"]:
                _st["airflow_logged"] = True
                log.warning(f"keenect: no open vent confirmed in calling zones {calling}, "
                            f"furnace airflow is fine - other vents stay as they are")
            return
        _st["airflow_relief"] = True
        log.error(f"keenect: AIRFLOW GUARD - no open vent confirmed in calling zones {calling}, "
                  f"opening the other zones ({why})")
        try:
            persistent_notification.create(
                title="Keenect: Vent Not Opening",
                message=f"{', '.join(calling)} is calling but no vent there reports open. "
                        f"The other rooms' vents were opened to protect the system ({why}).",
                notification_id="keenect_airflow")
        except Exception:
            pass
    for zn, zone in ZONES.items():
        if zn not in calling:
            _set_vent(zn, zone.get("fan_vo", 30))


def _furnace_strain(now):
    """Why the furnace needs more airflow, or None. Sensors that are missing for
    AIRFLOW_GRACE_SECONDS count as strain: without them nobody can tell."""
    supply = _float(SUPPLY_TEMP_ENTITY)
    pressure = _float(PRESSURE_DELTA_ENTITY)
    if supply is not None and supply > STRAIN_SUPPLY_F:
        return f"supply air {supply:.0f}°F"
    if pressure is not None and pressure > STRAIN_PRESSURE_HPA:
        return f"duct pressure {pressure:.1f} hPa"
    if supply is not None and pressure is not None and not _is_on(SUPPLY_FAULT_ENTITY):
        _st["airflow_blind_since"] = None
    elif _st["airflow_blind_since"] is None:
        _st["airflow_blind_since"] = now
    elif now - _st["airflow_blind_since"] >= AIRFLOW_GRACE_SECONDS:
        return "furnace sensors not reporting"
    return None


def _vent_in_contact(vent_id):
    """The vent has no fault and HA has a position for it."""
    if vent_id in _st["vent_fault"]:
        return False
    if vent_id.startswith("cover."):
        return _cover_position(vent_id) is not None
    return _float(vent_id) is not None


def _hold_stuck_zones(now, results):
    """Stop a room with a stuck vent from running the furnace without end.

    A room that calls for heat without a confirmed open vent must gain
    HOLD_MIN_GAIN per HOLD_CHECK_SECONDS of furnace time. If it does not, its call
    is ignored for HOLD_SECONDS and then tried again. The other rooms still heat."""
    burning = _hvac_mode() == "HEAT" and _st["hvac_on"] and _is_on(HEAT_SWITCH_ENTITY)
    for zn, r in results.items():
        hold = _st["heat_hold"].get(zn)
        if hold is not None and (now >= hold["until"] or r["temp"] < HOLD_MIN_TEMP):
            _st["heat_hold"].pop(zn, None)
            hold = None
            log.warning(f"keenect: {zn} hold ended, it may call for heat again")
            try:
                persistent_notification.dismiss(notification_id=f"keenect_hold_{zn}")
            except Exception:
                pass
        if hold is not None:
            _check_hold_recovery(zn, hold)
            if not hold["lifted"]:
                _st["stall"].pop(zn, None)
                if r["op"] == "HEATING":
                    r["op"] = "IDLE"
                continue
        if not burning or r["op"] != "HEATING" or r["temp"] < HOLD_MIN_TEMP or _zone_confirmed_open(zn):
            _st["stall"].pop(zn, None)
            continue
        stall = _st["stall"].get(zn)
        # A gap means keenect was not in control (bypass, disabled): start over.
        if stall is None or now - stall["seen"] > 120:
            _st["stall"][zn] = {"since": now, "temp": r["temp"], "seen": now}
            continue
        stall["seen"] = now
        if now - stall["since"] < HOLD_CHECK_SECONDS:
            continue
        gain = round(r["temp"] - stall["temp"], 1)
        if gain >= HOLD_MIN_GAIN:
            _st["stall"][zn] = {"since": now, "temp": r["temp"], "seen": now}
            continue
        _start_hold(zn, now, gain)
        r["op"] = "IDLE"


def _start_hold(zn, now, gain):
    # Contact or an obstruction (255) only comes back when the vent really recovers.
    # A vent that just did not move also looks fine once it is told to close, so
    # that one waits for the full hour.
    watch = []
    for vent_id in ZONES[zn]["vents"]:
        fault = _st["vent_fault"].get(vent_id)
        if fault is None:
            real = not _vent_in_contact(vent_id)
        else:
            real = fault["kind"] == "lost" or fault["text"].startswith("obstructed")
        if real:
            watch.append(vent_id)
    _st["stall"].pop(zn, None)
    _st["heat_hold"][zn] = {"until": now + HOLD_SECONDS, "watch": watch, "lifted": False, "final": False}
    until = dt_mod.datetime.fromtimestamp(now + HOLD_SECONDS).strftime("%H:%M")
    name = zn.replace("_", " ").title()
    log.error(f"keenect: HEAT HOLD {zn} until {until}: {gain:+.1f}°F in "
              f"{HOLD_CHECK_SECONDS // 60} min and no open vent")
    title = f"Heat paused: {name}"
    text = (f"{name} changed only {gain:+.1f}° in {HOLD_CHECK_SECONDS // 60} min of heating and its vent does not "
            f"report open. Heating for it is paused until {until}, then tried again. Power cycle the vent. "
            "The other rooms heat as usual.")
    try:
        persistent_notification.create(title=title, message=text, notification_id=f"keenect_hold_{zn}")
        service.call("notify", "mobile_app_itelephone", title=title, message=text,
                     data={"tag": f"keenect_hold_{zn}", "push": {"interruption-level": "time-sensitive"}})
    except Exception as e:
        log.warning(f"keenect: heat hold alert for {zn} not sent: {e}")


def _check_hold_recovery(zn, hold):
    """End the hold early once a lost or obstructed vent works again. Only once per
    hold: a vent that fails again right away would otherwise cycle the furnace."""
    working = any([_vent_in_contact(v) for v in hold["watch"]])
    if working and not hold["lifted"] and not hold["final"]:
        hold["lifted"] = True
        log.warning(f"keenect: {zn} vent works again, heat hold lifted")
    elif hold["lifted"] and not working:
        hold["lifted"] = False
        hold["final"] = True
        log.warning(f"keenect: {zn} vent failed again, heat hold back on")


def _open_vents_for_bypass(now):
    """Open every vent when bypass engages, so the backup thermostat does not
    heat into closed vents. Re-sent for a few minutes to vents that do not
    report open, then left alone so they can be moved by hand."""
    if _st["bypass_since"] is None:
        _st["bypass_since"] = now
        _st["vent_levels"] = {}
        _st["hvac_off_time"] = None
        _st["vents_closed_after_off"] = True
        log.warning("keenect: bypass active - opening all vents")
    if now - _st["bypass_since"] > BYPASS_OPEN_RETRY_SECONDS:
        return
    for zn, zone in ZONES.items():
        vtype = zone.get("vent_type", "light")
        for vent_id in zone["vents"]:
            if (not _vent_confirmed_open(vtype, vent_id) and not _vent_busy(vent_id)
                    and vent_id not in _st["vent_fault"]):
                _st["vent_levels"].pop(f"{zn}:{vent_id}", None)
        _set_vent(zn, 100, force=True)


def _verify_vents():
    """Check vents actually reached their target; clear cache to retry if not."""
    if not _enabled() or _bypass_active():
        return  # not in control: leave hand-moved vents alone
    for zn, zone in ZONES.items():
        vtype = zone.get("vent_type", "light")
        for vent_id in zone["vents"]:
            key = f"{zn}:{vent_id}"
            target = _st["vent_levels"].get(key)
            if target is None:
                continue
            try:
                if vtype == "light":
                    s = state.get(vent_id)
                    if target == 0 and s == "off":
                        continue  # correct
                    if target > 0 and s == "on":
                        bri = state.get(f"{vent_id}.brightness")
                        if bri is None:
                            attrs = state.getattr(vent_id)
                            bri = attrs.get("brightness", 0) if attrs else 0
                        bri = int(bri)
                        actual_pct = round(bri * 100 / 255) if bri else 0
                        if abs(actual_pct - target) <= 10:
                            continue  # close enough
                    # Mismatch - clear cache so next eval retries
                    log.warning(f"keenect: vent {vent_id} target={target} actual={s}, clearing cache to retry")
                    del _st["vent_levels"][key]
                    if target == 0 and s != "off":
                        log.warning(f"keenect: vent {vent_id} reconnected open during IDLE, forcing close")
                        _set_vent(zn, 0)
                elif vtype == "cover":
                    if _vent_busy(vent_id) or vent_id in _st["vent_fault"]:
                        continue  # being delivered or retried already
                    pos = _cover_position(vent_id)
                    if pos is not None and abs(pos - target) <= 10:
                        continue  # close enough
                    # Mismatch or unavailable - clear cache so next eval retries
                    log.warning(f"keenect: vent {vent_id} target={target} position={pos}, clearing cache to retry")
                    del _st["vent_levels"][key]
                    if target == 0 and pos is not None and pos > 10:
                        log.warning(f"keenect: vent {vent_id} open ({pos}%) during IDLE, forcing close")
                        _set_vent(zn, 0)
                elif vtype == "number":
                    # Servo (ESPHome number entity) — re-assert if diverged (catches ESP reboot reset)
                    s = state.get(vent_id)
                    if s in ("unavailable", "unknown", None):
                        continue  # don't crash on unavailable servo
                    try:
                        actual = float(s)
                    except (ValueError, TypeError):
                        continue
                    if abs(actual - target) > 2:  # tolerance: 2 degrees
                        log.warning(
                            f"keenect: servo {vent_id} target={target} actual={actual:.1f} "
                            f"(diverged >2°, clearing cache to re-send)"
                        )
                        del _st["vent_levels"][key]
                        _set_vent(zn, target)
            except Exception as e:
                log.debug(f"keenect: verify vent {vent_id}: {e}")


# ---------------------------------------------------------------------------
# Vent opening calculation
# ---------------------------------------------------------------------------
def _calc_opening(zone_name, zstate, temp, setpoint):
    """Vent opening: full max_vo while zone demands, fan_vo for FAN ONLY, 0 otherwise.
    No proportional taper — a demanding zone holds max until hysteresis threshold is met."""
    zone = ZONES[zone_name]
    if zstate == "HEATING":
        return zone["heat_max_vo"]
    elif zstate == "COOLING":
        return zone["cool_max_vo"]
    elif zstate == "FAN ONLY":
        return zone["fan_vo"]
    else:
        return 0


# ---------------------------------------------------------------------------
# Zone evaluation
# ---------------------------------------------------------------------------
def _get_climate_attr(entity_id, attr, default=None):
    """Read a climate entity attribute. Tries multiple pyscript access methods."""
    val = None
    try:
        # Method 1: pyscript direct attribute access
        val = state.get(f"{entity_id}.{attr}")
    except Exception:
        pass
    if val is None:
        try:
            # Method 2: getattr dict access (fallback for climate_template)
            attrs = state.getattr(entity_id)
            if attrs:
                val = attrs.get(attr)
        except Exception:
            pass
    if val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return val  # return string values (e.g. hvac_action) as-is


def _eval_zone(zone_name):
    """Compute new zone state. Returns dict with result, or None if temp unavailable.
    Pure computation — no vent side effects."""
    zone = ZONES[zone_name]
    tstat = zone["thermostat"]

    # Read raw sensor for precise temp (avoids climate_template temp_step rounding)
    temp = _zone_temp(zone)
    # Setpoints from climate entity attributes
    heat_sp = _get_climate_attr(tstat, "temperature")  # target temp (single-setpoint)
    cool_sp = _get_climate_attr(tstat, "target_temp_high")  # cool setpoint (heat_cool mode)
    target_low = _get_climate_attr(tstat, "target_temp_low")
    if target_low is not None:
        heat_sp = target_low
    if cool_sp is None and _hvac_mode() == "COOL":
        cool_sp = heat_sp
    # climate entity missing/unavailable (template_climate broke on two HA
    # upgrades): use the setpoint helpers behind it, then the zone default.
    defaults = ZONE_DEFAULTS.get(zone_name, {})
    if heat_sp is None:
        heat_sp = _float(f"input_number.{zone_name}_heat_setpoint", defaults.get("heat"))
    if cool_sp is None and _hvac_mode() == "COOL":
        cool_sp = _float(f"input_number.{zone_name}_cool_setpoint", defaults.get("cool"))

    if temp is None:
        return None

    heat_sp = float(heat_sp) if heat_sp is not None else None
    cool_sp = float(cool_sp) if cool_sp is not None else None

    # Away mode: override setpoints with away values (wider deadband)
    if _is_on(f"input_boolean.away_{zone_name}"):
        away_heat = _float("input_number.away_heat_setpoint", 55.0)
        away_cool = _float("input_number.away_cool_setpoint", 85.0)
        if heat_sp is not None:
            heat_sp = min(heat_sp, away_heat)
        if cool_sp is not None:
            cool_sp = max(cool_sp, away_cool)

    old = _st["zone_states"].get(zone_name, "IDLE")
    mode = _hvac_mode()
    hyst = _hysteresis()

    # Hysteresis: START past the setpoint, STOP at setpoint +/- hyst. The START
    # test used to be the climate entity's hvac_action, which is the same
    # comparison made in a template: it added nothing, and no heat was possible
    # without it (2.6.23).
    op = "IDLE"
    if mode == "HEAT" and heat_sp is not None:
        if old == "HEATING":
            op = "IDLE" if temp >= heat_sp + hyst else "HEATING"
        elif temp < heat_sp:
            op = "HEATING"
    elif mode == "COOL" and cool_sp is not None:
        if old == "COOLING":
            op = "IDLE" if temp <= cool_sp - hyst else "COOLING"
        elif temp > cool_sp:
            op = "COOLING"

    return {"op": op, "old": old, "temp": temp, "heat_sp": heat_sp, "cool_sp": cool_sp, "hyst": hyst}


def _apply_zone_vents(results):
    """Apply vent actions using complete zone state picture (order-independent).
    Called after all zones have been evaluated."""
    # _is_warming_up() first: it also tracks the supply/return sensors' health
    warming_up = _is_warming_up() and _is_on(VENT_WARMUP_ENTITY)
    for zone_name, r in results.items():
        op = r["op"]
        old = r["old"]
        temp = r["temp"]
        hyst = r["hyst"]

        # Update stored state
        _st["zone_states"][zone_name] = op

        if op in ("HEATING", "COOLING", "FAN ONLY"):
            # Use effective stop point as target so vent stays open through overshoot region
            if op == "HEATING":
                target = r["heat_sp"] + hyst
            elif op == "COOLING":
                target = r["cool_sp"] - hyst
            else:
                target = r["heat_sp"]
            opening = _calc_opening(zone_name, op, temp, target)
            # Optional, heat mode only: cap vents at minimum during warmup to avoid pushing
            # cold air through ducts before the heat exchanger is up to temp.
            # Cool mode does not need this: AC coil cools within seconds of compressor start.
            if warming_up and op == "HEATING":
                zone = ZONES[zone_name]
                if opening > zone["heat_min_vo"]:
                    opening = zone["heat_min_vo"]
            _set_vent(zone_name, opening)
        elif op == "IDLE" and old != "IDLE":
            # Zone just went idle — check others using the COMPLETE new state picture
            others_active = any([
                results[n]["op"] not in ("IDLE", "OFF", "")
                for n in results if n != zone_name
            ])
            if others_active and _st["vents_closed_after_off"] and not _st["stop_wanted"]:  # else it still blows
                log.info(f"keenect: {zone_name} idle, others active -> close vents")
                _close_zone(zone_name)
            else:
                log.info(f"keenect: {zone_name} idle (last zone), delayed closure")

        if op != old:
            log.info(
                f"keenect: {zone_name} {old}->{op} temp={temp} "
                f"hsp={r['heat_sp']} csp={r['cool_sp']} hyst={hyst}"
            )


def _all_idle():
    return all([s in ("IDLE", "OFF", "") for s in _st["zone_states"].values()])


# ---------------------------------------------------------------------------
# Cost tracking — Lennox G61MPV two-stage furnace
# ---------------------------------------------------------------------------
# Input BTU/h: high=88000, low=60000. Default to low fire (most common).
# Cost = input_BTU/h × hours / 100,000 BTU/therm × $/therm
FURNACE_BTU_DEFAULT = 82400  # G61MPV ~80% high fire average

def _track_cost():
    """Accumulate runtime and cost each eval cycle when HVAC is active."""
    now = time_mod.time()
    last = _st.get("last_cost_time")
    _st["last_cost_time"] = now
    if last is None:
        return  # first call after startup, no elapsed time to accumulate
    elapsed_h = (now - last) / 3600.0
    if elapsed_h <= 0 or elapsed_h > 0.1:  # sanity: skip if >6 min gap (restart)
        return
    if not _st["hvac_on"]:
        return
    mode = _hvac_mode()
    if mode == "HEAT":
        btu = _float("input_number.furnace_btu_input", FURNACE_BTU_DEFAULT)
        price = _float("input_number.gas_rate_per_therm", 1.00)
        cost = (btu * elapsed_h / 100000.0) * price
        _st["heat_runtime"] += elapsed_h
        _st["heat_cost"] += cost
    elif mode == "COOL":
        _st["cool_runtime"] += elapsed_h
    _update_cost_sensors()


def _update_cost_sensors():
    """Publish cost/runtime as HA sensors with total_increasing for utility_meter."""
    state.set("sensor.hvac_heat_runtime", round(_st["heat_runtime"], 4), {
        "unit_of_measurement": "h",
        "state_class": "total_increasing",
        "device_class": "duration",
        "icon": "mdi:fire",
        "friendly_name": "Heating Runtime",
    })
    state.set("sensor.hvac_heat_cost", round(_st["heat_cost"], 2), {
        "unit_of_measurement": "$",
        "state_class": "total_increasing",
        "icon": "mdi:currency-usd",
        "friendly_name": "Heating Cost",
    })
    state.set("sensor.hvac_cool_runtime", round(_st["cool_runtime"], 4), {
        "unit_of_measurement": "h",
        "state_class": "total_increasing",
        "device_class": "duration",
        "icon": "mdi:snowflake",
        "friendly_name": "Cooling Runtime",
    })


# ---------------------------------------------------------------------------
# ETA to target
# ---------------------------------------------------------------------------
def _median(values):
    v = sorted(values)
    n = len(v)
    if not n:
        return None
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2.0


def _save_eta_learned():
    """One line, under HA's 255-character limit: HEAT|ben:18,17/72,65|... (min / 0.01 F/h)"""
    parts = [str(_st["eta_mode"])]
    for zn, d in _st["eta_learned"].items():
        runs = ",".join([str(int(x)) for x in d["runs"]])
        rates = ",".join([str(int(round(x * 100))) for x in d["rates"]])
        parts.append(f"{zn}:{runs}/{rates}")
    text = "|".join(parts)
    if len(text) <= 250:
        state.set(ETA_STATE_ENTITY, text)


def _restore_eta_learned():
    try:
        state.persist(ETA_STATE_ENTITY, default_value="none")
        parts = str(state.get(ETA_STATE_ENTITY)).split("|")
        if parts[0] not in ("HEAT", "COOL"):
            return
        learned = {}
        for part in parts[1:]:
            zn, nums = part.split(":")
            runs, rates = nums.split("/")
            learned[zn] = {"runs": [int(x) for x in runs.split(",") if x],
                           "rates": [int(x) / 100.0 for x in rates.split(",") if x]}
        _st["eta_mode"] = parts[0]
        _st["eta_learned"] = learned
    except Exception as e:
        log.error(f"keenect: ETA history restore failed: {e}")


def _learn_zone_run(zone_name, op, temp, setpoint, mode, now):
    """Remember how long each full run took and how fast the room cooled between
    runs. Only periods seen from start to end with an unchanged setpoint count."""
    if mode != _st["eta_mode"]:
        _st["eta_mode"] = mode
        _st["eta_learned"] = {}
    tr = _st["eta_track"].get(zone_name)
    if tr is not None and tr["op"] == op:
        if tr["setpoint"] != setpoint:
            tr["setpoint"] = setpoint
            tr["clean"] = False
        if op == "IDLE" and tr["coast_t"] is None and now - tr["t"] >= ETA_COAST_MIN * 60:
            tr["coast_t"] = now
            tr["coast_temp"] = temp
        return tr
    if tr is not None and tr["clean"] and tr["setpoint"] == setpoint:
        minutes = (now - tr["t"]) / 60.0
        d = _st["eta_learned"].setdefault(zone_name, {"runs": [], "rates": []})
        if tr["op"] in ("HEATING", "COOLING") and op == "IDLE" and minutes >= 5:
            d["runs"] = (d["runs"] + [round(minutes)])[-ETA_KEEP:]
            _save_eta_learned()
        elif tr["op"] == "IDLE" and op in ("HEATING", "COOLING") and tr["coast_t"] is not None:
            hours = (now - tr["coast_t"]) / 3600.0
            if hours >= 0.25:
                rate = abs(tr["coast_temp"] - temp) / hours
                if rate >= 0.1:
                    d["rates"] = (d["rates"] + [round(rate, 2)])[-ETA_KEEP:]
                    _save_eta_learned()
    natural = setpoint is not None and (op == "IDLE" or abs(temp - setpoint) <= 0.4)
    tr = {"op": op, "t": now, "temp": temp, "setpoint": setpoint,
          "clean": tr is not None and natural and tr["setpoint"] == setpoint,
          "coast_t": None, "coast_temp": None}
    _st["eta_track"][zone_name] = tr
    return tr


def _typical_run_left(zone_name, tr, now):
    """(minutes left by the median of recent runs, are those runs alike)"""
    runs = sorted(_st["eta_learned"].get(zone_name, {}).get("runs", []))
    if len(runs) < ETA_MIN_RUNS or not tr["clean"]:
        return None, False
    med = _median(runs)
    spread = runs[(3 * len(runs)) // 4] - runs[len(runs) // 4]
    return med - (now - tr["t"]) / 60.0, spread <= max(4, 0.25 * med)


def _slope_per_min(points):
    """Least-squares slope of [(time, temp)] in F/min, None if there is too little"""
    if len(points) < 3:
        return None
    t0 = points[0][0]
    n = len(points)
    xs = [(pt[0] - t0) / 60.0 for pt in points]
    ys = [pt[1] for pt in points]
    sum_x = sum(xs)
    denom = n * sum([x * x for x in xs]) - sum_x * sum_x
    if abs(denom) <= 1e-9:
        return None
    return (n * sum([x * y for x, y in zip(xs, ys)]) - sum_x * sum(ys)) / denom


def _idle_drift(zone_name, op, temp, mode, now):
    """How fast an idle room moves towards its next cycle, F/h, measured from its
    turning point (it still warms for a while after a run). None = under 10 min of
    readings."""
    if op != "IDLE":
        _st["idle_temps"][zone_name] = []
        return None
    points = [pt for pt in _st["idle_temps"].get(zone_name, []) if pt[0] >= now - ETA_TREND_MIN * 60]
    points.append((now, temp))
    _st["idle_temps"][zone_name] = points
    if now - points[0][0] < 600:
        return None
    temps = [pt[1] for pt in points]
    turn = temps.index(min(temps) if mode == "COOL" else max(temps))
    if now - points[turn][0] < ETA_TREND_SETTLE_MIN * 60:
        return 0.0
    slope = _slope_per_min(points[turn:]) or 0.0
    return slope * 60 if mode == "COOL" else -slope * 60


def _rough_eta(minutes):
    for limit, label in ((20, "~15 min"), (45, "~30 min"), (90, "~1 h"), (150, "~2 h"), (210, "~3 h")):
        if minutes < limit:
            return label
    return "over 3 h"


def _update_eta_sensors(results):
    """Compute per-zone ETA-to-target from rolling in-memory temp buffer.
    Updates sensor.keenect_eta_{zone} for each zone in results.
    Uses recent run lengths and cooling rates (_learn_zone_run), else the
    least-squares slope over the last 10 min of temp readings.
    Pyscript sandbox: no generator expressions — list comprehensions only."""
    now = time_mod.time()
    history_window = 600  # 10 minutes
    hyst = _hysteresis()  # zones run to setpoint -/+ hyst (see _eval_zone)

    if "zone_temp_history" not in _st:
        _st["zone_temp_history"] = {}

    for zone_name, r in results.items():
        op = r["op"]
        temp = r["temp"]
        heat_sp = r["heat_sp"]
        cool_sp = r["cool_sp"]

        # Append current reading; trim to window (list comprehension)
        buf = _st["zone_temp_history"].get(zone_name, [])
        buf.append((now, temp))
        cutoff = now - history_window
        buf = [pt for pt in buf if pt[0] >= cutoff]
        _st["zone_temp_history"][zone_name] = buf

        sys_mode = _hvac_mode()
        track = _learn_zone_run(zone_name, op, temp, cool_sp if sys_mode == "COOL" else heat_sp, sys_mode, now)

        # Determine active setpoint and direction
        eta_state = "—"
        rate_f_per_min = None
        setpoint_used = None

        if op == "HEATING" and heat_sp is not None:
            setpoint_used = heat_sp
            # ETA targets the actual stop point (heat_sp + hyst), not the bare
            # setpoint — the zone keeps heating through the hysteresis band.
            gap = (heat_sp + hyst) - temp     # positive until it stops
        elif op == "COOLING" and cool_sp is not None:
            setpoint_used = cool_sp
            gap = temp - (cool_sp - hyst)     # positive until it stops
        else:
            gap = None

        slope = _slope_per_min(buf)
        if slope is not None:
            rate_f_per_min = round(slope, 4)

        # ETA to target (HEATING / COOLING zones)
        eta_min = None
        if gap is not None and gap > 0:
            toward = slope if op == "HEATING" else (-slope if slope is not None else None)
            by_slope = gap / toward if toward is not None and toward > 0.001 else None
            by_runs, alike = _typical_run_left(zone_name, track, now)
            if by_runs is not None and by_runs >= 1 and (alike or by_slope is None):
                eta_min = by_runs
            else:
                eta_min = by_slope
            if eta_min is None:
                eta_state = "calculating…"
            else:
                eta_state = ">120" if eta_min > 120 else str(max(1, round(eta_min)))

        # ETA to start (IDLE zones): how long until temp drifts to the demand threshold?
        eta_start_state = "—"
        eta_start_min = None
        setpoint_start = None
        drift = _idle_drift(zone_name, op, temp, sys_mode, now)
        if op == "IDLE" and sys_mode in ("HEAT", "COOL"):
            setpoint_start = heat_sp if sys_mode == "HEAT" else cool_sp
            if setpoint_start is not None:
                gap_start = temp - setpoint_start if sys_mode == "HEAT" else setpoint_start - temp
                rates = _st["eta_learned"].get(zone_name, {}).get("rates", [])
                # Right after a clean run the room still warms, but it will cool as usual
                coast = max(0, ETA_COAST_MIN - (now - track["t"]) / 60.0) if track["clean"] else 0
                known = len(rates) >= ETA_MIN_RUNS
                if gap_start <= 0:
                    eta_start_state = "—"
                elif known and coast > 0:
                    eta_start_min = gap_start / _median(rates) * 60 + coast
                elif drift is None:
                    eta_start_state = "calculating…"
                elif drift < ETA_TREND_MIN_F:
                    eta_start_state = "stable"
                else:
                    eta_start_min = gap_start / (_median(rates) if known else drift) * 60
                if eta_start_min is not None:
                    eta_start_state = _rough_eta(eta_start_min)

        display = zone_name.replace("_", " ").title()
        state.set(f"sensor.keenect_eta_{zone_name}", eta_state, {
            "friendly_name": f"{display} ETA to Target",
            "icon": "mdi:timer-outline",
            "unit_of_measurement": "min",
            "current_temp": temp,
            "setpoint": setpoint_used,
            "rate_f_per_min": rate_f_per_min,
            "zone": zone_name,
            "mode": op,
        })
        state.set(f"sensor.keenect_eta_start_{zone_name}", eta_start_state, {
            "friendly_name": f"{display} ETA to Start",
            "icon": "mdi:timer-sand",
            "eta_min": None if eta_start_min is None else round(eta_start_min),
            "current_temp": temp,
            "setpoint": setpoint_start,
            "rate_f_per_min": rate_f_per_min,
            "zone": zone_name,
            "mode": op,
        })


# ---------------------------------------------------------------------------
# Master evaluation
# ---------------------------------------------------------------------------
def _eval_followup():
    """Replay a debounced _eval_master() call once its debounce window clears.

    Spawned via task.create() from _eval_master()'s debounce-skip branch, so
    a setpoint edit (or any other trigger) that arrives while another eval is
    already inside its 2s debounce window still gets evaluated promptly,
    instead of being silently dropped until the next 15s periodic_eval tick
    (2.6.7's gap — measured live: 14.9s to COOLING instead of the intended
    <100ms).

    task.unique() collapses bursts: if several debounced calls happen close
    together (e.g. a slider drag emitting many input_number changes in a
    couple of seconds), each spawns its own _eval_followup() task, but the
    first line here cancels any still-pending earlier instance, so only the
    most-recently-spawned one survives to actually run. Net effect: N
    debounced calls in a burst -> exactly one follow-up eval, not N.

    The wait loop re-reads debounce_until each time it wakes, because a real
    (non-debounced) _eval_master() call can run and push debounce_until
    further out while this task is sleeping — waiting once on a stale value
    could call into an active debounce window and get silently dropped again.
    Once the loop exits, debounce_until is in the past, so the _eval_master()
    call below passes the gate the normal way — same re-entrancy guarantee,
    no concurrent execution.
    """
    task.unique("keenect_eval_followup")
    try:
        while True:
            wait = _st["debounce_until"] - time_mod.time()
            if wait <= 0:
                break
            task.sleep(wait + 0.05)
        _eval_master()
    except Exception as e:
        log.error(f"keenect: eval follow-up crashed: {e}")


def _enforce_away_setpoints():
    """Continuously reclamp setpoints for any zone in away mode.

    2.6.7-2.6.8 only forced away setpoints at startup (on_startup) and at the
    away on/off transition (on_away_change). In between, nothing stopped a
    manual setpoint change from sticking for the rest of the away period —
    confirmed live 2026-07-31: away_gene held setpoint=79 for 17 minutes
    (should have been 78) until an unrelated pyscript.reload happened to run
    on_startup's one-shot check. Away mode is meant to be authoritative, so
    this now runs every _eval_master() pass (called right after the debounce
    gate below, before any zone is evaluated) and reasserts the away value
    the same way on_startup already does, just on every pass instead of once.

    Per-setpoint equality check (not a combined heat+cool check like
    on_startup's) so a zone that's already correct stays silent — no write,
    no log line — every 15s in steady state, per the "only act on a real
    difference" requirement.

    Feedback-loop note: writing input_number.<zone>_{heat,cool}_setpoint
    fires on_setpoint_change, which calls _eval_master() immediately. That
    re-entrant call always lands inside the debounce window this function's
    caller just opened (debounce_until = now + 2, set before this function
    runs), so it can't recurse into this function again — it just spawns
    _eval_followup() (task.unique-collapsed, so a burst still yields exactly
    one follow-up). By the time that follow-up eval runs, the write already
    landed, so this function finds the setpoint already correct and no-ops.
    Self-terminating, no new locking needed.

    Attribution (FIX A, 2.6.10): this function does NOT touch
    setpoint_user_pending — 2.6.9 stashed "Away" there right before each
    write, reusing the same per-zone slot on_climate_set_temperature uses for
    real users, and that was racy: on_setpoint_change calls _eval_master()
    (which runs this function) BEFORE resolving its own attribution, so a
    real user's stash could be clobbered by this function's "Away" stash
    before the user's own on_setpoint_change call ever read it — confirmed
    live 2026-07-31 17:21 as an inverted mislog (manual change logged "Away",
    the reclamp that corrected it logged "System"). Attribution is now
    resolved entirely in on_setpoint_change() instead: a still-"System"
    result gets relabeled "Away" there when the zone is in away mode and the
    new value exactly equals the away setpoint — deterministic, independent
    of write ordering. See that function's docstring for the full mechanism.
    """
    away_heat = _float("input_number.away_heat_setpoint", 55.0)
    away_cool = _float("input_number.away_cool_setpoint", 85.0)
    for zn in ZONES:
        if not _is_on(f"input_boolean.away_{zn}"):
            continue
        heat_key = f"input_number.{zn}_heat_setpoint"
        cool_key = f"input_number.{zn}_cool_setpoint"
        cur_heat = _float(heat_key)
        cur_cool = _float(cool_key)
        if cur_heat is not None and cur_heat != away_heat:
            input_number.set_value(entity_id=heat_key, value=away_heat)
            log.info(f"keenect: {zn} away reclamp - heat {cur_heat} -> {away_heat}")
        if cur_cool is not None and cur_cool != away_cool:
            input_number.set_value(entity_id=cool_key, value=away_cool)
            log.info(f"keenect: {zn} away reclamp - cool {cur_cool} -> {away_cool}")


def _eval_master():
    """Run one evaluation and record that it completed. keenect_heartbeat stops
    reporting healthy when no evaluation completes for EVAL_STALE_SECONDS."""
    if _eval_master_pass():
        _st["last_eval_ok"] = time_mod.time()


def _crash_retry_due(now):
    """In bypass after crashed evals: True when it is time to try control again.
    That resumes the heartbeat, which ends the bypass. If evals still crash, the
    heartbeat stops again and the next wait is twice as long."""
    if _st["crash_retry_at"] is None:
        _st["crash_retry_at"] = now + _st["crash_retry_wait"]
        return False
    if now < _st["crash_retry_at"]:
        return False
    log.warning("keenect: evaluations crashed before this bypass - trying control again")
    _st["crash_retry_at"] = None
    _st["crash_retry_wait"] = min(_st["crash_retry_wait"] * 2, CRASH_RETRY_MAX)
    _st["eval_crash_count"] = 0
    return True


def _eval_master_pass():
    """One evaluation. Returns True if it completed, False if it was debounced
    or proves nothing about health; a crash propagates to the caller."""
    if _bypass_active():
        if _st.get("hvac_on"):
            log.warning("keenect: ESP32 bypass active — ceding control, clearing COOLING/HEATING state")
            _st["hvac_on"] = False
            _st["main_state"] = "IDLE"
            _st["warmup_start"] = None
        _open_vents_for_bypass(time_mod.time())
        _update_status()
        _save_if_changed()
        # If evals were crashing before bypass, this early return does not show
        # they work again. Reporting healthy would end the bypass and put the
        # broken loop back in charge, over and over. So retry only now and then.
        return _st["eval_crash_count"] < 3 or _crash_retry_due(time_mod.time())

    if _st["bypass_since"] is not None:
        # Bypass ended: close the vents after the usual blower spin-down delay.
        _st["bypass_since"] = None
        log.warning("keenect: bypass ended - resuming vent control")
        # The backup thermostat may have run until now: guard the next start.
        _st["last_hvac_off_time"] = time_mod.time()
        _st["hvac_off_time"] = time_mod.time()
        _st["vents_closed_after_off"] = False

    if not _enabled():
        if _st["hvac_on"]:
            # The shutoff on disable failed (ESP32 offline): keep trying.
            _hvac_turn_off(emergency=True)
        _update_status()
        return True

    now = time_mod.time()
    if now < _st["debounce_until"]:
        # FIX (2.6.8): a debounced call is not simply lost — spawn a
        # follow-up that replays _eval_master() once the window clears.
        # See _eval_followup() docstring.
        task.create(_eval_followup)
        return False
    _st["debounce_until"] = now + 2

    # FIX (2.6.9): reclamp any away-mode zone's setpoints before evaluating
    # demand, so this pass's Pass-1 math and the displayed setpoint agree.
    # See _enforce_away_setpoints() docstring for the feedback-loop analysis.
    _enforce_away_setpoints()

    # Pass 1: compute new zone states (no vent side effects)
    results = {}
    none_zones = []
    for zn in ZONES:
        try:
            r = _eval_zone(zn)
        except Exception as e:
            # One bad zone must not stop the others: treat it as a dead sensor.
            log.error(f"keenect: evaluating {zn} failed: {e}")
            r = None
        if r is not None:
            results[zn] = r
            # Sensor OK — reset failure counter
            _st["sensor_fail_count"][zn] = 0
        else:
            none_zones.append(zn)
            fc = _st["sensor_fail_count"].get(zn, 0) + 1
            if (_st["zone_states"].get(zn) in ("HEATING", "COOLING") and _st["temp_gap_since"] is not None
                    and now - _st["temp_gap_since"] < TEMP_GAP_SECONDS):
                fc = min(fc, SENSOR_FAIL_NEUTRAL - 1)  # still waiting for it, see below
            _st["sensor_fail_count"][zn] = fc
            if fc == SENSOR_FAIL_ALERT:
                log.warning(f"keenect: sensor failure alert - {zn} returned None {fc} times")
                try:
                    persistent_notification.create(
                        title=f"Keenect: Sensor Failure ({zn})",
                        message=f"Temperature sensor for zone '{zn}' has returned None "
                                f"{fc} consecutive times (~{fc * 15}s). Check sensor.",
                        notification_id=f"keenect_sensor_fail_{zn}",
                    )
                except Exception:
                    pass
            if fc >= SENSOR_FAIL_NEUTRAL:
                _st["zone_states"][zn] = "IDLE"  # else it shows, and counts as, heating
            others = [z for z, st in _st["zone_states"].items() if z != zn and st in ("HEATING", "COOLING")]
            # Not during the blower delay, and not while the furnace runs only for this room.
            if fc >= SENSOR_FAIL_NEUTRAL and _st["vents_closed_after_off"] and (others or not _st["hvac_on"]):
                zone = ZONES[zn]
                fan_vo = zone.get("fan_vo", 30)
                log.warning(f"keenect: sensor dead - {zn} None {fc}x, moving vent to neutral ({fan_vo})")
                _set_vent(zn, fan_vo)
                _st["sensor_fail_parked"] = True

    # The furnace runs for a room whose temperature is missing right now. Usually one
    # MQTT hiccup: go on as before for a moment, then count the room as not calling.
    calling = [z for z, r in results.items() if r["op"] in ("HEATING", "COOLING")]
    # Not a sensor known to be silent or frozen: that one has waited long enough.
    lost_callers = [] if _gw1000_frozen() else [
        z for z in none_zones if _st["zone_states"].get(z) in ("HEATING", "COOLING")
        and not _sensor_silent(str(ZONES[z].get("temp_sensor", "")))]
    if (_st["hvac_on"] and lost_callers and not calling and not _st["stop_wanted"]
            and _st["main_state"] == {"HEAT": "HEATING", "COOL": "COOLING"}.get(_hvac_mode())):
        if _st["temp_gap_since"] is None:
            _st["temp_gap_since"] = now
            log.warning(f"keenect: no temperature from {lost_callers}, furnace stays on for up to {TEMP_GAP_SECONDS}s")
        if now - _st["temp_gap_since"] < TEMP_GAP_SECONDS:
            _track_cost()
            _update_status()
            _save_if_changed()
            return True
    else:
        _st["temp_gap_since"] = None

    # Emergency: ALL zones returning None while HVAC is on
    if len(none_zones) == len(ZONES) and _st.get("hvac_on"):
        _st["all_none_count"] = _st.get("all_none_count", 0) + 1
        log.error("keenect: EMERGENCY - ALL zone sensors None while HVAC on, forcing off")
        _hvac_turn_off(emergency=True)  # if it fails, the next evaluation tries again
        if _st["all_none_count"] == 1:
            try:
                persistent_notification.create(
                    title="Keenect: EMERGENCY SHUTOFF",
                    message="No zone temperature sensor has a reading. HVAC has been "
                            "force-shut-off. Check sensor connectivity immediately.",
                    notification_id="keenect_emergency_shutoff",
                )
            except Exception:
                pass
        _save_if_changed()
        return True
    else:
        # At least one zone healthy — reset the debounce counter
        if _st.get("all_none_count", 0) > 0:
            _st["all_none_count"] = 0
        # L7: clear sensor_fail_parked once ALL sensors are healthy so it cannot
        # cause a spurious circulation-vent close after sensors recover.
        if not none_zones and _st.get("sensor_fail_parked"):
            _st["sensor_fail_parked"] = False
            log.info("keenect: all sensors healthy, clearing sensor_fail_parked flag")

    try:
        _hold_stuck_zones(now, results)
    except Exception as e:
        log.error(f"keenect: heat hold check crashed: {e}")  # heating goes on without it

    # The relays, once HA sees them again: nothing may run that keenect did not start.
    if not _st["hvac_on"]:
        if _relay_state("heat") == "on":
            _hvac_push(3)
        if _relay_state("cool") == "on":
            _hvac_push(5)

    # Mode changed and the shutoff did not work, or a reload missed the change: again,
    # and before the vents move for the new mode.
    wrong = {"HEAT": "COOLING", "COOL": "HEATING"}.get(_hvac_mode())
    if _st["hvac_on"] and _st["main_state"] == wrong:
        _hvac_turn_off(emergency=True)

    # Pass 2: apply vent actions with complete picture (order-independent)
    _apply_zone_vents(results)
    try:
        _update_eta_sensors(results)
    except Exception as e:
        log.error(f"keenect: ETA update crashed: {e}")  # display only: control goes on

    # Zones parked at fan position for a dead sensor. Closing them below would
    # only make the next eval open them again, every 15s (2.6.25).
    parked = [z for z in none_zones if _st["sensor_fail_count"].get(z, 0) >= SENSOR_FAIL_NEUTRAL]

    demanding = sum([1 for r in results.values() if r["op"] in ("HEATING", "COOLING")])
    mode = _hvac_mode()

    # Stale-vent sweep: during active HVAC with at least one demanding zone, close any
    # idle zone whose vent is still open.  _apply_zone_vents only fires the idle-close
    # path on transition (old != "IDLE"), so zones that were already IDLE when HVAC
    # activated are never closed there.  This sweep is idempotent — _close_zone is a
    # no-op when the vent is already 0.
    if _st["hvac_on"] and demanding > 0 and not _st["airflow_relief"] and not _st["stop_wanted"]:
        # vent_levels keys are "zone:vent_id", so match by zone prefix (a bare
        # zone-name .get() always missed — the sweep was a silent no-op).
        stale = [z for z, zst in _st["zone_states"].items()
                 if zst in ("IDLE", "OFF", "") and z not in parked
                 and len([1 for k, v in _st["vent_levels"].items()
                          if k.startswith(z + ":") and v > 0]) > 0]
        if stale:
            log.info(f"keenect: stale-vent sweep - closing idle zones with open vents: {stale}")
            for z in stale:
                _close_zone(z)

    if demanding > 0:
        if mode == "OFF":
            log.info(f"keenect: {demanding} zones demanding but mode OFF")
            return True
        if _st["recirc_active"]:
            _stop_recirc("Zone demand")
        if _st["main_state"] != wrong:
            _st["stop_wanted"] = False
        if (_st["hvac_on"] and _st["main_state"] == "COOLING"
                and _relay_last("cool") == "off" and _cool_locked_out()):
            log.warning("keenect: the ESP32 stopped the AC and it is too cold outside now - ending the run")
            _hvac_turn_off(emergency=True)
        if _st["hvac_on"] and _st["main_state"] == "IDLE":
            log.warning("keenect: unfinished HVAC start found, starting again")
            _st["hvac_on"] = False
        if not _st["hvac_on"]:
            log.info(f"keenect: activating HVAC for {demanding} zones")
            _hvac_turn_on()
    else:
        if _st["hvac_on"] and not _st["recirc_active"]:
            log.info("keenect: all idle, shutting HVAC off")
            _hvac_turn_off()
        elif (not _st["hvac_on"] and not _st["recirc_active"] and not _circ_enabled()
              and _st["vents_closed_after_off"]):
            # Idle reconciliation: if HVAC is off and no circ/recirc, ensure vents are
            # closed. This self-heals states where vents were left open by sensor-failure
            # neutral positioning (SENSOR_FAIL_NEUTRAL) after sensors recovered.
            # FIX (2.6.11): skip while the post-off delayed closure is pending
            # (vents_closed_after_off False) — this branch used to fire on the very
            # next tick after _hvac_turn_off() and close vents 2-28s after heat-off,
            # mid blower spin-down, defeating vent_closure_delay. The timer
            # (_check_vent_closure_timer) and the 600s stale guard in
            # _check_consistency still close them.
            open_vents = [k for k, v in _st["vent_levels"].items() if v > 0]
            # 2.6.16: also physically-open cover vents keenect never commanded
            open_vents += _uncached_open_covers()
            to_close = [z for z in ZONES if z not in parked
                        and any([k.startswith(z + ":") for k in open_vents])]
            if to_close:
                log.info(f"keenect: idle reconciliation - closing vents left open: {open_vents}")
                for z in to_close:
                    _close_zone(z)
                _st["vents_closed_after_off"] = True
        elif (not _st["hvac_on"] and not _st["recirc_active"]
              and _st.get("sensor_fail_parked") and not none_zones):
            # Sensor-fail recovery: vents were parked at fan_vo due to sensor failure.
            # Sensors are now healthy (none_zones empty). Close vents and clear the flag,
            # bypassing the _circ_enabled() gate — circ will reopen them if needed, but
            # we must not leave parked vents stranded just because circ is enabled.
            open_vents = [k for k, v in _st["vent_levels"].items() if v > 0]
            log.info(f"keenect: sensor-fail recovery - sensors healthy, closing parked vents: {open_vents}")
            _close_all_vents()
            _st["sensor_fail_parked"] = False
            _st["vents_closed_after_off"] = True
        elif (not _st["hvac_on"] and not _st["recirc_active"] and _circ_enabled()
              and _relays_confirmed_off()):
            # Circ reconciliation: ensure non-excluded zones are at fan_vo, excluded at 0,
            # while circulation is active and the system is idle. Self-heals the case where
            # circ was enabled during an HVAC run (deferred) and HVAC then ended.
            # _relays_confirmed_off() (not just hvac_on) gates this: right after a HA
            # restart hvac_on can be False merely because the ESPHome switches hadn't
            # reported in yet when startup reconciled it (see on_startup), not because
            # the relay is actually off. This elif runs every 15s via periodic_eval, so
            # once the switches report a definite "off" the very next pass opens
            # circulation normally — no separate re-check mechanism needed.
            for zn, zone in ZONES.items():
                if _zone_circ_excluded(zn):
                    _set_vent(zn, 0)
                else:
                    _set_vent(zn, zone.get("fan_vo", 30))

    _airflow_guard(now, [zn for zn, r in results.items() if r["op"] in ("HEATING", "COOLING")])

    # Check delayed vent closure timer
    _check_vent_closure_timer(now)

    _track_cost()
    _update_status()
    _save_if_changed()
    _st["eval_crash_count"] = 0
    _st["crash_retry_at"] = None
    _st["crash_retry_wait"] = CRASH_RETRY_SECONDS
    return True


def _check_vent_closure_timer(now):
    """Close vents after HVAC off delay has elapsed."""
    if _st["vents_closed_after_off"]:
        return
    if _st["hvac_off_time"] is None:
        return
    if _st["hvac_on"]:
        # HVAC came back on - cancel closure
        _st["hvac_off_time"] = None
        _st["vents_closed_after_off"] = True
        return

    elapsed = now - _st["hvac_off_time"]
    delay = _vent_delay()
    if elapsed >= delay:
        if not _relays_confirmed_off():
            return  # it may still run; _check_consistency closes them after 10 min
        # Circulation keeps its vents open.
        zones = [] if _st["recirc_active"] or _circ_enabled() else list(ZONES)
        if zones:
            log.info(f"keenect: closing all vents ({elapsed:.0f}s since HVAC off)")
        for zn in zones:
            # Not a room that calls (its start waits for the off time) or that the next eval parks.
            if (_st["zone_states"].get(zn) not in ("HEATING", "COOLING")
                    and _st["sensor_fail_count"].get(zn, 0) < SENSOR_FAIL_NEUTRAL):
                _close_zone(zn)
        _st["vents_closed_after_off"] = True
        _st["hvac_off_time"] = None


# ---------------------------------------------------------------------------
# Recirculation
# ---------------------------------------------------------------------------
def _check_recirc():
    if not _recirc_enabled() or not _enabled():
        if _st["recirc_active"]:
            _stop_recirc("Disabled")
        _st["last_all_idle"] = None
        return

    if _peak_lockout():
        # Never start (or continue) smart recirculation during an on-peak
        # window. Zone demand always wins over this — _stop_recirc only
        # touches the fan/vents, it never gates heat/cool.
        if _st["recirc_active"]:
            _stop_recirc("On-peak lockout")
        _st["last_all_idle"] = None
        return

    now = time_mod.time()
    delay_s = _recirc_delay_min() * 60

    if _all_idle() and not _st["hvac_on"]:
        if _st["last_all_idle"] is None:
            _st["last_all_idle"] = now
            log.info(f"keenect: recirc timer started ({_recirc_delay_min()}m)")
        elif (now - _st["last_all_idle"]) >= delay_s and not _st["recirc_active"]:
            _start_recirc()
    else:
        if _st["recirc_active"]:
            _stop_recirc("Zone demand")
        _st["last_all_idle"] = None


def _start_recirc():
    log.info("keenect: starting recirculation")
    _st["recirc_active"] = True
    for zn, zone in ZONES.items():
        if not _zone_circ_excluded(zn):
            _set_vent(zn, zone.get("fan_vo", 30))
    _hvac_push(6)  # fanOn


def _stop_recirc(reason=""):
    log.info(f"keenect: stopping recirculation ({reason})")
    _st["recirc_active"] = False
    _st["last_all_idle"] = None
    if not _circ_enabled():
        _hvac_push(7)  # fanOff
    if not _st["vents_closed_after_off"]:
        return  # heat or AC just ended: the closure timer does it
    for zn in ZONES:
        if _st["zone_states"].get(zn, "IDLE") == "IDLE":
            _close_zone(zn)


# ---------------------------------------------------------------------------
# Consistency check
# ---------------------------------------------------------------------------
def _check_consistency():
    if not _enabled() or _bypass_active():
        return
    if _all_idle() and _st["hvac_on"] and not _st["recirc_active"]:
        log.warning("keenect: consistency - all idle but HVAC on, forcing off")
        _hvac_turn_off()
        _save_if_changed()
    # Guard against stale hvac_off_time (e.g., from restored state with old timestamp)
    if _st["hvac_off_time"] is not None and not _st["vents_closed_after_off"]:
        age = time_mod.time() - _st["hvac_off_time"]
        if age > 600:  # 10 minutes - way past any reasonable delay
            log.warning(f"keenect: consistency - stale hvac_off_time ({age:.0f}s), closing vents")
            if not _st["recirc_active"] and not _circ_enabled():
                _close_all_vents()
            _st["vents_closed_after_off"] = True
            _st["hvac_off_time"] = None
            _save_if_changed()


# ---------------------------------------------------------------------------
# Status entity updates
# ---------------------------------------------------------------------------
def _update_status():
    """Publish current state as HA sensor entities for dashboard visibility."""
    # Main status
    if _st["recirc_active"]:
        status = "RECIRC"
    elif _circ_enabled() and not _st["hvac_on"]:
        status = "CIRCULATING"
    else:
        status = _st["main_state"]
    ot = _outdoor_temp()
    lockout_temp = _lockout_temp()
    try:
        state.set("sensor.keenect_status", status, {
            "friendly_name": "Keenect Status",
            "icon": "mdi:hvac",
            "hvac_on": _st["hvac_on"],
            "recirc_active": _st["recirc_active"],
            "circulating": _circ_enabled(),
            "outdoor_temp": ot,
            "cool_lockout": _cool_locked_out(),
            "warmup_sensor_available": _st.get("_warmup_sensors_ok", True),
            "airflow_relief": _st["airflow_relief"],
            # zone -> end time (epoch); read by hvac_heat_alerts.yaml
            "heat_hold": {z: int(h["until"]) for z, h in _st["heat_hold"].items() if not h["lifted"]},
            "heartbeat_held": _st["heartbeat_held"],
        })
    except Exception as e:
        log.warning(f"keenect: status update failed: {e}")
        return

    # Per-zone vent levels
    for zn, zone in ZONES.items():
        zstate = _st["zone_states"].get(zn, "IDLE")
        vtype = zone.get("vent_type", "light")
        level = 0
        for vent_id in zone["vents"]:
            if vtype == "light":
                # Read actual brightness from light entity (0-255 scale)
                try:
                    s = state.get(vent_id)
                    if s == "on":
                        bri = state.get(f"{vent_id}.brightness")
                        if bri is None:
                            attrs = state.getattr(vent_id)
                            bri = attrs.get("brightness", 0) if attrs else 0
                        pct = round(int(bri) * 100 / 255) if bri else 0
                        level = max(level, pct)
                except Exception:
                    level = max(level, 0)
            elif vtype == "cover":
                try:
                    pos = _cover_position(vent_id)
                    level = max(level, pos or 0)
                except Exception:
                    level = max(level, 0)
            elif vtype == "number":
                # ESPHome number entity - read actual state, map 0-45° to 0-100%
                try:
                    val = _float(vent_id, 0)
                    max_angle = zone.get("heat_max_vo", 45)
                    pct = round(val * 100 / max_angle) if max_angle > 0 else 0
                    level = max(level, min(100, pct))
                except Exception:
                    key = f"{zn}:{vent_id}"
                    raw = _st["vent_levels"].get(key, 0)
                    max_angle = zone.get("heat_max_vo", 45)
                    pct = round(raw * 100 / max_angle) if max_angle > 0 else 0
                    level = max(level, min(100, pct))

        name = f"Keenect {zn.replace('_', ' ').title()} Vent"
        unit = "%"
        icon = "mdi:air-filter"

        state.set(f"sensor.keenect_vent_{zn}", level, {
            "friendly_name": name,
            "unit_of_measurement": unit,
            "icon": icon,
            "zone_state": zstate,
        })


# ---------------------------------------------------------------------------
# Vent health check
# ---------------------------------------------------------------------------
def _round_health_value(sensor_id, raw_value):
    """Round a health-sensor reading for compact storage and change-detection.
    Pressure: 3 decimals. ZHA Keens report ~14.24-14.27 in steps of ~0.0145
    (2.6.21). The old integer rounding was written for Hubitat's ~98000 Pa
    readings and turned every ZHA reading into 14, so pressure never
    "changed" and a room whose temperature held within 0.1°F for 30 min was
    flagged stale (false "mbr_1 stale 1330m", 2026-12-04).
    Temperature: one decimal."""
    if sensor_id.endswith("_pressure"):
        return round(raw_value, 3)
    return round(raw_value, 1)


def _sensor_liveness_age(sensor_id, raw_value, now_ts):
    """Track (rounded_value, wallclock_when_last_changed) per sensor in
    _st["sensor_liveness"] (persisted — see _save_vent_health_state /
    _restore_vent_health_state). Returns seconds since the value last
    actually changed — 0.0 the first time a sensor is seen or whenever it
    changes.

    This replaces trusting the entity's `last_updated` attribute, which the
    Hubitat integration re-stamps to "now" on every HA restart even when the
    underlying value is a cached, days-stale reading (confirmed 2026-07-31:
    sensor.keen_mbr_2_pressure showed last_updated=17:51:47Z carrying the
    identical 07-27 value 97570.5, with no recorder history row since
    07-27 — a 4-day-old fault reported as "stale 38m"). Tracking VALUE
    CHANGE is immune to that: a restart re-stamping an unchanged value does
    not reset the age. This is sound specifically because both pressure and
    temperature drift continuously on a live sensor (verified: pressure
    ~10min cadence, temperature ~5min) — a value that truly never changes
    is itself the correct signal of a dead sensor, not a false positive.
    """
    rounded = _round_health_value(sensor_id, raw_value)
    liveness = _st.setdefault("sensor_liveness", {})
    entry = liveness.get(sensor_id)
    if entry is None or entry[0] != rounded:
        liveness[sensor_id] = (rounded, now_ts)
        return 0.0
    return now_ts - entry[1]


def _save_vent_health_state():
    """Persist per-sensor liveness to a dedicated input_text (VENT_HEALTH_ENTITY),
    kept separate from STATE_ENTITY which has almost no headroom left (233/255
    chars observed live). Compact "<code>:<value>:<ts>" triples, semicolon-
    delimited, truncated from the end if over the 255-char hard cap — losing
    the least-recently-updated entries is an acceptable degrade (they just
    re-learn freshness from the next couple of live readings)."""
    liveness = _st.get("sensor_liveness", {})
    parts = []
    for sensor_id, (val, ts) in liveness.items():
        code = _HEALTH_SENSOR_CODE.get(sensor_id)
        if not code:
            continue
        parts.append(f"{code}:{val}:{int(ts)}")
    val_str = ";".join(parts)
    while len(val_str) > 255 and ";" in val_str:
        val_str = val_str[:val_str.rfind(";")]
    try:
        input_text.set_value(entity_id=VENT_HEALTH_ENTITY, value=val_str if val_str else " ")
    except Exception as e:
        # Debug, not error/warning: this input_text helper must be created via
        # the HA WS API before it exists (see VENT_HEALTH_ENTITY comment) —
        # until then this is expected to fail every call.
        log.debug(f"keenect: failed to save vent health state (helper may not exist yet): {e}")


def _restore_vent_health_state():
    """Restore per-sensor liveness tracking after a restart (survives pyscript
    reload too, since it's read fresh from the input_text each time)."""
    try:
        raw = state.get(VENT_HEALTH_ENTITY)
        if raw in (None, "", " ", "unknown", "unavailable"):
            return
        liveness = {}
        for part in raw.split(";"):
            fields = part.split(":")
            if len(fields) != 3:
                continue
            code, val, ts = fields
            sensor_id = _HEALTH_CODE_SENSOR.get(code)
            if not sensor_id:
                continue
            try:
                liveness[sensor_id] = (float(val), float(ts))
            except ValueError:
                continue
        if liveness:
            _st["sensor_liveness"] = liveness
            log.info(f"keenect: restored vent-health liveness for {len(liveness)} sensors")
    except Exception as e:
        log.warning(f"keenect: failed to restore vent health state: {e}")


def _save_saved_setpoints_state():
    """Persist _st["saved_setpoints"] (FIX B, 2.6.10) — pre-away setpoints,
    only present for zones currently in away mode — to a dedicated input_text
    (SAVED_SETPOINTS_ENTITY), mirroring _save_vent_health_state()'s pattern:
    compact "<code>:<heat>:<cool>" triples, semicolon-delimited. Unlike the
    vent-health/setpoint-log helpers this never grows unbounded (at most one
    entry per zone, max 4 zones) — worst case is ~4x9=36 chars plus 3
    separators, nowhere near the 255-char cap, so no truncation logic is
    needed. Called only when saved_setpoints actually changes (away on/off in
    on_away_change, and the startup away-reconcile block), not on a timer —
    so the persisted value stays stable in steady state, same as the
    in-memory dict."""
    saved = _st.get("saved_setpoints", {})
    parts = []
    for zn, vals in saved.items():
        code = _ZONE_TO_CODE.get(zn.replace("_", " ").title())
        if not code:
            continue
        heat = vals.get("heat")
        cool = vals.get("cool")
        if heat is None or cool is None:
            continue
        parts.append(f"{code}:{int(heat)}:{int(cool)}")
    val_str = ";".join(parts)
    try:
        input_text.set_value(entity_id=SAVED_SETPOINTS_ENTITY, value=val_str if val_str else " ")
    except Exception as e:
        # Debug, not error/warning: this input_text helper must be created via
        # the HA WS API before it exists (see SAVED_SETPOINTS_ENTITY comment)
        # — until then this is expected to fail every call, same degrade as
        # _save_vent_health_state().
        log.debug(f"keenect: failed to save saved-setpoints state (helper may not exist yet): {e}")


def _restore_saved_setpoints_state():
    """Restore _st["saved_setpoints"] after a restart (FIX B, 2.6.10).

    A zone still away gets its entry back in memory; on_away_change() applies
    it when away ends. An entry of a zone that is no longer away was never
    applied: away ended while the script was not running, so it is applied here
    (2.8.9), but only to a setpoint that still has the away value. Entries of
    zones that no longer exist are dropped."""
    try:
        raw = state.get(SAVED_SETPOINTS_ENTITY)
        if raw in (None, "", " ", "unknown", "unavailable"):
            return
        restored, ended = {}, {}
        for part in raw.split(";"):
            fields = part.split(":")
            if len(fields) != 3:
                continue
            code, heat, cool = fields
            display = _CODE_TO_ZONE.get(code)
            if not display:
                continue
            zn = display.lower().replace(" ", "_")
            if zn not in ZONES:
                log.debug(f"keenect: dropping restored saved_setpoints for unknown zone code {code!r}")
                continue
            try:
                vals = {"heat": float(heat), "cool": float(cool)}
            except ValueError:
                continue
            if state.get(f"input_boolean.away_{zn}") == "off":
                ended[zn] = vals
            else:
                restored[zn] = vals
        if restored:
            _st["saved_setpoints"] = restored
            log.info(f"keenect: restored saved_setpoints for {len(restored)} away zone(s)")
        away = {"heat": _float("input_number.away_heat_setpoint", 55.0),
                "cool": _float("input_number.away_cool_setpoint", 85.0)}
        for zn, vals in ended.items():
            for kind in ("heat", "cool"):
                key = f"input_number.{zn}_{kind}_setpoint"
                if _float(key) == away[kind]:
                    _st["setpoint_user_pending"][zn] = ("Away off", time_mod.time())
                    input_number.set_value(entity_id=key, value=vals[kind])
                    log.warning(f"keenect: {zn} away ended without the script - {kind} setpoint back to {vals[kind]}")
        if ended:
            _save_saved_setpoints_state()
    except Exception as e:
        log.warning(f"keenect: failed to restore saved_setpoints state: {e}")


def _check_vent_health():
    """Detect stale Keen vents and re-send last commanded position.

    A vent is healthy if EITHER its pressure or its temperature sensor has
    changed recently (see _sensor_liveness_age) — first_floor's servo has no
    health_sensors/health_sensors_temp and is exempt, same as before."""
    if not _enabled():
        return

    now_ts = time_mod.time()
    stale_vents = []  # (zone, vent_id, worst_sensor_id, reason)

    for zn, zone in ZONES.items():
        pressure_sensors = zone.get("health_sensors", [])
        temp_sensors = zone.get("health_sensors_temp", [])
        if not pressure_sensors and not temp_sensors:
            continue

        n = max(len(pressure_sensors), len(temp_sensors))
        for i in range(n):
            vent_id = zone["vents"][min(i, len(zone["vents"]) - 1)]
            p_sensor = pressure_sensors[i] if i < len(pressure_sensors) else None
            t_sensor = temp_sensors[i] if i < len(temp_sensors) else None

            readings = []  # (sensor_id, age_seconds_or_None, unavailable)
            for sensor_id in (p_sensor, t_sensor):
                if sensor_id is None:
                    continue
                try:
                    s = state.get(sensor_id)
                    if s in ("unavailable", "unknown", None):
                        readings.append((sensor_id, None, True))
                        continue
                    val = float(s)
                    age = _sensor_liveness_age(sensor_id, val, now_ts)
                    readings.append((sensor_id, age, False))
                except Exception as e:
                    log.debug(f"keenect: health check error {sensor_id}: {e}")

            if not readings:
                continue  # both reads errored this pass — try again next time

            available = [(sid, age) for sid, age, unavail in readings if not unavail]
            fresh = any([age <= VENT_STALE_SECONDS for _, age in available])
            if fresh:
                continue

            if available:
                worst_sensor, worst_age = max(available, key=lambda t: t[1])
                reason = f"stale {int(worst_age / 60)}m"
            else:
                worst_sensor = readings[0][0]
                reason = "unavailable"
            stale_vents.append((zn, vent_id, worst_sensor, reason))

    if not stale_vents:
        # Clear notification if vents recovered
        try:
            persistent_notification.dismiss(notification_id="keenect_stale_vents")
        except Exception:
            pass
        return

    # Re-send last commanded position to stale cover vents
    for zn, vent_id, sensor_id, reason in stale_vents:
        zone = ZONES[zn]
        key = f"{zn}:{vent_id}"
        last_level = _st["vent_levels"].get(key)
        log.warning(f"keenect: vent {vent_id} ({zn}) {reason} "
                    f"(sensor: {sensor_id})")

        if last_level is not None and zone.get("vent_type") in ("light", "cover"):
            log.info(f"keenect: re-sending {vent_id} -> {last_level}%")
            try:
                _command_vent(zone.get("vent_type"), vent_id, last_level)
            except Exception as e:
                log.error(f"keenect: re-send to {vent_id} failed: {e}")

    # Persistent notification in HA — names the actually-stale sensor, not
    # just the vent, and reports the true (value-change-based) age.
    vent_list = ", ".join(
        [f"{vid} [{sid}] ({reason})" for _, vid, sid, reason in stale_vents]
    )
    try:
        persistent_notification.create(
            title="Keenect: Stale Vent Detected",
            message=f"Vents may be offline: {vent_list}. "
                    f"Commands re-sent. Check Zigbee connectivity.",
            notification_id="keenect_stale_vents",
        )
    except Exception as e:
        log.error(f"keenect: notification failed: {e}")


def _keen_real_state_label(last_level):
    """Human-readable label from a REPORTED (not commanded) level. The
    OFFLINE/staleness check in _publish_keen_real_sensor takes precedence
    over this — this only decides open/partial/closed once a vent is known
    to still be alive."""
    if last_level is None:
        return "unknown"
    if last_level <= 0:
        return "closed"
    if last_level >= 100:
        return "open 100%"
    return f"partial {last_level:.0f}%"


def _publish_keen_real_sensor(zn, vent_id, vent_label, entry, now_ts):
    """Publish sensor.keenect_vent_real_<suffix> from a _st['keen_real']
    entry. OFFLINE means no device-originated event of ANY kind (pressure/
    temperature/level/switch) in KEEN_REAL_STATUS_STALE_SECONDS — using any
    report, not just level, catches a vent that's alive on the mesh but
    hasn't been asked to move lately. mismatch compares the last REPORTED
    level against keenect's own last commanded level for this vent, debounced
    KEEN_REAL_STATUS_MISMATCH_SECONDS so a report that's merely a few seconds
    behind a fresh command doesn't flag. vent_label is the human bit (e.g.
    "Vent" or "Vent 2") the caller already knows from its position in
    zone["vents"] — cheaper and less fragile than re-deriving it from
    vent_id here."""
    last_report_ts = entry.get("last_report_ts")
    last_level = entry.get("last_level")
    last_level_ts = entry.get("last_level_ts")
    silent_minutes = None
    offline = True
    if last_report_ts is not None:
        silent_minutes = (now_ts - last_report_ts) / 60.0
        offline = (now_ts - last_report_ts) > KEEN_REAL_STATUS_STALE_SECONDS

    # 2.6.25: a vent that fails its commands is a problem even while it reports.
    fault = _st["vent_fault"].get(vent_id)
    problem = None
    if fault is not None:
        problem = fault["text"]
        if fault["kind"] == "lost":
            offline = True
            last_level = None  # HA's value is the last acknowledged command
    elif offline:
        problem = "no reports from the vent"

    commanded = _st["vent_levels"].get(f"{zn}:{vent_id}")
    mismatch_since = _st.setdefault("keen_mismatch_since", {})
    mismatch = False
    if (not offline and commanded is not None and last_level is not None
            and abs(commanded - last_level) > KEEN_REAL_STATUS_MISMATCH_POINTS):
        first_seen = mismatch_since.setdefault(vent_id, now_ts)
        mismatch = (now_ts - first_seen) > KEEN_REAL_STATUS_MISMATCH_SECONDS
    else:
        mismatch_since.pop(vent_id, None)

    if offline:
        label = "OFFLINE"
    elif fault is not None:
        label = "STUCK"
    else:
        label = _keen_real_state_label(last_level)
    sensor_id = f"sensor.keenect_vent_real_{_vent_suffix(vent_id)}"
    try:
        state.set(sensor_id, label, {
            "friendly_name": f"Keenect {zn.replace('_', ' ').title()} {vent_label} (actual)",
            "icon": "mdi:help-network" if problem else "mdi:air-filter",
            "problem": problem,
            "reported_level": last_level,
            "reported_at": dt_mod.datetime.fromtimestamp(last_level_ts).isoformat() if last_level_ts else None,
            "last_device_report": dt_mod.datetime.fromtimestamp(last_report_ts).isoformat() if last_report_ts else None,
            "silent_minutes": round(silent_minutes, 1) if silent_minutes is not None else None,
            "commanded_level": commanded,
            "mismatch": mismatch,
            # Always changes, so last_updated advances every poll even when
            # nothing else does — keen_vent_alerts.yaml's monitor-stale check
            # relies on it.
            "checked_at": dt_mod.datetime.fromtimestamp(now_ts).isoformat(timespec="seconds"),
        })
    except Exception as e:
        log.warning(f"keenect: failed to publish {sensor_id}: {e}")


def _poll_keen_real_status():
    """Refresh real Keen status for every cover-type (ZHA) vent (periodic +
    once at startup — see periodic_vent_health/on_startup). Read-only, never
    raises into a caller that also drives furnace control. Not gated on
    _enabled() (2.6.15): vent state matters even while control is disabled."""
    now_ts = time_mod.time()
    for zn, zone in ZONES.items():
        vtype = zone.get("vent_type")
        if vtype != "cover":
            continue
        vents = zone["vents"]
        for i, vent_id in enumerate(vents):
            vent_label = f"Vent {i + 1}" if len(vents) > 1 else "Vent"
            entry = _cover_real_entry(vent_id, now_ts)
            _publish_keen_real_sensor(zn, vent_id, vent_label, entry, now_ts)
            last = entry["last_report_ts"]
            if ((last is None or now_ts - last > KEEN_REAL_STATUS_STALE_SECONDS)
                    and vent_id not in _st["vent_fault"] and not _vent_busy(vent_id)):
                task.create(_probe_vent, vent_id)  # silent: ask it directly
            _dismiss_vent_problem_if_healthy(vent_id, entry, now_ts)


def _vent_suffix(vent_id):
    """light.keen_ben / cover.keen_ben_zha -> "ben". Keeps the
    sensor.keenect_vent_real_<suffix> names (and the alerts/dashboard that
    use them) stable across the Hubitat -> ZHA move."""
    obj = vent_id.split(".", 1)[1]
    if obj.startswith("keen_"):
        obj = obj[len("keen_"):]
    if obj.endswith("_zha"):
        obj = obj[:-len("_zha")]
    return obj


def _state_report_ts(entity_id):
    """Epoch seconds of entity_id's last report to HA, or None if it is
    missing/unavailable. Prefers last_reported (advances on every report,
    even an unchanged value) and falls back to last_updated if this pyscript
    version doesn't expose it. Caveat: after an HA restart both restart at
    the restore time, so a dead vent can look fresh for up to one stale
    window."""
    try:
        sv = state.get(entity_id)
    except NameError:
        return None
    if sv in (None, "unavailable", "unknown"):
        return None
    for attr in ("last_reported", "last_updated"):
        t = getattr(sv, attr, None)
        if t is not None:
            return t.timestamp()
    return None


def _cover_real_entry(vent_id, now_ts):
    """Real-status entry for a ZHA Keen (vent_type "cover"). Proof of life = the vent's own temperature/
    pressure reports (device-originated, ~5-10 min cadence measured
    2026-11-24); the cover entity itself is not counted because HA also writes
    it on our own commands. A cover that ZHA marks unavailable is reported
    with last_report_ts None, so it shows OFFLINE immediately."""
    base = vent_id.split(".", 1)[1]
    pos = _cover_position(vent_id)
    last_report_ts = None
    if pos is not None:
        for sid in (f"sensor.{base}_temperature", f"sensor.{base}_pressure"):
            ts = _state_report_ts(sid)
            if ts is not None and (last_report_ts is None or ts > last_report_ts):
                last_report_ts = ts
        ok_at = _st["vent_ok_at"].get(vent_id)  # it answered a direct read
        if ok_at is not None and (last_report_ts is None or ok_at > last_report_ts):
            last_report_ts = ok_at
    entry = {
        "last_report_ts": last_report_ts,
        "last_level": float(pos) if pos is not None else None,
        "last_level_ts": _state_report_ts(vent_id),
        "fetched_at": now_ts,
    }
    _st.setdefault("keen_real", {})[vent_id] = entry
    return entry


def _dismiss_vent_problem_if_healthy(vent_id, entry, now_ts):
    """Clears a leftover keenect_vent_problem_keen_<x> notification (e.g. the Hubitat-
    era "Vent Offline" for Ben/Gene) once the vent is reporting."""
    ts = entry.get("last_report_ts")
    if (ts is None or now_ts - ts > KEEN_REAL_STATUS_STALE_SECONDS
            or vent_id in _st["vent_fault"]):
        return
    try:
        persistent_notification.dismiss(
            notification_id=f"keenect_vent_problem_keen_{_vent_suffix(vent_id)}")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Pyscript triggers
# ---------------------------------------------------------------------------

@time_trigger("startup")
def on_startup():
    """Restore persisted state and re-evaluate after HA restart."""
    safety_synced = False
    try:
        _build_user_cache()
        # Load zone config from HA helpers (with hardcoded fallback)
        global ZONES, PASSIVE_ZONES, ZONE_DEFAULTS
        _populate_dropdowns()
        _restore_zone_selects()  # restore persisted dropdown values after options are populated
        try:
            _load_zone_config()
        except Exception as e:
            # A missing helper must lead to the fallback below, not to no zones.
            log.error(f"keenect: zone config load failed: {e}")
        _build_derived_maps()
        if not ZONES:
            log.warning("keenect: no zones from helpers, using hardcoded fallback")
            ZONES = _HARDCODED_ZONES
            PASSIVE_ZONES = _HARDCODED_PASSIVE
            ZONE_DEFAULTS = _HARDCODED_DEFAULTS
            _build_derived_maps()
        _load_state()
        log.info(
            f"keenect: startup - hvac_on={_st['hvac_on']} "
            f"main={_st['main_state']} recirc={_st['recirc_active']}"
        )
        # After reload, hardware state is unknown — reset so eval re-sends vent commands.
        # Keep zone_states from persisted state! Clearing them breaks stateful hysteresis:
        # zones in the deadband (at setpoint) would all evaluate as IDLE and close vents
        # even while the furnace is still running.
        was_main_state = _st["main_state"]  # persisted belief, for logging only

        # P9: Reconcile hvac_on/main_state against the ESPHome relays directly instead
        # of trusting the persisted blob. The persisted "hvac_on"/"main_state" reflect
        # software belief from before the restart, and a restart can land squarely
        # inside the MIN_RUN_TIME hold in _hvac_turn_off() — that guard returns before
        # touching hvac_on/main_state, so both can still say "actively cooling/heating"
        # (correctly) while HA is down. The relays themselves survive the restart
        # untouched, so they're the only source that tracks reality at this point.
        # Real incident (2026-07-31): cool relay physically ON, demand already zero,
        # restart mid-hold — blindly forcing hvac_on=False here let the circulation
        # reconciliation below treat the system as idle and open every zone's vent
        # while the compressor was still running.
        # state.get() can raise on an entity that has never been registered
        # (confirmed elsewhere in this file, e.g. _float()'s try/except) — these
        # two ESPHome switches always exist once the integration is set up, and
        # _hvac_push()/_eval_master()'s bypass check already call state.get() on
        # them unwrapped, constantly, without issue. Still, wrap defensively
        # here: any exception degrades to "unknown", the same as unavailable.
        try:
            heat_state = state.get("switch.hvac_controller_heat")
        except Exception as e:
            heat_state = None
            log.warning(f"keenect: startup - heat relay state read failed, treating as unknown: {e}")
        try:
            cool_state = state.get("switch.hvac_controller_cool")
        except Exception as e:
            cool_state = None
            log.warning(f"keenect: startup - cool relay state read failed, treating as unknown: {e}")
        heat_relay_on = heat_state == "on"
        cool_relay_on = cool_state == "on"
        if heat_relay_on or cool_relay_on:
            _st["hvac_on"] = True
            reconciled_state = "COOLING" if cool_relay_on else "HEATING"
            _st["main_state"] = reconciled_state
            # FIX 2 (2.6.7): last_hvac_on_time now survives restarts via
            # _load_state() (bounds-checked there) instead of always being 0
            # here, so MIN_RUN_TIME can span a restart when the persisted
            # state actually describes THIS run. But when the live relay
            # DISAGREES with the persisted main_state (was_main_state, read
            # before this block ran), the persisted last_hvac_on_time
            # describes whatever run main_state THOUGHT was happening — not
            # necessarily this one — so its true age is unknown. Same
            # reasoning 2.6.6 already used to justify leaving it at 0
            # unconditionally: arming a guard off an unverifiable timestamp
            # would recreate the exact window that fix closed (relay on,
            # guard blocking, circulation suppressed indefinitely). Zero it
            # in that case only — 0 disarms MIN_RUN_TIME, which fails toward
            # allowing the next eval to shut the relay off, never toward
            # blocking a shutoff demand already calls for.
            if was_main_state != reconciled_state:
                discarded = _st.get("last_hvac_on_time", 0)
                _st["last_hvac_on_time"] = 0
                log.warning(
                    f"keenect: startup - main_state mismatch (persisted={was_main_state} "
                    f"reconciled={reconciled_state}), discarding restored "
                    f"last_hvac_on_time={discarded:.0f} — true on-time unknown"
                )
            log.warning(
                f"keenect: startup - relay physically ON (heat={heat_relay_on} "
                f"cool={cool_relay_on}) despite persisted main_state={was_main_state}, "
                f"reconciling hvac_on=True so circulation stays suppressed until eval "
                f"turns the relay off (last_hvac_on_time={_st['last_hvac_on_time']:.0f})"
            )
        else:
            _st["hvac_on"] = False
            _st["main_state"] = "IDLE"
            if was_main_state in ("HEATING", "COOLING"):
                # It just stopped, or HA cannot see that it still runs. The next
                # heartbeat (60 s) stops it, then comes the blower delay.
                _st["hvac_off_time"] = time_mod.time() + 60
                _st["vents_closed_after_off"] = False
        was_on = _st["hvac_on"]  # reconciled value — drives the Zigbee-wait gate below
        _st["warmup_start"] = None
        _st["vent_levels"] = {}  # force vent re-sends

        # P6: Hardware safety sync — ensure the furnace is off before startup logic runs.
        # Skip the off-command unless BOTH: (a) the relay reads a definite "off" —
        # not "on", and not unavailable/unknown, and (b) the persisted main_state
        # doesn't itself claim that mode was active. Sending heatOff when heat is
        # physically on (or coolOff when cool is) fires on_turn_off on the ESP32 with
        # the relay still ON, which stamps *_last_off = millis(). The short-cycle
        # guard then blocks the next eval-driven turn-on for 120/300 s, and keenect's
        # 60 s heartbeat re-blocks it every retry — permanent livelock (this project
        # has lived that exact incident: 33h with no cooling, survived an ESP32
        # restart). An unavailable/unknown read is the likely case right after a
        # restart (same ESPHome re-initialization window as the rest of this fix),
        # so it must fail toward NOT pushing, same as a confirmed "on" read — union
        # of both conditions required (a) and (b), not just (a). Skipping a push to
        # an already-off relay costs nothing: eval_master() re-arms/re-clears the
        # correct relay at the end of startup regardless.
        log.info(
            "keenect: startup - hardware safety sync "
            f"(was_on={was_on} was_main_state={was_main_state} "
            f"heat_state={heat_state} cool_state={cool_state})"
        )
        if heat_state == "off" and was_main_state != "HEATING":
            _hvac_push(3)  # heatOff — confirmed off, and persisted state agrees
        if cool_state == "off" and was_main_state != "COOLING":
            _hvac_push(5)  # coolOff — confirmed off, and persisted state agrees
        if (not _circ_enabled() and heat_state == "off" and cool_state == "off"
                and was_main_state not in ("HEATING", "COOLING")):
            _hvac_push(7)  # fanOff — not during a run; else the next heartbeat sets it
        safety_synced = True

        if was_on:
            log.info("keenect: startup - was_on=True, will re-arm via eval")
        log.info(f"keenect: startup - restored zone_states={_st['zone_states']}")
        task.create(_check_zone_setup)
        _restore_setpoint_log()
        _restore_vent_health_state()
        _restore_saved_setpoints_state()
        _restore_cost_state()
        _restore_rejoin_times()
        _restore_eta_learned()
        # Backgrounded (task.create): the real-status poll has no
        # business delaying the startup safety-sync/eval path above, and a
        # fetch failure here must never be able to touch furnace control.
        task.create(_poll_keen_real_status)
        _update_status()
        _update_setpoint_log_sensor()
        _update_cost_sensors()  # publish initial sensor values
        state.set("sensor.keenect_anomalies", "Not checked yet", {
            "friendly_name": "HVAC Anomalies",
            "icon": "mdi:help-circle",
            "anomalies": [],
        })
        # Overnight heat-loss analysis on startup (also daily at 03:00)
        try:
            drift = _learn_drift_rates()
            if drift:
                _st["zone_drift"] = drift
                _update_drift_sensors(drift)
                log.info(f"keenect: startup drift analysis - {len(drift)} zones")
        except Exception as e:
            log.warning(f"keenect: startup drift analysis failed: {e}")
        # Apply away setpoints for zones already in away mode. FIX B
        # (2.6.10): if _restore_saved_setpoints_state() above already
        # repopulated saved_setpoints[zn] for this zone (the normal restart-
        # while-away case, where setpoints are already correctly at the away
        # values so the `if` below is False and this block wouldn't otherwise
        # touch saved_setpoints at all), don't overwrite it with `cur_heat`/
        # `cur_cool` here — those may not be the true pre-away values (e.g. a
        # setpoint was edited moments before the restart). Only capture
        # current values as "saved" when nothing was restored.
        away_heat = _float("input_number.away_heat_setpoint", 55.0)
        away_cool = _float("input_number.away_cool_setpoint", 85.0)
        for zn in ZONES:
            if state.get(f"input_boolean.away_{zn}") == "on":
                cur_heat = _float(f"input_number.{zn}_heat_setpoint")
                cur_cool = _float(f"input_number.{zn}_cool_setpoint")
                if cur_heat is not None and (cur_heat != away_heat or cur_cool != away_cool):
                    if zn not in _st.get("saved_setpoints", {}):
                        _st.setdefault("saved_setpoints", {})[zn] = {
                            "heat": cur_heat,
                            "cool": cur_cool,
                        }
                        _save_saved_setpoints_state()
                    input_number.set_value(entity_id=f"input_number.{zn}_heat_setpoint", value=away_heat)
                    input_number.set_value(entity_id=f"input_number.{zn}_cool_setpoint", value=away_cool)
                    log.info(f"keenect: startup - {zn} away, setpoints → {away_heat}/{away_cool}")
                else:
                    log.info(f"keenect: startup - {zn} away, setpoints already correct")

        # P6: Zigbee delay — if system was active, wait 90s for Zigbee mesh to stabilize
        # before sending vent commands. Keen vents take time to rejoin after HA restart.
        if was_on:
            log.info("keenect: startup - waiting 90s for Zigbee mesh (was_on=True)")
            task.sleep(90)

        if _enabled():
            # _eval_master will: re-evaluate zones (with persisted state for hysteresis),
            # re-send vent commands (vent_levels cleared), and turn furnace on/off as needed.
            _eval_master()
            # Close all vents if IDLE after eval — if zones are IDLE→IDLE after restart,
            # _apply_zone_vents won't fire any vent commands, leaving vents
            # at whatever physical position they were in before restart.
            # Not while the blower delay is pending: its timer closes them.
            pending = _st["hvac_off_time"] is not None and not _st["vents_closed_after_off"]
            if not _st["hvac_on"] and not _st["recirc_active"] and not pending:
                if not _circ_enabled() and _all_idle():
                    log.info("keenect: startup - all idle, closing all vents")
                    _close_all_vents()
            # If continuous circulation is active, open vents and fan
            # (state_trigger won't fire since boolean was already on before reload).
            # Routed through _circ_start_effects() (rather than the old inline
            # loop) so its hvac_on guard applies here too — this call site used
            # to open circulation vents unconditionally, even if hvac_on was
            # still True (e.g. reload during an active run or a MIN_RUN_TIME
            # hold), which is exactly the bug this guard exists to prevent.
            if _circ_enabled():
                log.info("keenect: startup - circulation active, reconciling vents + fan")
                _circ_start_effects()
            _check_consistency()
    except Exception as e:
        log.error(f"keenect: on_startup crashed: {e}")
    finally:
        # If safety sync didn't complete, force everything off as last resort
        if not safety_synced:
            log.error("keenect: startup safety sync INCOMPLETE — forcing off")
            try:
                _hvac_push(3)  # heatOff
                _hvac_push(5)  # coolOff
                _hvac_push(7)  # fanOff
            except Exception as e2:
                log.error(f"keenect: startup finally block failed: {e2}")


@state_trigger("input_button.keenect_apply_config")
def _on_apply_config(**kwargs):
    """Reload zone config when user clicks Apply."""
    global ZONES, PASSIVE_ZONES, ZONE_DEFAULTS
    log.info("keenect: applying config changes")
    _persist_zone_config()  # Save selections to input_text first
    _load_zone_config(use_saved=False)  # the dropdowns are what the user wants
    task.create(_check_zone_setup)
    _build_derived_maps()
    if not ZONES:
        log.warning("keenect: no zones from helpers after apply, using hardcoded fallback")
        ZONES = _HARDCODED_ZONES
        PASSIVE_ZONES = _HARDCODED_PASSIVE
        ZONE_DEFAULTS = _HARDCODED_DEFAULTS
        _build_derived_maps()

    # Reconcile runtime state with new zone list
    old_zones = set(_st.get("zone_states", {}).keys())
    new_zones = set(ZONES.keys())

    # Remove stale zones from runtime state
    for removed in old_zones - new_zones:
        log.info(f"keenect: removing stale zone '{removed}' from runtime state")
        _st.get("zone_states", {}).pop(removed, None)
        _st.get("vent_levels", {}).pop(removed, None)
        _st.get("sensor_fail_count", {}).pop(removed, None)

    # Initialize new zones
    for added in new_zones - old_zones:
        log.info(f"keenect: initializing new zone '{added}' in runtime state")
        _st.setdefault("zone_states", {})[added] = "IDLE"
        _st.setdefault("vent_levels", {})[added] = 0
        _st.setdefault("sensor_fail_count", {})[added] = 0

    _update_status()
    # Turn the button back off
    # input_button has no state to reset — press action is momentary
    log.info(f"keenect: config applied — {len(ZONES)} zones active")


@service
def keenect_migrate_config():
    """One-time: write current zone config to HA helpers for GUI editing."""
    _populate_dropdowns()
    task.sleep(2)  # let options propagate

    # Zone 1 = ben
    _set_zone_helper(1, "ben", "sensor.gw1000_temp_ch7", "climate.ben_s_room",
                     "cover.keen_ben_zha", "(none)", "cover", "Aggressive",
                     15, 100, 15, 100, 30, 62, 76)
    # Zone 2 = gene
    _set_zone_helper(2, "gene", "sensor.gw1000_temp_ch6", "climate.gene_s_room",
                     "cover.keen_gene_zha", "(none)", "cover", "Aggressive",
                     15, 100, 15, 100, 30, 62, 76)
    # Zone 3 = mbr
    _set_zone_helper(3, "mbr", "sensor.gw1000_temp_ch4", "climate.master_bedroom",
                     "cover.keen_mbr_1_zha", "cover.keen_mbr_2_zha", "cover", "Aggressive",
                     15, 100, 15, 100, 30, 64, 76)
    # Zone 4 = first_floor
    _set_zone_helper(4, "first_floor", "sensor.gw1000_indoor_temperature", "climate.first_floor",
                     "number.hvac_1st_floor_register_servo_angle", "(none)", "number", "Aggressive",
                     7, 45, 7, 45, 15, 69, 76)

    # Passive zones
    _set_passive_helper(1, "master_bath", "sensor.master_bathroom_temperature_temperature")
    _set_passive_helper(2, "office", "sensor.office_temperature_sonoff_temperature")
    _set_passive_helper(3, "basement", "sensor.basement_sonoff_temperature")
    _set_passive_helper(4, "guest_bedroom", "sensor.guest_bedroom_sonoff_temperature")

    task.sleep(1)  # let HA process the select_option calls
    _persist_zone_config()  # Persist to backing store for restart survival
    log.info("keenect: migration complete — config written to HA helpers and persisted")


def _set_zone_helper(slot, name, temp_sensor, thermostat, vent_1, vent_2,
                     vent_type, vent_control, h_min, h_max, c_min, c_max, fan,
                     heat_def, cool_def):
    pfx = f"keenect_zone_{slot}"
    input_boolean.turn_on(entity_id=f"input_boolean.{pfx}_enabled")
    input_text.set_value(entity_id=f"input_text.{pfx}_name", value=name)
    input_select.select_option(entity_id=f"input_select.{pfx}_temp_sensor", option=temp_sensor)
    input_select.select_option(entity_id=f"input_select.{pfx}_thermostat", option=thermostat)
    input_select.select_option(entity_id=f"input_select.{pfx}_vent_1", option=vent_1)
    input_select.select_option(entity_id=f"input_select.{pfx}_vent_2", option=vent_2)
    input_select.select_option(entity_id=f"input_select.{pfx}_vent_type", option=vent_type)
    input_select.select_option(entity_id=f"input_select.{pfx}_vent_control", option=vent_control)
    input_number.set_value(entity_id=f"input_number.{pfx}_heat_min_vo", value=h_min)
    input_number.set_value(entity_id=f"input_number.{pfx}_heat_max_vo", value=h_max)
    input_number.set_value(entity_id=f"input_number.{pfx}_cool_min_vo", value=c_min)
    input_number.set_value(entity_id=f"input_number.{pfx}_cool_max_vo", value=c_max)
    input_number.set_value(entity_id=f"input_number.{pfx}_fan_vo", value=fan)
    input_number.set_value(entity_id=f"input_number.{pfx}_heat_default", value=heat_def)
    input_number.set_value(entity_id=f"input_number.{pfx}_cool_default", value=cool_def)


def _set_passive_helper(slot, name, temp_sensor):
    pfx = f"keenect_passive_{slot}"
    input_boolean.turn_on(entity_id=f"input_boolean.{pfx}_enabled")
    input_text.set_value(entity_id=f"input_text.{pfx}_name", value=name)
    input_select.select_option(entity_id=f"input_select.{pfx}_temp_sensor", option=temp_sensor)


@time_trigger("period(now, 15s)")
def periodic_eval():
    """Evaluate every 15 seconds (matches Hubitat schedule)."""
    try:
        _verify_vents()
        _eval_master()
    except Exception as e:
        _st["eval_crash_count"] += 1
        log.error(f"keenect: periodic_eval crashed: {e}")


@state_trigger(
    "climate.ben_s_room",
    "climate.gene_s_room",
    "climate.master_bedroom",
    "climate.first_floor",
    "sensor.gw1000_temp_ch4",
    "sensor.gw1000_temp_ch6",
    "sensor.gw1000_temp_ch7",
    "sensor.gw1000_indoor_temperature",
)
def on_climate_change(**kwargs):
    """React to climate or raw temp sensor changes."""
    try:
        log.info(f"keenect: climate change {kwargs.get('var_name')}")
        _eval_master()
    except Exception as e:
        log.error(f"keenect: on_climate_change crashed: {e}")


@state_trigger("switch.hvac_controller_heat", "switch.hvac_controller_cool")
def on_relay_change(**kwargs):
    """Minimum run: count from the relay's real start. The ESP32 can end a run by
    itself and start again later. Only off<->on counts, not a lost and regained link."""
    try:
        change = (str(kwargs.get("old_value")), str(kwargs.get("value")))
        if change[1] == "off" and change[0] != "off" and _st["hvac_off_time"] is not None:
            _st["hvac_off_time"] = time_mod.time()  # blower delay: from the real stop
        running = {"HEATING": "switch.hvac_controller_heat",
                   "COOLING": "switch.hvac_controller_cool"}.get(_st["main_state"])
        if kwargs.get("var_name") != running:
            return
        if change == ("off", "on"):
            _st["last_hvac_on_time"] = time_mod.time()
        elif change == ("on", "off"):
            _st["last_hvac_on_time"] = 0  # nothing runs: no minimum run to protect
    except Exception as e:
        log.error(f"keenect: on_relay_change crashed: {e}")


@state_trigger("input_select.hvac_mode")
def on_mode_change(**kwargs):
    try:
        mode = state.get("input_select.hvac_mode")
        log.info(f"keenect: HVAC mode -> {mode}")
        if mode == "OFF":
            if _st["hvac_on"]:
                # Starts the vent closure delay. If the push fails, hvac_on stays
                # True: the vents stay open and _eval_master retries.
                _hvac_turn_off()
            elif _st["vents_closed_after_off"]:
                _close_all_vents()  # else the closure timer does it
            _save_if_changed()
        else:
            # Mode changed (HEAT<->COOL): turn off first if running in the other mode.
            # Now, not after the minimum run: the new mode moves the vents at once.
            if _st["hvac_on"] and _st["main_state"] == {"HEAT": "COOLING", "COOL": "HEATING"}.get(mode):
                _hvac_turn_off(emergency=True)
            _eval_master()
    except Exception as e:
        log.error(f"keenect: on_mode_change crashed: {e}")


@state_trigger("input_boolean.keenect_enabled")
def on_enable_change(**kwargs):
    try:
        on = state.get("input_boolean.keenect_enabled") == "on"
        log.info(f"keenect: {'enabled' if on else 'disabled'}")
        if on:
            _eval_master()
        else:
            if _st["hvac_on"]:
                # emergency: the min-run guard would refuse, and nothing would
                # retry once disabled. If the push fails, _eval_master retries.
                _hvac_turn_off(emergency=True)
            if _st["recirc_active"]:
                _stop_recirc("Disabled")
            _save_if_changed()
    except Exception as e:
        log.error(f"keenect: on_enable_change crashed: {e}")


def _relays_confirmed_off():
    """True only when BOTH heat and cool relay switches report a definite
    "off" — not "on", and not unavailable/unknown/None.

    Deliberately a separate, stricter check from the hvac_on reconciliation in
    on_startup (which treats an unavailable read as "not on", i.e. fails
    toward False — that direction protects against auto-disabling keenect via
    push_fail_count on an ordinary cold boot, and must not change). Starting
    circulation is a comfort/efficiency action with no safety role, so it can
    afford to wait: this fails the OTHER direction, toward NOT starting until
    the relays are positively confirmed idle, rather than assuming idle just
    because hvac_on says so. That matters right after a HA restart, when the
    ESPHome switches can still read unavailable/unknown for the first several
    seconds while entities re-initialize — exactly the window the real
    2026-07-31 incident's restart landed in.
    """
    # state.get() raises on an entity that was never registered — not the case
    # here (see on_startup) — but degrade to "not confirmed off" rather than
    # propagate, matching this function's own fail-toward-not-starting stance.
    try:
        heat_state = state.get("switch.hvac_controller_heat")
    except Exception:
        heat_state = None
    try:
        cool_state = state.get("switch.hvac_controller_cool")
    except Exception:
        cool_state = None
    return heat_state == "off" and cool_state == "off"


def _circ_start_effects():
    """Open non-excluded zone vents to fan position and turn the blower on.

    Shared by on_circ_change (enable_circulation -> on), on_electricity_price_
    change (on-peak window ends while circulation should be running), and
    on_startup (continuous circulation already on before a reload) so all
    callers can't drift apart.

    Refuses to run while _st["hvac_on"] is True. This is the same flag
    _hvac_turn_off()/_hvac_turn_on() flip only around successful relay
    pushes, so it tracks the actual heat/cool relay, not just computed zone
    demand. Critically, it stays True through the MIN_RUN_TIME hold in
    _hvac_turn_off() (the guard returns before touching it) — the compressor
    or heat relay is still physically energized during that hold even though
    demand has already dropped to zero. Circulation must never open zone
    vents while the relay is still actively conditioning; once
    _hvac_turn_off() actually completes, hvac_on flips False and the next
    eval/trigger runs this normally (self-healing, no deadlock).

    Also refuses to run unless _relays_confirmed_off() — see that function's
    docstring. hvac_on alone isn't enough right after a restart: on_startup
    can reconcile hvac_on=False purely because the ESPHome switches hadn't
    reported in yet, not because the relay is actually off.
    """
    if _st["hvac_on"]:
        log.info("keenect: circulation start skipped — HVAC relay still active")
        return
    if not _relays_confirmed_off():
        log.info("keenect: circulation start skipped — relay state not yet confirmed off")
        return
    for zn, zone in ZONES.items():
        if not _zone_circ_excluded(zn):
            _set_vent(zn, zone.get("fan_vo", 30))
    _hvac_push(6)  # fanOn


def _circ_stop_effects():
    """Turn the blower off and close vents, unless HVAC or recirc is active.

    Shared by on_circ_change (enable_circulation -> off) and
    on_electricity_price_change (on-peak window begins while circulation was
    running). Demand priority is preserved here: if hvac_on, nothing happens
    — heat/cool owns the fan/vents until it finishes on its own.
    """
    if not _st["hvac_on"] and not _st["recirc_active"]:
        _hvac_push(7)  # fanOff
        if _all_idle() and _st["vents_closed_after_off"]:  # else the closure timer does it
            _close_all_vents()


@state_trigger("input_boolean.enable_circulation")
def on_circ_change(**kwargs):
    """React to continuous circulation toggle."""
    try:
        on = _circ_enabled()
        log.info(f"keenect: continuous circulation {'ON' if on else 'OFF'}")
        if on:
            if _st["hvac_on"]:
                # HVAC is active — do NOT stomp zone vent positions. _hvac_turn_off
                # already checks _circ_enabled() and keeps the fan on + skips vent
                # closure, so circulation takes effect automatically once the
                # heat/cool run ends. (Prevents circulation overriding heat/cool.)
                log.info("keenect: circulation enabled while HVAC active — deferring vents until idle")
            else:
                _circ_start_effects()
        else:
            _circ_stop_effects()
        _update_status()
        _save_if_changed()
    except Exception as e:
        log.error(f"keenect: on_circ_change crashed: {e}")


def _reconcile_peak_lockout(reason):
    """Re-evaluate circulation against the current on-peak lockout state.

    Called whenever a signal feeding _peak_lockout() changes (the TOU period,
    or the user's circ_peak_lockout escape-hatch toggle) so the fan/vents
    don't have to wait for the next 15s eval-master pass or the next Periodic
    :00/:10 trigger to catch up — that matters most for Continuous mode,
    which never re-fires input_boolean.enable_circulation itself, and for the
    manual toggle, whose only other feedback path (eval-master idle
    reconciliation) fixes vent positions but never the fan relay.

    Only touches fan-only circulation/recirculation — heat/cool demand is
    never gated here, and _circ_stop_effects/_stop_recirc both no-op the
    fan/vent changes while hvac_on so an active heat/cool run is untouched.
    """
    locked = _peak_lockout()

    # Smart recirculation: end it immediately if lockout just engaged.
    if locked and _st["recirc_active"]:
        _stop_recirc("On-peak lockout")

    # Periodic/Continuous circulation: reconcile fan+vents to the new state.
    if state.get("input_boolean.enable_circulation") == "on":
        if locked:
            log.info(f"keenect: on-peak lockout engaged ({reason}) — suspending circulation")
            _circ_stop_effects()
        elif not _st["hvac_on"]:
            log.info(f"keenect: on-peak lockout cleared ({reason}) — resuming circulation")
            _circ_start_effects()

    _update_status()
    _save_if_changed()


@state_trigger("sensor.electricity_price")
def on_electricity_price_change(**kwargs):
    """Re-evaluate circulation when the TOU period changes (on-peak boundary)."""
    try:
        _reconcile_peak_lockout("price period changed")
    except Exception as e:
        log.error(f"keenect: on_electricity_price_change crashed: {e}")


@state_trigger("input_boolean.circ_peak_lockout")
def on_peak_lockout_toggle_change(**kwargs):
    """React to the user's on-peak lockout escape-hatch toggle."""
    try:
        _reconcile_peak_lockout("lockout toggle changed")
    except Exception as e:
        log.error(f"keenect: on_peak_lockout_toggle_change crashed: {e}")


@state_trigger("input_boolean.circ_optout_ben", "input_boolean.circ_optout_gene",
               "input_boolean.circ_optout_mbr", "input_boolean.circ_optout_first_floor")
def on_circ_optout_change(**kwargs):
    """React to per-zone circulation opt-out toggle."""
    try:
        if not _circ_enabled() and not _st["recirc_active"]:
            return  # nothing to do if circulation isn't running
        if _st["hvac_on"]:
            return  # L6: don't stomp zone vents during active HVAC run
        eid = kwargs.get("var_name", "")
        # Extract zone name: input_boolean.circ_optout_ben -> ben
        zn = eid.replace("input_boolean.circ_optout_", "")
        if zn not in ZONES:
            return
        zone = ZONES[zn]
        if _zone_circ_excluded(zn):
            log.info(f"keenect: {zn} opted out of circulation, closing vent")
            _set_vent(zn, 0)
        else:
            log.info(f"keenect: {zn} opted back into circulation, opening vent")
            _set_vent(zn, zone.get("fan_vo", 30))
        _update_status()
    except Exception as e:
        log.error(f"keenect: on_circ_optout_change crashed: {e}")


@state_trigger(
    "input_number.ben_heat_setpoint", "input_number.ben_cool_setpoint",
    "input_number.gene_heat_setpoint", "input_number.gene_cool_setpoint",
    "input_number.mbr_heat_setpoint", "input_number.mbr_cool_setpoint",
    "input_number.first_floor_heat_setpoint", "input_number.first_floor_cool_setpoint",
)
def on_setpoint_change(**kwargs):
    """Track who changed a thermostat setpoint, and react immediately instead
    of waiting up to 15s for periodic_eval.

    FIX 4 (2.6.7): calls _eval_master() directly. Concurrency safety is
    reused, not reinvented — _eval_master() already gates itself with its
    own debounce_until re-entrancy check (set synchronously, before any
    await point), so this can't run concurrently with periodic_eval's 15s
    timer or any other trigger that calls _eval_master(). That same 2s
    window also debounces a rapid slider drag: intermediate values collapse
    into the first eval. FIX (2.6.8): if this call lands inside someone
    else's debounce window it no longer just waits for the next periodic_eval
    tick — _eval_master() spawns _eval_followup() to replay the eval as soon
    as the window clears (see that function's docstring).

    Attribution (FIX A, 2.6.10): real-user resolution (context, then the
    setpoint_user_pending stash on_climate_set_temperature/on_away_change
    populate) always runs first and, if it yields a name, that name wins —
    never overridden below. ONLY when it still resolves to the generic
    "System" fallback do we check whether this looks like an away-mode
    reclamp: zone currently in away mode AND the new value exactly equals
    the away setpoint for this heat/cool attribute. This replaced a timing-
    based stash in _enforce_away_setpoints() that could clobber a real
    user's pending entry (see that function's docstring) — equality-checking
    here instead is deterministic and independent of call ordering. Residual
    edge case (accepted): a direct input_number/backend write with no user
    context that happens to numerically equal the away value would still be
    labeled "Away" even though not actually caused by away logic.
    """
    try:
        eid = kwargs.get("var_name", "")
        mapping = _SETPOINT_MAP.get(eid)
        if not mapping:
            return
        _eval_master()
        zone, sp_type = mapping
        old_val = kwargs.get("old_value")
        new_val = kwargs.get("value")
        # Skip non-numeric transitions (e.g., "unknown" -> "69.0" on startup)
        try:
            old_f = float(old_val)
            new_f = float(new_val)
        except (TypeError, ValueError):
            return
        if abs(old_f - new_f) < 0.5:
            return
        context = kwargs.get("context")
        user_id = context.user_id if context else None
        user = _resolve_user(user_id)
        if user == "System":
            pending = _st["setpoint_user_pending"].get(zone)
            if pending and (time_mod.time() - pending[1]) < 10:
                user = pending[0]
                _st["setpoint_user_pending"].pop(zone, None)
        if user == "System" and state.get(f"input_boolean.away_{zone}") == "on":
            away_heat = _float("input_number.away_heat_setpoint", 55.0)
            away_cool = _float("input_number.away_cool_setpoint", 85.0)
            away_target = away_heat if sp_type == "heat" else away_cool
            if away_target is not None and new_f == away_target:
                user = "Away"

        now = dt_mod.datetime.now()
        entry = {
            "time": now.strftime("%m/%d %I:%M %p"),
            "zone": zone.replace("_", " ").title(),
            "type": sp_type.title(),
            "old": int(old_f) if old_f % 1 == 0 else old_f,
            "new": int(new_f) if new_f % 1 == 0 else new_f,
            "user": user,
        }
        _st["setpoint_log"].insert(0, entry)
        _st["setpoint_log"] = _st["setpoint_log"][:_SETPOINT_LOG_MAX]

        log.info(f"keenect: setpoint change - {user} set {zone} {sp_type} {old_f}->{new_f}")
        _update_setpoint_log_sensor()
        _save_setpoint_log()
    except Exception as e:
        log.error(f"keenect: on_setpoint_change crashed: {e}")


@event_trigger("call_service", "domain == 'climate' and service == 'set_temperature'")
def on_climate_set_temperature(**kwargs):
    """Capture real user from climate.set_temperature before input_number chain loses context.

    When a user adjusts a thermostat via the HA UI, the call arrives as
    climate.set_temperature with a real user_id in context.  The climate_template
    YAML action then calls input_number.set_value with a fresh system context
    (user_id=None), so on_setpoint_change would record "System".  We stash the
    resolved user name here so on_setpoint_change can reclaim it within 10 s.
    """
    try:
        if kwargs.get("domain") != "climate" or kwargs.get("service") != "set_temperature":
            return
        ctx = kwargs.get("context") or {}
        user_id = ctx.get("user_id") if isinstance(ctx, dict) else getattr(ctx, "user_id", None)
        user = _resolve_user(user_id)
        sd = kwargs.get("service_data") or {}
        target = sd.get("target") or kwargs.get("target") or {}
        entity_ids = sd.get("entity_id") or (target.get("entity_id") if isinstance(target, dict) else None) or []
        if isinstance(entity_ids, str):
            entity_ids = [entity_ids]
        # Derive climate→zone mapping from ZONES (thermostat key)
        climate_to_zone = {zone["thermostat"]: zn for zn, zone in ZONES.items()}
        for eid in entity_ids:
            zone = climate_to_zone.get(eid)
            if zone:
                _st["setpoint_user_pending"][zone] = (user, time_mod.time())
    except Exception as e:
        log.error(f"keenect: on_climate_set_temperature crashed: {e}")


@state_trigger(
    "input_boolean.away_ben", "input_boolean.away_gene",
    "input_boolean.away_mbr", "input_boolean.away_first_floor",
)
def on_away_change(**kwargs):
    """Update thermostat setpoints when away mode is toggled.

    FIX B (2.6.10): saved_setpoints is persisted (SAVED_SETPOINTS_ENTITY) on
    every change here so it survives an HA restart — see
    _save_saved_setpoints_state()/_restore_saved_setpoints_state().
    """
    try:
        eid = kwargs.get("var_name", "")
        zone_name = eid.replace("input_boolean.away_", "")
        if zone_name not in ZONES:
            return
        new_val = kwargs.get("value")
        heat_key = f"input_number.{zone_name}_heat_setpoint"
        cool_key = f"input_number.{zone_name}_cool_setpoint"

        if new_val == "on":
            # Save current setpoints, then apply away values
            _st.setdefault("saved_setpoints", {})[zone_name] = {
                "heat": _float(heat_key),
                "cool": _float(cool_key),
            }
            _save_saved_setpoints_state()
            away_heat = _float("input_number.away_heat_setpoint", 55.0)
            away_cool = _float("input_number.away_cool_setpoint", 85.0)
            input_number.set_value(entity_id=heat_key, value=away_heat)
            input_number.set_value(entity_id=cool_key, value=away_cool)
            log.info(f"keenect: {zone_name} away ON — setpoints → {away_heat}/{away_cool}")
        elif new_val == "off":
            # Restore saved setpoints or zone defaults. Attribution (FIX A,
            # 2.6.10): stash "Away off" into setpoint_user_pending right
            # before each write, same mechanism on_climate_set_temperature
            # uses for real users — safe here (unlike the removed stash in
            # _enforce_away_setpoints) because this zone's away boolean is
            # already "off" by the time these writes land, so
            # _enforce_away_setpoints() won't touch this zone this pass and
            # can't clobber the stash before on_setpoint_change reads it.
            # Re-stashed before each of the two writes since the first
            # write's own on_setpoint_change call consumes (pops) the slot.
            saved = _st.get("saved_setpoints", {}).get(zone_name)
            defaults = ZONE_DEFAULTS.get(zone_name, {"heat": 62, "cool": 76})
            heat_restore = saved["heat"] if saved and saved.get("heat") is not None else defaults["heat"]
            cool_restore = saved["cool"] if saved and saved.get("cool") is not None else defaults["cool"]
            _st["setpoint_user_pending"][zone_name] = ("Away off", time_mod.time())
            input_number.set_value(entity_id=heat_key, value=heat_restore)
            _st["setpoint_user_pending"][zone_name] = ("Away off", time_mod.time())
            input_number.set_value(entity_id=cool_key, value=cool_restore)
            _st.get("saved_setpoints", {}).pop(zone_name, None)
            _save_saved_setpoints_state()
            log.info(f"keenect: {zone_name} away OFF — setpoints → {heat_restore}/{cool_restore}")
    except Exception as e:
        log.error(f"keenect: on_away_change crashed: {e}")


@time_trigger("cron(*/5 * * * *)")
def periodic_consistency():
    try:
        _check_consistency()
    except Exception as e:
        log.error(f"keenect: periodic_consistency crashed: {e}")


@state_trigger("input_boolean.enable_recirculation")
@time_trigger("cron(*/3 * * * *)")
def periodic_recirc(**kwargs):
    try:
        _check_recirc()
    except Exception as e:
        log.error(f"keenect: periodic_recirc crashed: {e}")


@state_trigger(
    "cover.keen_ben_zha.current_position",
    "cover.keen_gene_zha.current_position",
    "cover.keen_mbr_1_zha.current_position",
    "cover.keen_mbr_2_zha.current_position",
)
def on_keen_position_change(**kwargs):
    """Refresh the real-status rows as soon as a Keen's position changes (2.6.20).
    Before this they only updated with the 10-min poll, so the dashboard said
    "closed" for up to 10 min while the vents were open and the furnace was
    heating. The poll still runs for offline detection."""
    try:
        _poll_keen_real_status()
    except Exception as e:
        log.error(f"keenect: real-status refresh crashed: {e}")


@time_trigger("cron(*/10 * * * *)")
def periodic_vent_health():
    """Check vent health every 10 minutes."""
    try:
        _check_vent_health()
        _save_vent_health_state()
    except Exception as e:
        log.error(f"keenect: periodic_vent_health crashed: {e}")
    try:
        _poll_keen_real_status()
    except Exception as e:
        log.error(f"keenect: real-status poll crashed: {e}")


@time_trigger("period(now, 30s)")
def retry_vent_faults():
    """Re-send the wanted position to vents that failed (2.6.25)."""
    try:
        _retry_vent_faults()
    except Exception as e:
        log.error(f"keenect: retry_vent_faults crashed: {e}")
    try:
        _check_unknown_joins()
    except Exception as e:
        log.error(f"keenect: unknown-device check crashed: {e}")
    try:
        _send_join_alerts()
    except Exception as e:
        log.error(f"keenect: unknown-device alert crashed: {e}")


GAS_PRICE_URL = "https://gaschoice.apps.lara.state.mi.us/Choice/CurrentOffers?areaId=2&marketId=1"
# The site lists only DTE's gas supply price (GCR). Everything else billed per
# CCF, from the MPSC table of 2026-11-01: distribution 0.44732 + reservation
# 0.05000 + efficiency surcharge 0.03221. Update when DTE's rates change.
# www.michigan.gov/mpsc/-/media/Project/Websites/mpsc/consumer/nat-gas/gasrates.pdf
DTE_DELIVERY_PER_CCF = 0.52953

@time_trigger("cron(0 6 * * 1)")  # Every Monday at 6 AM
def update_gas_price():
    """Set the all-in gas rate: DTE's current supply price plus delivery.

    Stored as $/therm although it is $/CCF: a CCF holds a few percent more than
    a therm, and the bill also carries a few percent sales tax."""
    try:
        resp = task.executor(urllib.request.urlopen, GAS_PRICE_URL, None, 15)
        html = task.executor(resp.read).decode("utf-8")
        match = re_mod.search(r'id="price-to-compare">\s*\$([0-9.]+)/CCF', html)
        if not match:
            log.warning("keenect: could not parse DTE gas price from comparison site")
            return
        supply = float(match.group(1))
        if supply < 0.10 or supply > 1.50:
            log.warning(f"keenect: gas supply price ${supply}/CCF outside valid range, skipping")
            return
        price = round(supply + DTE_DELIVERY_PER_CCF, 3)
        current = _float("input_number.gas_rate_per_therm", 0)
        if abs(current - price) < 0.001:
            log.info(f"keenect: gas price unchanged at ${price}/CCF")
            return
        input_number.set_value(entity_id="input_number.gas_rate_per_therm", value=price)
        log.info(f"keenect: updated gas price ${current}→${price}/CCF from MI gas comparison")
    except Exception as e:
        log.error(f"keenect: failed to fetch gas price: {e}")


@time_trigger("cron(0 * * * *)")
def log_stats():
    try:
        log.info(
            f"keenect stats: state={_st['main_state']} hvac={_st['hvac_on']} "
            f"recirc={_st['recirc_active']} zones={_st['zone_states']} "
            f"vents={_st['vent_levels']}"
        )
    except Exception as e:
        log.error(f"keenect: log_stats crashed: {e}")


# ---------------------------------------------------------------------------
# History from HA's recorder (2.6.19; was InfluxDB)
# ---------------------------------------------------------------------------
from homeassistant.components.recorder import get_instance as _recorder_instance
from homeassistant.components.recorder import history as _recorder_history

ANOMALY_THRESHOLD = 1.0  # °F wrong-direction movement triggers alert
ANOMALY_WINDOW = 30  # minutes of history to analyze
HISTORY_LEARN_DAYS = 7  # days of history for the heat-loss analysis
HEAT_LOSS_REF_DIFF = 35  # °F indoor-outdoor for the shown drop: same weather for every room and day


def _on_off(value):
    if value not in ("on", "off"):
        raise ValueError(value)
    return 1.0 if value == "on" else 0.0


def _history_series(entity_id, minutes, interval_min, convert=float):
    """entity_id's value every interval_min over the last `minutes`, read from
    HA's recorder. Each sample is the last numeric state at or before that
    time (like InfluxDB's fill(previous)); None before the first known value,
    so series for different entities over the same window stay index-aligned.
    Raises on a recorder error. The explicit await is required: pyscript does
    not await the executor Future by itself (probed live 2026-11-24, 7 days of
    one sensor = ~1500 rows, 0.05s)."""
    end = dt_mod.datetime.now(dt_mod.timezone.utc)
    start = end - dt_mod.timedelta(minutes=minutes)
    res = await _recorder_instance(hass).async_add_executor_job(
        _recorder_history.state_changes_during_period, hass, start, end,
        entity_id, True, False, None, True)
    pts = []
    for s in res.get(entity_id, []):
        try:
            pts.append((s.last_updated.timestamp(), convert(s.state)))
        except (TypeError, ValueError):
            continue  # unavailable/unknown: keep the previous value
    out = []
    i = 0
    last = None
    step = interval_min * 60
    t = start.timestamp() + step
    end_ts = end.timestamp()
    while t <= end_ts + 1:
        while i < len(pts) and pts[i][0] <= t:
            last = pts[i][1]
            i += 1
        out.append(last)
        t += step
    return out


def _learn_drift_rates():
    """How fast each room loses heat while the furnace and AC are off.

    For every stretch from 30 min after switch-off to the next start (at least
    30 min long): drop / (time x indoor-outdoor difference). The median over the
    last 7 days is the room's rate, in 1/h. Stretches where the room did not cool
    count too; leaving them out, or taking only the slow ones, skews the result."""
    step = 10
    minutes = HISTORY_LEARN_DAYS * 1440
    try:
        outdoor = _history_series(OUTDOOR_TEMP_ENTITY, minutes, step)
        heat = _history_series("switch.hvac_controller_heat", minutes, step, _on_off)
        cool = _history_series("switch.hvac_controller_cool", minutes, step, _on_off)
    except Exception as e:
        log.warning(f"keenect: heat loss analysis - history query failed: {e}")
        return {}
    n = min(len(outdoor), len(heat), len(cool))
    stretches = []
    begin = None
    for i in range(n):
        off = heat[i] == 0.0 and cool[i] in (0.0, None)
        if off and begin is None:
            begin = i
        if begin is not None and (not off or i == n - 1):
            if i - 1 - (begin + 3) >= 3:
                stretches.append((begin + 3, i - 1))
            begin = None

    sensors = {}
    for zone_name, zone in ZONES.items():
        sensors[zone_name] = zone["temp_sensor"]
    for zone_name, zone in PASSIVE_ZONES.items():
        sensors[zone_name] = zone["temp_sensor"]
    drift = {}
    for zone_name, temp_sensor in sensors.items():
        try:
            temps = _history_series(temp_sensor, minutes, step)
        except Exception as e:
            log.warning(f"keenect: heat loss history query failed for {zone_name}: {e}")
            continue
        loss = []
        gain = []
        for a, b in stretches:
            if b >= len(temps) or None in temps[a:b + 1] or None in outdoor[a:b + 1]:
                continue
            hours = (b - a) * step / 60.0
            diff = (sum(temps[a:b + 1]) - sum(outdoor[a:b + 1])) / (b - a + 1)
            if abs(diff) < 10:
                continue
            rate = (temps[a] - temps[b]) / (hours * diff)
            if diff > 0:
                loss.append(rate)
            else:
                gain.append(rate)
        drift[zone_name] = {
            "heat_loss": round(max(0, _median(loss)) * 1000, 1) if len(loss) >= 5 else 0,  # 1/1000 per hour
            "heat_gain": round(max(0, _median(gain)) * 1000, 1) if len(gain) >= 5 else 0,
            "loss_samples": len(loss),
            "gain_samples": len(gain),
        }
        task.sleep(0)  # let Home Assistant breathe between rooms
    return drift


def _drop_after(rate_milli, hours, diff):
    """°F lost in `hours` at an indoor-outdoor difference that shrinks as the room cools."""
    return diff * (1 - 2.718281828 ** (-rate_milli / 1000.0 * hours))


def _update_drift_sensors(drift):
    """Publish each room's temperature drop over 8 h without heat."""
    if not drift:
        return
    outdoor = _outdoor_temp()
    worst_zone = ""
    worst = 0
    for z, d in drift.items():
        if d["heat_loss"] > worst:
            worst_zone, worst = z, d["heat_loss"]
    for z, d in drift.items():
        display = z.replace("_", " ").title()
        zone = ZONES.get(z) or PASSIVE_ZONES.get(z)
        indoor = _float(zone["temp_sensor"]) if zone else None
        tonight = None
        if indoor is not None and outdoor is not None and d["heat_loss"]:
            tonight = round(_drop_after(d["heat_loss"], 8, indoor - outdoor), 1)
        if not d["heat_loss"]:
            label = "No data"
            icon = "mdi:help-circle"
        else:
            label = f"~{_drop_after(d['heat_loss'], 8, HEAT_LOSS_REF_DIFF):.0f}°F"
            icon = "mdi:thermometer-check"
            if z == worst_zone and len(drift) > 1:
                label = label + " (fastest)"
                icon = "mdi:thermometer-alert"
        state.set(f"sensor.keenect_drift_{z}", label, {
            "friendly_name": f"{display} 8 h drop without heat",
            "icon": icon,
            "drop_at_current_outdoor": tonight,
            "heat_loss_rate": d["heat_loss"],
            "heat_gain_rate": d["heat_gain"],
            "samples": d["loss_samples"] + d["gain_samples"],
        })
    state.set("sensor.keenect_drift", f"{len(drift)} rooms", {
        "friendly_name": "8 h drop without heat",
        "icon": "mdi:home-thermometer",
        "reference": f"{HEAT_LOSS_REF_DIFF}°F warmer inside than outside",
        "zones": drift,
    })


@time_trigger("cron(0 3 * * *)")
def daily_drift_analysis():
    """Daily overnight heat-loss (drift) analysis from HA recorder history."""
    try:
        drift = _learn_drift_rates()
        if drift:
            _st["zone_drift"] = drift
            _update_drift_sensors(drift)
            log.info(f"keenect: drift analysis complete - {drift}")
        else:
            log.warning("keenect: drift analysis found no data")
    except Exception as e:
        log.error(f"keenect: daily_drift_analysis crashed: {e}")


def _check_sensor_jumps(now):
    """Rooms whose sensor moved more than a room can. Returns zones without history."""
    unchecked = []
    for zone_name, zone in ZONES.items():
        try:
            temps = [v for v in _history_series(zone["temp_sensor"], 30, 5) if v is not None]
        except Exception as e:
            log.warning(f"keenect: anomaly history query failed for {zone_name}: {e}")
            temps = []
        if len(temps) < 4 or _zone_temp(zone) is None:
            unchecked.append(zone_name)
            continue
        change = temps[-1] - temps[-4]
        if abs(change) >= SENSOR_JUMP_F:
            _st["sensor_jumps"][zone_name] = {"at": now, "change": round(change, 1)}
    for zn in list(_st["sensor_jumps"].keys()):
        if now - _st["sensor_jumps"][zn]["at"] > SENSOR_JUMP_SHOW:
            _st["sensor_jumps"].pop(zn, None)
    return unchecked


def _detect_anomalies(now):
    """Returns (anomalies, unchecked): what is wrong now, and what could not be
    looked at, so the page never says OK about something nobody checked."""
    found = []
    unchecked = _check_sensor_jumps(now)
    for zn, jump in _st["sensor_jumps"].items():
        found.append({"zone": zn, "kind": "sensor",
                      "issue": f"sensor jumped {jump['change']:+.1f}°F in 15 min"})
    for zone_name, zone in ZONES.items():
        for vent_id in zone.get("vents", []):
            label = _state_or_none(f"sensor.keenect_vent_real_{_vent_suffix(vent_id)}")
            if vent_id in _st["vent_fault"] or label in ("OFFLINE", "STUCK"):
                found.append({"zone": zone_name, "kind": "vent",
                              "issue": f"vent {label if label in ('OFFLINE', 'STUCK') else 'not answering'}"})
    if not _st["hvac_on"]:
        return found, unchecked
    on_min = (now - _st["last_hvac_on_time"]) / 60.0 if _st["last_hvac_on_time"] else 0
    mode = _hvac_mode()
    for zone_name, tr in _st["eta_track"].items():
        zone = ZONES.get(zone_name)
        temp = _zone_temp(zone) if zone else None
        minutes = (now - tr["t"]) / 60.0
        if temp is None or tr["op"] not in ("HEATING", "COOLING") or min(minutes, on_min) < NOT_WARMING_MIN:
            continue
        gained = temp - tr["temp"] if tr["op"] == "HEATING" else tr["temp"] - temp
        if gained < NOT_WARMING_F:
            verb = "warming" if tr["op"] == "HEATING" else "cooling"
            found.append({"zone": zone_name, "kind": "room", "issue": f"not {verb} after {minutes:.0f} min"})
    try:
        dp = _median([v for v in _history_series(PRESSURE_DELTA_ENTITY, 5, 1) if v is not None])
    except Exception as e:
        log.warning(f"keenect: anomaly pressure query failed: {e}")
        dp = None
    if dp is None or _float(PRESSURE_DELTA_ENTITY) is None:
        unchecked.append("duct pressure")
    elif dp >= STRAIN_PRESSURE_HPA:
        found.append({"zone": "furnace", "kind": "furnace", "issue": f"duct pressure {dp:.1f} hPa"})
    if mode == "HEAT" and on_min >= NO_HIGH_FIRE_MIN:
        stage = _state_or_none(FURNACE_STAGE_ENTITY)
        if stage == "Low":
            found.append({"zone": "furnace", "kind": "furnace", "issue": f"still on low heat after {on_min:.0f} min"})
        elif stage != "High":
            unchecked.append("furnace stage")
    return found, unchecked


def _state_or_none(entity_id):
    try:
        return state.get(entity_id)
    except NameError:
        return None


@time_trigger("cron(*/5 * * * *)")
def check_anomalies():
    """Look for problems every 5 minutes, furnace running or not."""
    try:
        now = time_mod.time()
        if not _enabled():
            found, unchecked, summary = [], ["everything"], "Not checking (keenect is off)"
        else:
            found, unchecked = _detect_anomalies(now)
            names = [z.replace("_", " ") for z in unchecked]
            if found:
                summary = "; ".join([f"{a['zone'].replace('_', ' ')}: {a['issue']}" for a in found])
            elif unchecked:
                summary = f"Not checking: {', '.join(names)}"
            else:
                summary = "OK"
        icon = "mdi:alert-circle" if found else ("mdi:help-circle" if unchecked else "mdi:check-circle")
        state.set("sensor.keenect_anomalies", summary[:250], {
            "friendly_name": "HVAC Anomalies",
            "icon": icon,
            "anomalies": found,
            "unchecked": unchecked,
        })
        # Vents have their own phone alerts; a bell for the rest.
        bell = [a for a in found if a["kind"] != "vent"]
        if bell:
            for a in bell:
                log.warning(f"keenect: ANOMALY - {a['zone']}: {a['issue']}")
            persistent_notification.create(
                title="HVAC Anomaly Detected",
                message="\n".join([f"**{a['zone'].replace('_', ' ')}**: {a['issue']}" for a in bell]),
                notification_id="keenect_anomaly",
            )
        else:
            persistent_notification.dismiss(notification_id="keenect_anomaly")
    except Exception as e:
        log.error(f"keenect: check_anomalies crashed: {e}")


def _control_lost():
    """What is missing to run the furnace in the current mode, or None."""
    mode = _hvac_mode()
    if mode not in ("HEAT", "COOL", "OFF"):
        return f"the heating mode is {mode}"
    needed = ["bypass"]
    if mode == "HEAT" or _st["main_state"] == "HEATING":
        needed.append("heat")
    if mode == "COOL" or _st["main_state"] == "COOLING":
        needed.append("cool")
    for name in needed:
        if _relay_state(name) not in ("on", "off"):
            return f"Home Assistant cannot reach the furnace controller ({name} switch)"
    return None


def _heartbeat_hold_reason(now):
    """Why the ESP32 should stop trusting keenect, or None if all is well."""
    lost = _control_lost()
    if lost:
        if _st["relays_lost_since"] is None:
            _st["relays_lost_since"] = now
        if now - _st["relays_lost_since"] >= RELAYS_LOST_SECONDS:
            return lost
    else:
        _st["relays_lost_since"] = None
    age = now - _st["last_eval_ok"]
    if age > EVAL_STALE_SECONDS:
        return f"no completed evaluation for {age / 60:.0f} min"
    if all([_zone_temp(z) is None for z in ZONES.values()]):
        if _st["temps_lost_since"] is None:
            _st["temps_lost_since"] = now
        if now - _st["temps_lost_since"] >= TEMPS_LOST_SECONDS:
            return "all room temperatures are missing or frozen"
    else:
        _st["temps_lost_since"] = None
    return None


@time_trigger("period(now, 60s)")
def keenect_heartbeat():
    """Publish MQTT heartbeat with HVAC state for ESPHome sync on boot.

    Held back when keenect cannot control the house (2.6.23): after 5 min
    without it the ESP32 enters bypass and the backup thermostat takes over.
    The ESP32 leaves that bypass by itself when the heartbeat returns. Never
    held while keenect is disabled or the mode is OFF: no heat is wanted then."""
    import subprocess
    enabled = _enabled()
    reason = _heartbeat_hold_reason(time_mod.time())
    if reason and enabled and _hvac_mode() != "OFF":
        log.error(f"keenect: heartbeat held - {reason}")
        if not _st["heartbeat_held"]:
            _st["heartbeat_held"] = True
            try:
                persistent_notification.create(
                    title="Keenect: NOT IN CONTROL",
                    message=f"Heartbeat stopped: {reason}. The ESP32 hands over to the "
                            f"backup thermostat within about 5 minutes.",
                    notification_id="keenect_heartbeat_held")
            except Exception:
                pass
        return
    if _st["heartbeat_held"]:
        _st["heartbeat_held"] = False
        log.warning("keenect: heartbeat resumed")
        try:
            persistent_notification.dismiss(notification_id="keenect_heartbeat_held")
        except Exception:
            pass
    mode = _hvac_mode()
    # The lockout may have come up since the last evaluation: no restart then either.
    cool_ok = not _st["stop_wanted"] and not (_relay_last("cool") == "off" and _cool_locked_out())
    payload = json_mod.dumps({
        # Never ask for heat/cool while disabled or in another mode, whatever
        # main_state says: it stays HEATING when the shutoff could not be sent.
        "heat": enabled and _st.get("main_state") == "HEATING" and mode == "HEAT" and not _st["stop_wanted"],
        "cool": enabled and _st.get("main_state") == "COOLING" and mode == "COOL" and cool_ok,
        "fan": (enabled and _st.get("hvac_on", False)) or _st.get("recirc_active", False) or _circ_enabled(),
    }, separators=(',', ':'))
    # Not retained (2.6.23): the broker used to replay the last heartbeat to an
    # ESP32 that rebooted or reconnected while HA was down or the heartbeat was
    # held, which ended the bypass and could turn heat on with nobody in
    # control. The ESP32 now waits up to 60s for a live one instead.
    try:
        if not _st["heartbeat_unretained"]:
            # Delete the copy older versions left on the broker. The ESP32
            # ignores the empty payload (not JSON).
            mqtt.publish(topic="keenect/heartbeat", payload="", qos=1, retain=True)
            _st["heartbeat_unretained"] = True
        mqtt.publish(topic="keenect/heartbeat", payload=payload, qos=1, retain=False)
    except Exception:
        try:
            task.executor(subprocess.run,
                          ["mosquitto_pub", "-h", "192.168.1.10", "-t", "keenect/heartbeat",
                           "-m", payload, "-q", "1"],
                          timeout=5)
        except Exception as e:
            log.warning(f"keenect: heartbeat publish failed: {e}")


@state_trigger("switch.hvac_controller_bypass")
def on_bypass_change(**kwargs):
    """React immediately when ESP32 bypass switch is toggled on or off."""
    try:
        bypass_on = _relay_state("bypass") == "on"
        log.info(f"keenect: ESP32 bypass {'engaged' if bypass_on else 'cleared'}")
        _eval_master()
    except Exception as e:
        log.error(f"keenect: on_bypass_change crashed: {e}")
