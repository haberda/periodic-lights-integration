# Periodic Lights documentation

[Back to the overview and installation guide](README.md)

- [Configuration](#configuration)
- [Shaping functions](#shaping-functions)
- [Daily curve preview](#daily-curve-preview)
- [Simulator panel](#simulator-panel)
- [Per-light adaptation diagnostics](#per-light-adaptation-diagnostics)
- [Separate temperature curve](#separate-temperature-curve)
- [Periodic update timing](#periodic-update-timing)
- [Avoiding redundant light commands](#avoiding-redundant-light-commands)
- [Development](#development)

## Configuration

All parameters are accessible through the built-in config flow and the entities created under your device.

### Initial setup options

| Parameter | Description |
|----------|-------------|
| **Setup Name** | A friendly name for the lighting setup. |
| **Areas (optional)** | Adds the lights in one or more HA areas. A light's area is its own, or its device's if it has none. |
| **Labels (optional)** | Adds lights that have any of the selected labels, on the light itself or on its device. This is how Home Assistant resolves a label target in a service call. |
| **When both areas and labels are chosen** | **Any** includes a light that is in a chosen area or has a chosen label. **All** includes only lights that are in a chosen area and have a chosen label. See [Choosing lights with areas and labels](#choosing-lights-with-areas-and-labels). |
| **Exclude areas (optional)** | Leaves out lights in these areas, even if a label includes them. |
| **Exclude labels (optional)** | Leaves out lights with these labels, even if an area includes them. |
| **Include hidden lights from areas and labels** | Includes hidden light entities when collecting area and label lights. |
| **Additional lights (optional)** | Individual lights to include. These are always included, regardless of the exclusions. |
| **Minimum Brightness (%)** | Lowest brightness curve value. |
| **Maximum Brightness (%)** | Highest brightness curve value. |
| **Minimum Color Temperature (K)** | Warmest kelvin. |
| **Maximum Color Temperature (K)** | Coolest kelvin. |
| **Update Interval (s)** | How often to push updates to lights. |
| **Transition Time (s)** | How long lights fade when updated. |
| **Debounce Delay (s)** | How long to wait after a light turns on before adapting. Lights that turn on within this window (for example, from a scene) are adapted together in one update. Default 0.3 s; 0 adapts each light immediately. |

### Choosing lights with areas and labels

Areas, labels, the match setting, and the exclusions combine into one rule. The
examples use a `lamps` label on every lamp in the house.

| Goal | Areas | Labels | Match | Exclude |
|------|-------|--------|-------|---------|
| Every light in two rooms | Living room, Kitchen | | Any | |
| Only the lamps in two rooms | Living room, Kitchen | lamps | All | |
| Every light in two rooms, plus every lamp in the house | Living room, Kitchen | lamps | Any | |
| Two rooms without their lamps | Living room, Kitchen | | Any | Labels: lamps |
| Every lamp except the bedroom's | | lamps | Any | Areas: Bedroom |

- With only areas or only labels chosen, the match setting makes no difference.
- Exclusions apply to lights found through areas and labels. Lights listed under
  **Additional lights** are always included.
- Lights that only support on/off are skipped.
- Membership is re-checked a couple of seconds after lights or devices are added,
  removed, relabeled, or moved between areas, so no reconfiguration is needed.
- Setups created before multiple areas were supported keep their single area and
  their lights. They behave as before until you change the options.

### Controls and entities

When setup completes, you get multiple controls grouped under one device:

Entities are named after their function, and Home Assistant adds the setup name in
front, for example `switch.dining_room_boost`. Versions before 0.5.1 could create IDs
with the setup name repeated. Existing IDs are never changed automatically; to
rename them, open the setup's device page, choose the three-dot menu, and select
**Recreate entity IDs**, then update dashboards and automations that use the old IDs.

#### Switches

| Entity | Function |
|--------|----------|
| **Enabled** | Master enable/disable for the entire setup. |
| **Brightness Updates** | Toggles brightness control. |
| **Color Temperature Updates** | Toggles CT control. |
| **Bedtime** | When on, forces all lights to minimum brightness & CT. |
| **Boost** | Temporarily follows the boost shape. See [Boost](#boost). |
| **Transition When Light Turns On** | If enabled, newly turned-on lights immediately transition to current curve values. This applies even when the turn-on asked for a specific brightness or color temperature; see [Turning a light on at a chosen level](#turning-a-light-on-at-a-chosen-level). |
| **Use Fixed Minimum Time** | If enabled, uses the time set in the Fixed Minimum Time entity to set a fixed minimum point. Using this feature disables solar based curve calculation so the light parameters will not vary with the season. |

#### Number inputs

These are editable anytime:

| Entity | Purpose |
|--------|---------|
| Min/Max Brightness | Global brightness range. |
| Min/Max Color Temp | Global kelvin range. |
| Update Interval | Adjust how often lights update. |
| Transition Time | Set fade time when applying changes. |
| Shaping Parameter | Parameter controlling the shaping function behavior. |
| Boost Shaping Parameter | Shaping parameter used while boost is on. Default 0.3. |
| Boost Duration | Minutes boost stays on. Default 120; 0 keeps it on until turned off. |

Each configured light also gets **per-light**:

- Min Brightness
- Max Brightness
- Min Kelvin
- Max Kelvin
- Clear Override, a button that ends the light's manual override and updates only that
  light

These start disabled but can be enabled via Entity Registry. Each limit shows and follows
the setup's value until you set it. Once set, the light keeps its own limit, even if it
equals the setup's. Limits saved by versions before 0.6.5 count as set only if they
differ from the setup's value.

Color temperature targets also stay within the range the light itself reports.

A light that leaves the setup loses its per-light entities a few seconds later, including
the **Adaptation** sensor. A light that joins gets them without a reload.

#### Shaping function select

| Entity | Options |
|--------|---------|
| **Shaping Function** | Gamma Sine, Time-Warped Sine, Triangular, Eased Triangular |
| **Boost Shaping Function** | Same options; used while boost is on. Default Gamma Sine. |

## Shaping functions

Below are the shaping functions available to the user. The shape parameter can be changed by the number input in the setup’s controls.

The [online simulator](https://haberda.github.io/periodic-lights-integration/simulator/)
draws the daily curve for any location and date with your own settings. Its **Copy
link to these settings** button gives a link that reopens the same curve.

<img src='assets/images/curves_param_2.png' width=800>

### Gamma Sine (default)

**Formula:** `sin(x) ^ γ`, normalized to 0–1.

- γ = 1 → standard half-sine (baseline reference)
- γ > 1 → sharper midday peak, flatter edges
- γ < 1 → smoother rise and fall

**Best for:** natural, smooth circadian behavior.

### Time-Warped Sine

Applies a nonlinear “speeding up / slowing down” of time before applying a sine curve.

Produces a curve that:

- Rises more slowly in the morning
- Peaks later than other curves
- Rapid slope towards minimum time

**Best for:** dim morning behavior with plenty of light in the evening. Great for kitchens.

### Triangular (Linear)

A straight linear rise from minimum to maximum, then linear fall back down. This is not shaped by the shaping variable.

**Best for:**

- Maximum predictability

### Eased Triangular

A triangular linear shape, but corners softened with an S-curve easing.

**Best for:**

- Linear-like behavior
- But smoother, less abrupt transitions

### Shaping parameter examples

Shaping parameter 1:

<img src='assets/images/curves_param_1.png' width=800>

Shaping parameter 1.5:

<img src='assets/images/curves_param_1_5.png' width=800>

Shaping parameter 2:

<img src='assets/images/curves_param_2.png' width=800>

## Turning a light on at a chosen level

With **Transition When Light Turns On** enabled, a light is moved to the curve as soon
as it turns on. A turn-on that asks for a level, such as 20% from a dashboard or an
automation, is treated the same way: the light comes on and is then adapted. It is not
counted as a manual override.

- To keep the level you asked for, turn **Transition When Light Turns On** off, or
  adjust the light after it is on. With the switch off, a turn-on that asks for a
  brightness or color is a manual override from the start, whether it comes from a
  person, an automation, a scene, or a light group. A turn-on that asks for neither is
  adapted at the next periodic update. A choice the setup does not control, such as a
  color when **Color temp updates** is off, does not count.
- An adjustment to a light that is already on is a manual override. The light keeps an
  override until it is turned off or you use **Clear overrides and update**.
- Some lights, ZHA groups among them, report "on" first and their brightness in a
  second update. That update belongs to the same turn-on, so these lights are adapted
  too.
- From the moment the light turns on until it has settled (the transition time plus
  two seconds after it is adapted), status reports from the light itself are not
  treated as manual adjustments. Lights often report the level of the original turn-on
  when the transition ends, and ZHA groups update again as each member answers. If no
  adapting command follows, this stops after the turn-on delay plus five seconds. A
  change made from Home Assistant by a user during that time is still a manual
  override. A change made on the device itself during that time is not noticed, and
  the next update may replace it.

### Reports from the light that are not manual adjustments

Some changes reported by a light, without a user, are never counted as overrides:

- A brightness or color temperature appearing where the light had none, or
  disappearing. A ZHA group has neither until its members report. Changing to a color
  is different: the light has no color temperature then, but the change counts as an
  override, and so does changing from a color to a white away from the last value sent.
- A value arriving within 2% brightness or 75 K of the last value Periodic Lights
  sent, however late. ZHA holds member reports back during a transition and refreshes
  afterwards, so the light reaching the target can be reported after the window above.

A change made from Home Assistant by a user is a manual override even when it lands
exactly on the target.

Lights that only have color modes show whites as colors. For those, a color clearly
different from the white last sent is an override, and small differences are not.

### How long an override lasts

An override lasts until the light is turned off, you use **Clear overrides and
update** or the light's own **Clear Override** button, or you turn the setup's **Enabled** switch off. It also survives:

- The light becoming unavailable, if it comes back with the brightness and color it
  had. If it comes back different, as many bulbs do after losing power at a wall
  switch, it is adapted like a light that was just turned on.
- Reloading the setup or restarting Home Assistant, on the same condition.

If a light is marked as manually overridden and you don't know why, enable debug
logging for `custom_components.periodic_lights`. Each detection logs a
`PL OVERRIDE DETECTED` line with the brightness and color temperature before and
after, whether the change carried a user, and what the integration expected.

## Boost

Boost brightens a setup for a while without stopping it from adapting, for example
when guests arrive in the evening. While **Boost** is on, the setup follows the
**Boost Shaping Function** and **Boost Shaping Parameter** in place of its normal
shape. Everything else continues as usual: solar timing, brightness and color ranges,
per-light ranges, transitions, manual overrides, bedtime, and periodic updates. The
lights still change through the evening, just along the boost curve.

The defaults, Gamma Sine with a shape of 0.3, lift the evening and still dim toward
night. At 9 pm this gives about 74% of the brightness range, where the default shape
gives about 37%.

- Turning boost on or off sends one update straight away, using the normal transition.
- Boost turns itself off after **Boost Duration** minutes. Set the duration to 0 to
  keep boost on until you turn it off. The switch's `ends_at` attribute shows when it
  ends. Changing the duration while boost is on affects the next boost, not the
  current one.
- With linked curves (the default), color temperature follows the boost shape too.
  With **Use separate temperature curve** on, color temperature keeps its own shape
  and boost changes brightness only.
- A boost that hasn't ended survives a restart or reload.
- Bedtime still takes priority: with bedtime on, lights stay at their minimums.
- While boost is on, the [daily curve preview](#daily-curve-preview) shows the boost
  shape and when it ends.

## Daily curve preview

Each setup provides a **Daily curve preview** image entity. In a dashboard, add a
**Picture Entity** card and select this entity, or adapt this example to its actual ID:

```yaml
type: picture-entity
entity: image.living_room_daily_curve_preview
show_name: true
show_state: false
```

The PNG shows the configured setup-wide brightness and temperature schedule for the
local calendar day, with a current-time line and sampled minimum/maximum markers.
Settings changes invalidate the image immediately; the current-time marker refreshes
every five minutes. Rendering is cached and runs outside the event loop.
Bedtime and disabled-control annotations explain why live behavior may differ.
Per-light ranges, manual overrides, and light on/off state are not forecasts in this
setup-wide graph. Daylight-saving days contain 23 or 25 actual hours where applicable.
The image has no hover tooltips and requires no custom dashboard resource.

## Simulator panel

Administrators get a **Periodic Lights** page in the sidebar. Choose a setup and,
optionally, one of its lights, then change the ranges, curve, boost, and bedtime to see
the brightness and color temperature the lights would get over a day. Any date can be
shown, with sun times for your home's location. Hover over the chart or drag the time
slider to read the values at a time.

The panel loads the setup's current settings, and **Reload setup's settings** brings
them back after you change things. Changes in the panel are not saved until you choose
**Save to setup**. Its values come from the same calculations the lights use, including
per-light ranges and rounding.

A setup has no boost start time or bedtime schedule, so the panel lets you choose a
window for each. An active boost or bedtime is shown as starting now.

### Live preview

Turn on **Live preview on the lights** to have the setup's lights follow the panel's
settings at the current time. Boost and bedtime apply when now falls inside their
windows. The setup's sensors and preview image follow the same settings while the
preview is on. Lights that are off, overridden, or not adapting are left alone, as
usual.

Commands during a preview use a transition of at most one second and are at least a
second apart after it finishes, so a fast run of slider changes sends the latest
values rather than every step. The preview ends when you turn it off, pick another
setup, or leave the page, and the lights go back to the setup's own values with its
usual transition. Nothing is saved. Where the panel shows a brightness of 0%, lights
stay on at 1% during the preview, because lights that are off are not adapted.

One preview runs per setup: starting one in another browser ends the first, and reloading
the setup ends it too. If the browser loses its connection, the lights go back to the
setup's values, and the preview resumes with the panel's latest settings on reconnecting.

### Saving to a setup

**Save to setup** asks for confirmation, then stores the panel's ranges, curves, and
update switches in the setup. Each setting is changed through the setup's own control
entity, as if you had changed it on the device page: it shows in the logbook under your
name and is kept across restarts. Only settings that differ are changed, and the lights
get one update at the end rather than one per setting.

Some things are not saved. The boost and bedtime windows exist only in the panel, so
the setup's boost and bedtime switches are left as they are. Per-light ranges are not
changed; the panel's ranges are the setup's shared ones. The temperature curve settings
are saved only when the separate temperature curve is on. A setting whose control
entity is disabled is skipped, and the panel says which.

### Creating a setup from the panel

**New setup** creates a setup with the panel's settings. Enter a name and pick its
lights; lights that only switch on and off are not listed. The setup is created by the
same config flow as **Add integration**, so the same checks apply: the name must be new,
at least one light must support brightness or color temperature, and the minimums must
not be above the maximums. The panel's ranges go into the new setup, the rest of its
settings are then saved as with **Save to setup**, and the panel switches to it.

The panel picks lights by name only. To choose lights by area or label, or to change
the update interval or transition, use the setup's **Configure** button afterwards.

## Per-light adaptation diagnostics

Each configured light has an **Adaptation** diagnostic sensor on the setup's device page.
Its state explains whether the light is adapting, off, unavailable, manually overridden,
or blocked by the master or control switches. If several conditions apply, unavailable
and off take precedence, followed by master disable, controls disable, and manual override.
The more-info attributes include rounded per-light targets, enabled controls, and the last
command-sent timestamp. A sent command is not confirmation that a bulb applied it.
Targets describe the configured output even while a light is off or overridden.

Attributes that change with almost every update are shown on the live state but are
not saved to history. These are the targets and last-command time here, the curve
phase and solar times on the desired brightness and color temperature sensors, and
the controlled lights on the **Enabled** switch.
To resume one overridden light, use its **Clear Override** button.

## Separate temperature curve

The **Use separate temperature curve** switch defaults off. With it off, the existing
shaping and timing controls continue to govern both brightness and temperature.
Turn it on to use the new **Temperature Shaping Function**, **Temperature Shaping
Parameter**, **Temperature Use Fixed Minimum Time**, and **Temperature Fixed Minimum
Time** controls for temperature only. The original controls then govern brightness.
On first enable, temperature settings copy the shared curve unless you have already
edited a temperature control. Later toggles retain your temperature settings.
The controls stay visible while linked; their attributes show whether they apply.
All five controls restore across restarts. Bedtime still uses the configured minimums,
and global and per-light brightness/Kelvin ranges continue to set output limits.
Place the existing controls and temperature controls in separate Entities cards to
make a Brightness Curve / Temperature Curve dashboard layout.

The daily curve preview applies these temperature settings to its temperature plot.

## Periodic update timing

Each setup updates its lights once per update interval, at a fixed offset within the
interval. The offset comes from the setup's entry ID, so it stays the same across
restarts and reloads, and setups with the same interval update at different moments
instead of sending commands to every light at once. Changing the update interval keeps
the setup's position as the same fraction of the new interval. Turning a light on,
boost, clearing overrides, and other changes still update the lights straight away.

## Avoiding redundant light commands

Periodic updates compare each light's rounded brightness and Kelvin targets with its
last successfully sent values. Unchanged channels are omitted; if neither channel
changed, no command is sent. Split updates also skip unchanged channels and do not
wait for a brightness transition when only temperature needs updating.

Forced updates (including the clear-overrides button) still resend current targets.
A forced update replaces one still under way for the same lights, so the rest of a split
update is not sent after newer values.

Changing a brightness or color temperature range updates the setup's lights right away,
and changing a per-light limit updates that light. As with periodic updates, a target of
0% turns a light off, and it stays off until something turns it on. When a light turns
on, only that light is updated.
The cache is runtime-only and is cleared by the existing off/on, unavailable,
disable, and clear-overrides handling. Failed service calls are retried on a later
update. A light that has not answered 30 seconds after its transition should have ended
counts as failed. Successful service execution does not guarantee a physical bulb applied it;
a forced update can resynchronize it. Turn-off commands retain their existing behavior.
Skipped updates do not advance the diagnostic last-command timestamp or extend the
manual-override detection window.

## Development

Run the runtime unit tests:

```bash
python -m unittest discover -s tests -p "test_runtime*.py"
```

These tests mock the Home Assistant boundary, so they are fast and need only Pillow.

A second suite in `tests/live/` runs inside a real Home Assistant instance. It covers
the config and options flows in full, setup, entity IDs, reload, and unload:

```bash
pip install "pytest-homeassistant-custom-component==0.13.375"
pytest
```

Install it in a virtual environment; it pulls in a full Home Assistant release.
Neither suite replaces a check on your own installation before deployment.

Each release of that package pins exactly one Home Assistant release. CI runs the
suite twice, with pinned versions set in `.github/workflows/validate.yml`:

| Package version | Home Assistant | Why |
|---|---|---|
| 0.13.354 | 2026.8.0 | The oldest release `hacs.json` allows. |
| 0.13.375 | 2026.10.4 | The newest release the package supports. |

To move to a newer Home Assistant, find the package release that pins it (each
release's requirements on PyPI name the version), update the second row here and
in the workflow, and run `pytest` locally. If you raise the minimum version in
`hacs.json`, update the first row to match. Releases newer than the second row are
not covered by CI until the package publishes a matching version.

The `Validate` GitHub workflow runs hassfest, HACS validation, both test suites, and the
ruff error checks on every push and pull request to `main`, and weekly so that a new
Home Assistant release that breaks the manifest shows up without a code change.

The minimum Home Assistant version in `hacs.json` (2026.8.0) is the first release
whose package constraints include Pillow 12.3.0, the oldest Pillow the preview has
been tested with.

### Simulator

`simulator/index.html` is a standalone page with no dependencies. GitHub Pages serves it
from the `main` branch. It reimplements the curve math and solar timing in JavaScript,
so mirror changes to `curve_math.py`, `solar_curve.py`, or `curve_model.py` there.

The sidebar panel is `custom_components/periodic_lights/panel/periodic-lights-panel.js`,
a plain web component with no build step. `panel.py` serves it at
`/periodic_lights_static/` and registers it with `panel_custom` when the frontend is
loaded. The panel has no curve math of its own: it draws only what the WebSocket commands
return. Its module URL carries the integration version, so browsers fetch it again after
an upgrade.

### WebSocket commands

`periodic_lights/setups` lists the loaded setups, sorted by title, with each one's
`entry_id`, `title`, and `lights`.

`periodic_lights/simulate` returns a day of curve values and light targets, calculated
with the same functions the live lights use. It reads settings and sends nothing to
lights. It is meant for a frontend that previews changes before they are applied.

| Field | Meaning |
|---|---|
| `entry_id` | Optional. Start from this loaded setup's current settings. Without it, defaults are used. |
| `light_id` | Optional. Apply this light's own ranges; it must be one of the setup's lights. |
| `date` | Optional local date, `YYYY-MM-DD`. Defaults to today. |
| `step_minutes` | Optional sample spacing, 1 to 60. Defaults to 5. |
| `settings` | Optional overrides, with the same keys and limits as the setup's controls. `boost_until` takes an ISO time or `null`. Unknown keys are rejected. |

The result has the `settings` used, in the form `settings` accepts, the setup's
`lights`, the chosen light's own `light_ranges`, the day's `sun` times, and `points`
from local midnight to the next. Each point has the curve values
the desired-value sensors show (`desired_brightness`, `desired_color_temp`) and the
values a light update would send (`brightness_pct`, `color_temp_kelvin`, `turns_off`).
The command values include bedtime and per-light ranges, and are `null` for a
disabled control.

Today uses the solar cycle live control uses, read from `sun.sun`. Other dates are
calculated for Home Assistant's location. Days without a sunrise or sunset use six hours
either side of solar noon. Boost has no stored start, so a boost applies to every point before its end.

```json
{"id": 1, "type": "periodic_lights/simulate", "entry_id": "…", "date": "2026-12-21",
 "settings": {"shaping_function": "triangular", "max_brightness": 80}}
```

`periodic_lights/live_preview` makes a loaded setup's lights follow `settings` (as in
`simulate`, including `boost_active` and `bedtime`) until the subscription ends. It
requires an administrator. After the result it sends `{"state": "active"}`.
Unsubscribing or closing the connection ends the preview and sends the setup's own
values again. If the preview ends another way, the subscriber gets
`{"state": "ended", "reason": "replaced"}` when another preview of the setup starts,
or `"unloaded"` when the setup unloads.
`periodic_lights/live_preview/update`, with `entry_id` and `settings`, changes the
settings of the same connection's preview.

`periodic_lights/apply`, with `entry_id` and `settings`, saves settings to a loaded
setup by calling each setting's entity action (`number.set_value`, `select.select_option`,
`switch.turn_on` or `turn_off`, `time.set_value`) with the caller's context. It requires
an administrator. Boost and bedtime are ignored, and the temperature curve settings are
ignored while the separate temperature curve is off. The result lists the settings that
were `changed` and those `skipped` because their entity is missing or disabled. Light
updates are held while the actions run and one forced update follows. If an action
fails, the command returns `apply_failed` and the settings before it stay changed.

`periodic_lights/create`, with `name`, `lights` (entity IDs), and `settings`, runs the
config flow's user step with those lights, the `settings` ranges, and the default
interval, transition, and selection rules, then applies the rest of `settings` to the
new setup. It requires an administrator. The result has the new `entry_id` plus
`changed` and `skipped` as for apply. If the flow refuses, the error code is its reason
(`no_lights`, `min_brightness_greater_than_max`, `min_kelvin_greater_than_max`, or
`already_configured`) and no flow is left open.

The preview settings are held in the setup's runtime data and applied by
`effective_settings`, so light commands, the sensors, and the image all use them.
Transitions are capped at `LIVE_PREVIEW_MAX_TRANSITION` and commands are spaced by the
transition plus `LIVE_PREVIEW_SETTLE`, so a light's reports from one command do not
arrive during the next one and look like a manual change.

### Dependency compatibility

Pillow is the only third-party package the integration uses. Home Assistant ships
it, and hassfest rejects custom integrations that list Home Assistant's own
dependencies, so `manifest.json` has no requirements. The Pillow version therefore
comes from the Home Assistant release, which is why `hacs.json` sets the minimum
release. Home Assistant 2026.11.0 requires Pillow 13.0.0; preview rendering and the
runtime unit suite have been checked with both 12.3.0 and 13.0.0.

Home Assistant provides its own APIs and schema validation. Keep the existing
`voluptuous` import: on Home Assistant 2026.11 it resolves to Probatio through
Home Assistant's compatibility alias. Do not add a separate Voluptuous pin.
Matplotlib is only needed for the optional `tests/test_curve_script.py` plotting
utility, not for integration startup or the runtime test suite.

When updating dependencies, compare against the target Home Assistant release's
[package constraints](https://github.com/home-assistant/core/blob/2026.11.0/homeassistant/package_constraints.txt)
and [startup compatibility aliases](https://github.com/home-assistant/core/blob/2026.11.0/homeassistant/__init__.py).
Test in an isolated environment rather than replacing packages in Home Assistant's
managed installation. These unit tests mock Home Assistant; they do not replace a
live startup check.
