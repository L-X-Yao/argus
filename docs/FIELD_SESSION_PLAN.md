# Field validation plan, 2026-11-26

The next milestone is the first flight of Argus: a full ground calibration, then takeoff, RTL and a short mission on a real vehicle. This plan covers the work around that session; the flight procedure itself, with the roles and the abort calls, is in [FLIGHT_TEST.md](FLIGHT_TEST.md). The formal test plan, with test items and entry and exit criteria, is [FIELD_TEST_PLAN.zh.md](FIELD_TEST_PLAN.zh.md) (Chinese).

## Goal

Move v3.16.10 from bench-verified to verified in flight, and write the result back to [VERIFICATION.md](VERIFICATION.md). v3.16.11 releases the commits already merged into `main` after the field record is written; a software defect the session finds is fixed and added to it.

## Baseline (2026-12-01)

| Item | Value |
| --- | --- |
| Release | v3.16.10, installed on the field computer |
| Parameter pack | data-v2026.11.6 |
| Code | `main` at the code baseline `0abfe2a`, 16 commits after the release tag `3164a84`; later commits are docs-only. The field computer runs v3.16.10, not `main`. The unreleased commits are the video and gimbal residuals, the Tauri cleanup, the brand, and the multi-FC wording |
| Verified on hardware | arm, disarm and mode; parameters; mission round trip; log download; firmware flash; motor test; gyro and baro calibration; LOG_ERASE over the backend link |
| Not verified | takeoff, RTL and mission start; accelerometer, compass and level calibration; LOG_ERASE and motor test over WebSerial; other vehicles; RTK, gimbal, camera and ADS-B |

## Phases

### P0 Preparation (no vehicle)

1. Check the field computer: the Settings page shows 3.16.10, the parameter pack is data-v2026.11.6, and `logs/` is writable.
2. Work through the "Release check at v3.16.10" section of [FLIGHT_TEST.md](FLIGHT_TEST.md#release-check-at-v31610): version, parameter pack, aliases, offline descriptions, the gyro and baro runs, and the log list.
3. Re-check the five calibration flows in the panel against the controller firmware in use.
4. Prepare the field record sheet and the evidence list (tlog, screenshots, spotter notes). The filled record stays local; it never goes into the repository.
5. Add the ground calibration steps and abort conditions to FLIGHT_TEST.
6. Equipment: field computer, USB data cable, charged flight battery, level surface, an outdoor calibration spot away from steel.

### P1 Ground calibration (D-1; vehicle and site; no pilot)

The order, completion signals and abort conditions are in the "Ground calibration session" section of [FLIGHT_TEST.md](FLIGHT_TEST.md#ground-calibration-session). In short: gyro, accelerometer (six positions), level, compass (outdoors, away from metal), barometer, then RC only if a receiver is fitted.

- Do not combine P1 with P2. A first flight with freshly calibrated sensors adds a variable nobody can interpret. Recommended: separate days; if both happen on one day, power-cycle the vehicle and complete the P1 checks before the flight.
- Acceptance: every calibration ends on the controller's own acknowledgement or message; every compass reports success and the result is accepted before the reboot; parameters are read and backed up; the calibration rows of VERIFICATION.md get the date and what was seen.

### P2 First flight (D; pilot and spotter)

Follow the "First field flight" and "Abort" sections of [FLIGHT_TEST.md](FLIGHT_TEST.md): a 3D fix and a healthy EKF, takeoff at 10 m, hover, RTL; then a three-waypoint mission, RTL at the second waypoint, the flight summary and clearing the mission.

Evidence: the tlog, the event log, screenshots and the spotter's notes. Keep board names, firmware names, locations and serial numbers out of the repository.

### P3 Wrap-up and release decision (T+1)

| Result | Action |
| --- | --- |
| No software defect | Update the documents (VERIFICATION, the README status wording, the project log); then release v3.16.11 with the commits already merged into `main`; no new code |
| Software defect | Fix through the six-step flow: code review by argus-kimi, evidence audit by argus-step, a fail-first test, the full gate; v3.16.11 carries the fix and the already-merged commits |
| Feature gap | Record it; a separate decision, not part of this batch |

### P4 Deferred items (not part of this batch)

| Item | Trigger |
| --- | --- |
| Native-speaker review | A native speaker is available; the kit is in the data repository `docs/native-review/` |
| Windows code signing | Distribution outside the maintainer's own computers |
| ArduPilot GCS list entry | A real flight record exists after P2 |
| Upstream confirmation of the PSC alias rename group | The ArduPilot maintainers answer |

## Roles

| Role | Responsibility |
| --- | --- |
| Maintainer | Date, site, aircraft and pilot; flight authority; approve the documents |
| argus-ds (integrator) | P0, step guidance, log analysis, integration and release |
| argus-kimi | Code review of a fix batch |
| argus-step | Evidence audit of the flight logs and the verification rows |

## Inputs needed before P1

1. Date, site, aircraft and pilot.
2. Link for the session: backend serial (recommended; the backend records a tlog by itself) or WebSerial.
3. Whether P1 and P2 are on separate days (recommended) or one.
