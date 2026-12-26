# Changelog

## 0.6.9

### Added

- A **Clear override** button for each light, disabled by default, ends that light's
  manual override without touching the others.

### Changed

- Per-light entities are removed when their light leaves the setup, including ones left
  over from before this version. Lights that join later get all of theirs without a
  reload.

### Fixed

- Renaming a setup renames its device and the names in the logbook. Entity IDs stay the
  same.
- A live preview interrupted by a lost connection resumes with the panel's latest
  settings. Before, it went back to the ones it started with, or kept running while the
  panel showed it as ended.

## 0.6.8

### Changed

- Changing a setup's brightness or color temperature range, or a per-light limit, updates
  the lights right away. Before, they waited for the next periodic update.
- When a light turns on, only that light is updated. Before, every lit light in the setup
  was sent its values again.

## 0.6.7

### Changed

- For dates without a sunrise or sunset, the panel and the browser simulator center the
  day on solar noon instead of 12:00, as the lights already did.

### Fixed

- A live preview at 0% brightness no longer turns lights off and leaves them off when it
  ends. They stay on at 1% during the preview.
- The logbook no longer says a light is controlled when it turns on while its setup is
  disabled.
- In places with polar night or midnight sun, the curve could be 12 hours off for a few
  hours around the last sunset or sunrise before it.

## 0.6.6

### Fixed

- With **Transition when light turns on** off, a light turned on at a chosen brightness
  or color keeps it until it is turned off. Before, the next periodic update replaced it.
- With that switch off, turning on a light that reports in steps, such as a ZHA group,
  from a dashboard no longer marks it as manually overridden.

## 0.6.5

### Fixed

- With split brightness/color updates on, a newer update, such as bedtime, is no longer
  followed by the older update's color temperature.
- Turning a setup off no longer cancels a script or automation that is waiting for
  **Clear overrides and update** to finish.
- A boost restored after a restart or reload no longer sends one update with the setup's
  original ranges before the saved ones load.
- A per-light limit follows the setup's value until you set it. Before, enabling one
  fixed it at the value it showed after the next reload.
- Color temperature targets stay within the range each light supports, so a light that
  reports its own limit late is no longer marked as manually overridden.

## 0.6.4

### Changed

- A light that reports "on" first and its brightness a moment later is now adapted when
  a user turns it on at a chosen level, as other lights already were. Before, it kept
  that level and showed as manually overridden.

### Fixed

- Turning on a ZHA group, or another light that reports in steps, from a dashboard no
  longer marks it as manually overridden.
- Choosing a color on a light that only has color modes is now a manual override.
  Before, a later update replaced the color.
- Manual overrides survive a light becoming unavailable for a while, a reload of the
  setup, and a restart, as long as the light comes back as it was left.
- A light that never answers a command no longer stops the setup's periodic updates.

## 0.6.3

### Fixed

- Setting a light to a color without changing its brightness, for example from an
  automation, is a manual override again. Since 0.6.2 it was ignored unless a user made
  the change, and a later update could turn the light white. The same applies to a
  light changing from a color to a different white.

## 0.6.2

### Fixed

- ZHA group lights were marked as manually overridden although nobody touched them.
  Reports without a user are no longer overrides when they arrive between the light
  turning on and its first adapting command, when a brightness or color temperature
  appears or disappears, or when the light settles at the value last sent after the
  transition window has passed. Changes made by a user are still overrides.

## 0.6.1

### Changed

- Setups no longer update all at once: each setup's periodic update gets a fixed
  offset within its interval, which spreads Zigbee traffic.

## 0.6.0

### Added

