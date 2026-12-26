# Repository guidance

## Project

Periodic Lights is a custom Home Assistant integration for solar-synchronized
brightness and color temperature. Its domain is `periodic_lights`. Read `README.md`
for the overview and `docs.md` for configuration and behavior details.

## Code map

All integration code lives in `custom_components/periodic_lights/`:

- `__init__.py`: config-entry lifecycle, runtime state, scheduling, light listeners,
  and manual override detection.
- `config_flow.py`: setup/options UI.
- `light_selection.py`: on/off-only filtering, `SelectionRules` (areas, labels,
  match mode, exclusions), and resolving an entry's lights. Shared by setup, the
  registry refresh, and the config flow. Older entries store a single `area_id`.
- `update_schedule.py`: each setup's fixed offset within its update interval, from a
  stable hash of the entry ID, and the next clock-aligned update time.
- `light_control.py`: eligibility, per-light targets, batching, split commands,
  redundant-command suppression, and Layered Lights ownership.
- `light_state.py`: reading brightness, color temperature, and color from light states,
  and comparing them with a target or with saved values.
- `turn_on_level.py`: whether the action that turned a light on asked for a level, from
  Home Assistant's `call_service` events matched by context.
- `curve_math.py`, `solar_curve.py`, `curve_model.py`: shaping functions, solar
  timing, and shared timestamp-based curve evaluation.
- `temperature_curve.py`, `temperature_entities.py`: independent temperature
  settings and their restore-capable controls.
- `boost.py`: boost state and `effective_settings`, which applies a live preview's
  settings and swaps in the boost shape. Live targets, diagnostics, and the preview
  image all read settings through it.
- `boost_control.py`: starting, stopping, expiring, and restoring boost.
- `sensor.py`: desired-value and per-light adaptation diagnostics.
- `image.py`, `preview.py`: native image entity and cached PNG curve rendering.
- `simulation.py`: a day of curve values and light targets from a settings snapshot,
  using `light_targets` so it matches what live control sends.
- `live_preview.py`: live preview sessions, which make a setup's lights follow the
  panel's settings, with spaced commands and a restore when the preview ends.
- `settings_apply.py`: saving panel settings to a setup through its control entities,
  with light updates held until the last one, and creating a setup through the config
  flow before saving to it.
- `websocket.py`: the `periodic_lights/setups`, `periodic_lights/simulate`, live
  preview, `periodic_lights/apply`, and `periodic_lights/create` commands, registered in
  `async_setup`.
- `panel.py`, `panel/periodic-lights-panel.js`: the admin sidebar panel. The panel
  draws only what the WebSocket commands return; keep curve math out of it.
- `switch.py`, `number.py`, `select.py`, `time.py`, `button.py`: user controls.
- `runtime.py`: accessors for each setup's state, stored in `entry.runtime_data`.
  Do not put state in `hass.data`.
- `entity.py`: `PeriodicLightsEntity`, the base for every platform's entities, and adding
  and removing per-light entities as lights join and leave. A new per-light entity's
  unique ID must match `_LIGHT_UNIQUE_ID` there, or it is not removed with its light.
- `const.py`: shared keys, defaults, platform list, and dispatcher signals.
- `strings.json`, `translations/en.json`: UI strings and state translations.
- `manifest.json`: integration metadata and runtime dependencies.

`simulator/index.html` is a standalone browser simulator served by GitHub Pages. It
reimplements the curve math in JavaScript; keep it in step with the Python modules.

`hacs.json` contains HACS metadata. Source artwork is in `assets/images/`; packaged
brand images are in `custom_components/periodic_lights/brand/`.

## Behavior to preserve

- Adapt only lights that are on and eligible. Recheck eligibility before sending
  delayed split commands; a light may have been switched off or control disabled.
- Keep periodic scheduling independent of sensor entities. Clean up timers,
  listeners, and pending updates when an entry unloads.
- Respect manual overrides. Distinguish expected transition reports from external
  adjustments without disabling detection throughout repeated transitions.
