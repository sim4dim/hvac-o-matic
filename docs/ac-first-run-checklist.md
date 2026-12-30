# AC first-run checklist (spring)

The AC fixes of 2026-12-30 (keenect 2.8.5 to 2.8.8, controller firmware of the same day) are
tested in simulation only: it was too cold to run the compressor. Do this on the first day
above about 65°F outside, with someone at home. Takes about an hour.

Before:
- [ ] `sensor.weewx_outdoor_temperature` moves and matches the weather; `input_number.cool_lockout_temp` is 50 (a restart of Home Assistant resets it to 50).
- [ ] New filter; all vents answer (`sensor.keenect_vent_real_*`); no HVAC alerts open.
- [ ] Offline tests still pass: `python3 ha/tests/sim_vents.py` and `esphome/tests/test_controller.py`.

Run:
1. [ ] Mode COOL, one room 2°F below its temperature: AC on within 15 s, only that room's vents open, fan on.
2. [ ] Supply air falls to 50-60°F within 10 min and stays above 38°F. Duct pressure below 2.0 hPa.
3. [ ] Raise the setpoint after 5 min: AC off at once, vents close about 3 min later. Listen for whistling (the cooling blower stops after about 45 s, so 3 min is long enough).
4. [ ] Lower it again right away: AC starts 5 min after it stopped, not earlier. No relay clicking meanwhile.
5. [ ] While it runs, press Restart on the HVAC Controller: Pearl for up to a minute, then at least 5 min off, then AC again. **Set the Pearl to OFF first**, else it may start the AC itself.
6. [ ] Mode HEAT, then COOL again: the old mode stops at once, the new one waits 2 min (heat) or 5 min (AC).
7. [ ] Pearl back to its normal setting, mode as wanted.

Not to be forced on purpose: coil freeze, dead supply sensor, overheat and pressure shutdown.

Background: `.claude/reviews/1/` (review, answers, recheck) and the version notes at the top of `ha/pyscript/keenect_ha.py`.