- A `periodic_lights/simulate` WebSocket command that returns a day of curve values and
  light targets for a setup, a light, or default settings, with optional changes and any
  date. It uses the same calculations as the lights and sends nothing to them. See
  [WebSocket commands](docs.md#websocket-commands).
- A **Periodic Lights** sidebar page for administrators that shows what a setup would
  send over a day while you try other settings, a light, or a date.
  See [Simulator panel](docs.md#simulator-panel).
- A `periodic_lights/setups` WebSocket command that lists the loaded setups and their
  lights.
- A live preview switch on the sidebar page. While it is on, the setup's lights follow
  the page's settings; turning it off or leaving the page puts them back. Nothing is
  saved. See [Live preview](docs.md#live-preview).
- **Save to setup** on the sidebar page stores its ranges, curves, and update switches
  in the setup through the setup's own controls, with one light update at the end. See
  [Saving to a setup](docs.md#saving-to-a-setup).
- **New setup** on the sidebar page creates a setup for the lights you pick, with the
  page's settings, through the usual config flow. See
  [Creating a setup from the panel](docs.md#creating-a-setup-from-the-panel).

## 0.5.3

### Changed

- Attributes that change with almost every update are no longer saved to the recorder.
  Each state of the desired brightness and color temperature sensors, the per-light
  adaptation sensors, and the **Enabled** switch used to store a new set of attributes,
  which made these entities some of the largest writers to the database. The attributes
  still appear on the live state, in the UI, and in templates:
  - Desired-value sensors: `phase`, `shaped_pct`, `sunrise`, `sunset`, `midday`,
    `night_midpoint`.
  - Adaptation sensors: `target_brightness_pct`, `target_color_temp_kelvin`,
    `last_command_sent`.
  - Enabled switch: `controlled_lights`, `controlled_light_names`.

  History recorded before this release keeps these attributes until it is purged.

## 0.5.2

### Fixed

- A light turned on with a specific brightness could still end up adapted but marked as
  manually overridden, about one transition time after it turned on. Lights that hold
  back status reports during a transition can report the level of the original turn-on
  when the transition ends, and that report was taken for a manual adjustment. Reports
  from the light itself are no longer judged while a turn-on settles (the transition
  time plus two seconds). Changes a user makes from Home Assistant in that time are
  still overrides.

### Added

- A `PL OVERRIDE DETECTED` debug log line for each detected override, with the values
  before and after and what the integration expected.

## 0.5.1

Version numbers in this file now match the release tags. `manifest.json` had fallen
behind them and is back in step from this release.

### Fixed

- Reloading a setup or changing its options no longer logs "Unable to remove unknown
  job listener" twice.
- Per-light entities are named after the light even when it has no state yet at
  startup. Names such as "Hallway light.back_hallway adaptation" became
  "Hallway Back Hallway adaptation". The name comes from the light's state, or from the
  entity and device registries until the state appears. Entity IDs are unchanged.
- Turning a light on with a specific brightness could leave it at the curve's
  brightness but marked as manually overridden. A report that arrives while the
  integration's own command is still being carried out is no longer judged as a manual
  adjustment. The light is adapted and stays adapting, as "Transition when light turns
  on" intends.
- Entity names no longer repeat the setup name. New entities were created with IDs such
  as `switch.dining_room_dining_room_boost`; they are now created as
  `switch.dining_room_boost`. Unique IDs are unchanged, so existing entities keep
  their IDs, history, labels and customizations. Entities that already have a doubled
  ID keep it until you rename them: open the setup's device page, choose the three-dot
  menu, and select **Recreate entity IDs**. Update any dashboards or automations that
  use the old IDs afterwards.
- Entity names use sentence case, for example "Boost duration".

### Changed

- Internal changes toward the Home Assistant quality scale's Bronze tier: runtime state
  lives in `ConfigEntry.runtime_data`, entities share one base class, and the config and
  options flows are fully covered by tests that run inside Home Assistant.
- The setup form no longer carries range checks that its number fields already enforce.
- The README explains how to remove the integration.
- The Home Assistant test suite runs in CI against 2026.8.0 and 2026.10.4, with the
  test harness pinned.

## 0.5.0

### Added

- Choose several areas for a setup, combine areas with labels (a light in a chosen area
  or with a chosen label, or only lights that have both), and exclude areas or labels.
  Setups with a single area keep working unchanged.

## 0.4.0

### Added

- Boost: temporarily follow a different shaping function and parameter, for example to
  brighten the evening when guests arrive. Lights keep adapting, transitioning and
  respecting overrides. Boost ends after a set duration (default 120 minutes) or when
  turned off, and resumes after a restart if it hasn't ended.

## 0.3.3

### Fixed

- A light that doesn't respond (for example, a Zigbee bulb switched off at the wall) no
  longer aborts the update. The other lights are still adapted, the failed light is
  retried on the next update, and the failure is logged once as a warning, then at
  debug level while the same light keeps failing. Previously the error stopped the
  remaining lights from updating and appeared as "Task exception was never retrieved".
- Any other unexpected error during an update is logged with the setup's entry id
  instead of escaping from a background task.
- Device lookups use the device registry's `async_get`, replacing a mapping lookup that
  Home Assistant deprecates and will remove in 2027.9.
- The debounce delay setting now works. Lights that turn on together, for example from
  a scene, are adapted in one update instead of one update per light.
- Lights added to or moved into a configured area are picked up without reconfiguring.
- Config flow error messages match the checks they report, and the setup form accepts
  transition times up to 600 seconds like the Transition control.

### Added

- Select lights by label, in addition to area and individual lights.

### Changed

- Requires Home Assistant 2026.8.0 or newer. The integration relies on the Pillow
  version that Home Assistant ships and no longer lists Pillow as a requirement.