- A light is adapted as it turns on, even if the turn-on asked for a level. Reports
  without a user context are not judged while our own service call is in flight, or
  during the window of the one command that follows a turn-on. Do not widen that to
  other commands; reports with a user context are always overrides, except reports that
  carry the turn-on's own context before that first command.
- With "Transition when light turns on" off, a turn-on that asks for a level the setup
  controls is an override; any other turn-on waits for the next periodic update.
- An override survives a dropout, reload, or restart if the light comes back with the
  values it had. The master switch stores them as extra restore data.
- Keep the brightness and temperature curves independent when separation is on;
  retain linked behavior by default. Preserve bedtime and per-light range handling.
- Keep live targets, diagnostics, and previews consistent through shared calculation
  functions. The preview shows the configured schedule, not a prediction of manual
  overrides or whether lights will be on.
- Deduplicate rounded targets per light and per channel. Forced updates bypass the
  cache. Cache only successful service execution, preserve retries after failures,
  and invalidate cached values when the control session changes. A completed service
  call is not proof that the physical bulb applied the command.
- A forced update supersedes any update still under way, but only for the lights it
  covers: a turn-on updates just the lights that turned on. Updates run in their own tasks,
  so cancelling them never cancels the caller, which may be a user's script.
- Send nothing while entities restore their values; a forced update requested then runs
  once all platforms are set up.
- During a live preview, brightness targets stay at 1% or more. A light the preview
  turned off could not be restored, because lights that are off are not adapted.
- Do not advance last-command timestamps or extend expected-change windows for
  commands that were skipped.
- Preserve Layered Lights group ownership across entries: suppress physical-member
  commands while their group is selected and suspend adaptation during group preview.
  Keep the `controlled_by_group` and `group_preview` diagnostic states accurate.
- Preserve stable entity unique IDs and restored settings. Changes to stored config
  must account for existing installations.

## Implementation

Use Home Assistant's async APIs and existing dispatcher/lifecycle patterns. Keep
blocking work, including image rendering, off the event loop. Add shared constants
rather than introducing inconsistent runtime keys. Update both English string files
when changing translated UI text.

Keep changes scoped to the requested behavior. Add regression tests for changes to
light commands, timing, persistence, overrides, or interactions between features.
Avoid unrelated formatting changes in existing files.

## Validation

Run these commands from the repository root for Python behavior changes:

```bash
python -m unittest discover -s tests -p 'test_runtime*.py'
ruff check --select E9,F821,F822,F823 custom_components tests
git diff --check
```

For changes to the config or options flow, setup, unload, or entity registration,
also run `pytest` (the `tests/live/` suite). It needs
`pytest-homeassistant-custom-component` in a virtual environment and runs inside a
real Home Assistant instance. Keep `config_flow.py` at full coverage there.

`tests/runtime_support.py` loads production modules against a minimal mocked Home
Assistant boundary. Extend the mocks when new API boundaries are needed. Preview
tests require Pillow. Home Assistant ships Pillow, so `manifest.json` must not list it;
hassfest rejects requirements that Home Assistant already provides.
Passing these tests does not establish live Home Assistant compatibility. Report
that distinction and any checks you could not run.

`tests/test_curve_script.py` is a plotting utility, not the runtime regression suite;
its neighboring `tests/curve_math.py` is not the production math module. Test actual
integration calculations rather than relying on the plot script.

For preview changes, also render and inspect a sample PNG. For panel changes, run
`node --check` on the panel module and try the panel in a browser against a running Home
Assistant; the test suites do not load the frontend. For documentation-only
changes, check local links, heading anchors, image paths, and whitespace; a full
runtime test run is unnecessary.

## Writing style

If the humanizer skill is installed, always use it for documentation you write or
edit in this repository and for communication with the user in the console,
including summaries, reports, and review findings.

## Documentation

Keep `README.md` concise: overview, installation, and basic usage. Put configuration
tables, detailed behavior, dashboard examples, and development notes in `docs.md`.
Update links when moving sections. Keep source and packaged branding copies in sync
when changing artwork. Do not add new dependencies or raise version requirements
solely for documentation or asset packaging.
