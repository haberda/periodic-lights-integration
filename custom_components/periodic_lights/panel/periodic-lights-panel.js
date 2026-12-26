// Periodic Lights sidebar panel. Every value it draws comes from the integration's
// periodic_lights/simulate WebSocket command, so it uses the same math as the lights.
// It changes nothing unless the user asks: a live preview makes the setup's lights follow
// the panel's settings until it is turned off or the page closes, "Save to setup"
// stores the settings through the setup's own control entities, and "New setup" creates
// a setup through the config flow and saves the settings to it.

const DOMAIN = "periodic_lights";
const STORAGE_KEY = "periodic-lights-panel:entry";
const FNS = [
  ["gamma_sine", "Gamma sine"],
  ["time_warped_sine", "Time-warped sine"],
  ["triangular", "Triangular (linear)"],
  ["eased_triangular", "Eased triangular"],
];
// Names for settings in messages, as the setup's controls call them.
const KEY_LABELS = {
  min_brightness: "Minimum brightness", max_brightness: "Maximum brightness",
  min_kelvin: "Minimum color temperature", max_kelvin: "Maximum color temperature",
  shaping_function: "Shaping function", shaping_param: "Shaping parameter",
  use_fixed_min_time: "Use fixed minimum time", fixed_min_time: "Fixed minimum time",
  separate_temperature_curve: "Use separate temperature curve",
  temperature_shaping_function: "Temperature shaping function", temperature_shaping_param: "Temperature shaping parameter",
  temperature_use_fixed_min_time: "Temperature use fixed minimum time", temperature_fixed_min_time: "Temperature fixed minimum time",
  brightness_enabled: "Brightness updates", color_temp_enabled: "Color temp updates",
  boost_shaping_function: "Boost shaping function", boost_shaping_param: "Boost shaping parameter",
};
const DEFAULTS = {
  entry: "", light: "", date: "",
  minB: 1, maxB: 100, minK: 2500, maxK: 5000,
  fn: "gamma_sine", param: 1, fixed: false, fixedT: "00:00",
  sep: false, tFn: "gamma_sine", tParam: 1, tFixed: false, tFixedT: "00:00",
  bEn: true, kEn: true,
  boost: false, bFn: "gamma_sine", bParam: 0.3, bStart: "18:00", bDur: 120,
  bed: false, bedOn: "22:00", bedOff: "06:30",
};
const NUM = ["minB", "maxB", "minK", "maxK", "param", "tParam", "bParam", "bDur"];
const TXT = ["fn", "tFn", "bFn", "fixedT", "tFixedT", "bStart", "bedOn", "bedOff", "date"];
const BOOL = ["fixed", "sep", "tFixed", "bEn", "kEn", "boost", "bed"];

const W = 900, H = 380, PAD = { l: 46, r: 58, t: 26, b: 64 };
const PW = W - PAD.l - PAD.r, PH = H - PAD.t - PAD.b;
const K_MIN = 1500, K_MAX = 6500;
const YB = (v) => PAD.t + PH - (v / 100) * PH;
const YK = (k) => PAD.t + PH - ((k - K_MIN) / (K_MAX - K_MIN)) * PH;
const SVG_NS = "http://www.w3.org/2000/svg";

const toMin = (hhmm) => { const [h, m] = String(hhmm).split(":").map(Number); return h * 60 + (m || 0); };
const fmt = (min) => { const m = ((Math.round(min) % 1440) + 1440) % 1440; return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`; };
// Wall-clock minutes of an ISO time in Home Assistant's zone, read from the string itself.
const wallMin = (iso) => toMin(iso.slice(11, 16));
const inWindow = (t, a, b) => (a <= b ? t >= a && t < b : t >= a || t < b);
const doyOf = (iso) => { const [y, m, d] = iso.split("-").map(Number); return Math.round((Date.UTC(y, m - 1, d) - Date.UTC(y, 0, 1)) / 864e5) + 1; };

// Kelvin to sRGB (Tanner Helland's fit), for the lamp and the light strip only.
function kelvinRGB(k) {
  const t = k / 100; let r, g, b;
  if (t <= 66) { r = 255; g = 99.4708025861 * Math.log(t) - 161.1195681661; }
  else { r = 329.698727446 * Math.pow(t - 60, -0.1332047592); g = 288.1221695283 * Math.pow(t - 60, -0.0755148492); }
  if (t >= 66) b = 255; else if (t <= 19) b = 0; else b = 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  const c = (v) => Math.max(0, Math.min(255, Math.round(v)));
  return [c(r), c(g), c(b)];
}
const rgba = (rgb, a) => `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${a})`;

function el(tag, attrs, parent, text) {
  const e = document.createElementNS(SVG_NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (text != null) e.textContent = text;
  if (parent) parent.appendChild(e);
  return e;
}

const STYLE = `
:host {
  --bg: var(--primary-background-color, #f6f7f9); --panel: var(--card-background-color, #fff);
  --text: var(--primary-text-color, #1c2330); --muted: var(--secondary-text-color, #5f6b7d);
  --line: var(--divider-color, #e2e6ec); --accent: var(--primary-color, #2f6fde);
  --input: var(--secondary-background-color, #f2f4f7); --kelvin: #e0912f; --boost: #b4469a;
  --night: rgba(110, 130, 200, .10); --warn: var(--warning-color, #b06b00);
  display: block; min-height: 100vh; background: var(--bg); color: var(--text);
  font-size: 14px; line-height: 1.45;
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }
.toolbar { display: flex; align-items: center; gap: 4px; height: var(--header-height, 56px); padding: 0 12px;
  background: var(--app-header-background-color, var(--accent)); color: var(--app-header-text-color, #fff);
  border-bottom: var(--app-header-border-bottom, none); }
.toolbar .title { font-size: 20px; font-weight: 400; margin-left: 8px; }
header { padding: 16px 24px 0; max-width: 1400px; margin: 0 auto; }
header p { margin: 0; color: var(--muted); max-width: 90ch; }
main { display: grid; grid-template-columns: 340px 1fr; gap: 18px; padding: 16px 24px 32px;
  max-width: 1400px; margin: 0 auto; align-items: start; }
@media (max-width: 900px) { main { grid-template-columns: 1fr; padding: 12px; } header { padding: 12px 12px 0; } }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: var(--ha-card-border-radius, 12px); padding: 14px 16px; }
aside { display: flex; flex-direction: column; gap: 12px; }
fieldset { border: 0; margin: 0; padding: 0; min-width: 0; }
legend { font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); margin-bottom: 8px; padding: 0; }
.row { display: grid; grid-template-columns: 118px 1fr 64px; align-items: center; gap: 8px; margin: 6px 0; }
.row.two { grid-template-columns: 118px 1fr; }
.row label { color: var(--muted); font-size: 13px; }
.row output { text-align: right; font-variant-numeric: tabular-nums; font-size: 13px; }
input[type=range] { width: 100%; accent-color: var(--accent); }
select, input[type=time], input[type=date] { width: 100%; background: var(--input); color: var(--text);
  border: 1px solid var(--line); border-radius: 6px; padding: 5px 7px; font: inherit; font-size: 13px; }
.check { display: flex; align-items: center; gap: 8px; margin: 8px 0 4px; cursor: pointer; }
.check input { accent-color: var(--accent); width: 16px; height: 16px; }
.sub { border-left: 2px solid var(--line); padding-left: 10px; margin-left: 4px; }
.hint { color: var(--muted); font-size: 12px; margin: 4px 0 0; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.buttons { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
button { font: inherit; font-size: 13px; background: var(--input); color: var(--text);
  border: 1px solid var(--line); border-radius: 6px; padding: 5px 10px; cursor: pointer; }
button:hover { border-color: var(--accent); }
button.primary { background: var(--accent); border-color: var(--accent); color: var(--text-primary-color, #fff); }
button:disabled { opacity: .5; cursor: default; }
.confirm { border: 1px solid var(--line); border-radius: 6px; padding: 8px 10px; margin-top: 10px; font-size: 13px; }
.confirm p { margin: 0; }
.confirm .row { margin-top: 8px; }
input[type=text], input[type=search] { width: 100%; box-sizing: border-box; background: var(--input); color: var(--text);
  border: 1px solid var(--line); border-radius: 6px; padding: 5px 7px; font: inherit; font-size: 13px; }
.picklist { max-height: 180px; overflow-y: auto; border: 1px solid var(--line); border-radius: 6px;
  margin-top: 6px; padding: 2px 8px; }
.picklist .check { margin: 4px 0; }
section.right { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
svg { display: block; width: 100%; height: auto; user-select: none; }
svg text { fill: var(--muted); font-size: 11px; font-family: inherit; }
.legend { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12.5px; color: var(--muted); margin: 0 0 8px; }
.legend span::before { content: ""; display: inline-block; width: 18px; height: 3px; border-radius: 2px;
  vertical-align: middle; margin-right: 6px; background: var(--c); }
.legend span.dash::before { background: repeating-linear-gradient(90deg, var(--c) 0 5px, transparent 5px 8px); }
.readout { display: grid; grid-template-columns: auto 1fr; gap: 18px; align-items: center; }
.lamp { width: 92px; height: 92px; border-radius: 50%; border: 1px solid var(--line);
  box-shadow: 0 0 40px 6px var(--glow, transparent); transition: background .15s, box-shadow .15s; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 10px 18px; }
.stat b { display: block; font-size: 20px; font-weight: 600; font-variant-numeric: tabular-nums; }
.stat small { color: var(--muted); font-size: 12px; }
.timeline { display: grid; grid-template-columns: auto 1fr auto; gap: 10px; align-items: center; margin-top: 12px; }
.suntimes { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 13px; color: var(--muted); margin-top: 10px; }
.suntimes b { color: var(--text); font-weight: 600; font-variant-numeric: tabular-nums; }
.notice { border-left: 3px solid var(--warn); padding: 6px 10px; font-size: 13px; color: var(--text); background: var(--input); border-radius: 4px; }
.loading { opacity: .55; transition: opacity .2s; }
.notice.live { border-left-color: var(--accent); }
`;

const TEMPLATE = `
<div class="toolbar"><span id="menu"></span><div class="title">Periodic Lights</div></div>
<header>
  <p>See the brightness and color temperature a setup sends over a day, for any date at your home's
  location. Values come from the integration's own calculations. Changes here are saved only when you
  choose Save to setup, and are sent to your lights only while live preview is on.</p>
</header>
<main>
<aside>
  <div class="card">
    <fieldset>
      <legend>Setup</legend>
      <div class="row two"><label for="entry">Setup</label><select id="entry"></select></div>
      <div class="row two" id="lightRow"><label for="light">Light</label><select id="light"></select></div>
      <p class="hint" id="lightRanges" hidden></p>
      <div class="row two"><label for="date">Date</label><input type="date" id="date"></div>
      <div class="row"><label for="doy">Day of year</label><input type="range" id="doy" min="1" max="366" step="1"><output id="doyOut"></output></div>
      <div class="buttons"><button type="button" id="reload">Reload setup's settings</button>
        <button type="button" id="save">Save to setup…</button>
        <button type="button" id="create">New setup…</button></div>
      <div class="confirm" id="saveConfirm" hidden>
        <p id="saveQuestion"></p>
        <div class="buttons"><button type="button" class="primary" id="saveYes">Save</button>
          <button type="button" id="saveNo">Cancel</button></div>
      </div>
      <p class="hint" id="saveStatus" role="status" hidden></p>
      <div class="confirm" id="createForm" hidden>
        <p>Create a setup with these settings. To choose lights by area or label, use the setup's
        Configure button afterwards.</p>
        <div class="row two"><label for="newName">Name</label><input type="text" id="newName" autocomplete="off"></div>
        <div class="row two"><label for="newFilter">Lights</label><input type="search" id="newFilter" placeholder="Filter"></div>
        <div class="picklist" id="newLights"></div>
        <p class="hint" id="newCount"></p>
        <div class="buttons"><button type="button" class="primary" id="createYes">Create</button>
          <button type="button" id="createNo">Cancel</button></div>
      </div>
      <label class="check"><input type="checkbox" id="live"> Live preview on the lights</label>
      <p class="hint" id="liveHint">The setup's lights that are on and adapting follow these settings at the
      current time, until you turn this off or leave this page. Nothing is saved.</p>
    </fieldset>
  </div>
  <div class="card">
    <fieldset>
      <legend>Ranges</legend>
      <div class="row"><label for="minB">Min brightness</label><input type="range" id="minB" min="0" max="100" step="1"><output id="minBOut"></output></div>
      <div class="row"><label for="maxB">Max brightness</label><input type="range" id="maxB" min="0" max="100" step="1"><output id="maxBOut"></output></div>
      <div class="row"><label for="minK">Min color temp</label><input type="range" id="minK" min="1500" max="6500" step="50"><output id="minKOut"></output></div>
      <div class="row"><label for="maxK">Max color temp</label><input type="range" id="maxK" min="1500" max="6500" step="50"><output id="maxKOut"></output></div>
      <label class="check"><input type="checkbox" id="bEn"> Brightness updates</label>
      <label class="check"><input type="checkbox" id="kEn"> Color temperature updates</label>
    </fieldset>
  </div>
  <div class="card">
    <fieldset>
      <legend>Curve</legend>
      <div class="row two"><label for="fn">Shaping function</label><select id="fn" class="fnsel"></select></div>
      <div class="row"><label for="param">Shaping parameter</label><input type="range" id="param" min="0.1" max="5" step="0.1"><output id="paramOut"></output></div>
      <label class="check"><input type="checkbox" id="fixed"> Fixed minimum time</label>
      <div class="sub" id="fixedBox" hidden>
        <div class="row two"><label for="fixedT">Minimum at</label><input type="time" id="fixedT"></div>
      </div>
    </fieldset>
  </div>
  <div class="card">
    <fieldset>
      <legend>Color temperature curve</legend>
      <label class="check"><input type="checkbox" id="sep"> Separate temperature curve</label>
      <p class="hint" id="sepHint">Off: color temperature follows the brightness curve's shape and timing.</p>
      <div class="sub" id="sepBox" hidden>
        <div class="row two"><label for="tFn">Shaping function</label><select id="tFn" class="fnsel"></select></div>
        <div class="row"><label for="tParam">Shaping parameter</label><input type="range" id="tParam" min="0.1" max="5" step="0.1"><output id="tParamOut"></output></div>
        <label class="check"><input type="checkbox" id="tFixed"> Fixed minimum time</label>
        <div class="row two" id="tFixedBox" hidden><label for="tFixedT">Minimum at</label><input type="time" id="tFixedT"></div>
      </div>
    </fieldset>
  </div>
  <div class="card">
    <fieldset>
      <legend>Boost</legend>
      <label class="check"><input type="checkbox" id="boost"> Boost</label>
      <div class="sub" id="boostBox" hidden>
        <div class="row two"><label for="bFn">Shaping function</label><select id="bFn" class="fnsel"></select></div>
        <div class="row"><label for="bParam">Shaping parameter</label><input type="range" id="bParam" min="0.1" max="5" step="0.1"><output id="bParamOut"></output></div>
        <div class="row two"><label for="bStart">Starts at</label><input type="time" id="bStart"></div>
        <div class="row"><label for="bDur">Duration</label><input type="range" id="bDur" min="0" max="1440" step="5"><output id="bDurOut"></output></div>
        <p class="hint">Boost swaps only the shape. A linked temperature curve follows it; a separate one keeps its own shape. Duration 0 means until it's turned off.</p>
      </div>
    </fieldset>
  </div>
  <div class="card">
    <fieldset>
      <legend>Bedtime</legend>
      <label class="check"><input type="checkbox" id="bed"> Bedtime switch on</label>
      <div class="sub" id="bedBox" hidden>
        <div class="grid2">
          <div><label class="hint" for="bedOn">On at</label><input type="time" id="bedOn"></div>
          <div><label class="hint" for="bedOff">Off at</label><input type="time" id="bedOff"></div>
        </div>
        <p class="hint">While on, lights get the minimum brightness and color temperature.</p>
      </div>
    </fieldset>
  </div>
</aside>
<section class="right">
  <div class="notice" id="error" hidden></div>
  <div class="notice live" id="liveNotice" hidden></div>
  <div class="card" id="chartCard">
    <div class="legend">
      <span style="--c: var(--accent)">Brightness sent (left axis)</span>
      <span style="--c: var(--kelvin)">Color temperature sent (right axis)</span>
      <span class="dash" id="lgBase" style="--c: var(--muted)" hidden>Without boost</span>
      <span style="--c: var(--boost)" id="lgBoost" hidden>Boost window</span>
    </div>
    <svg id="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Brightness and color temperature over the day"></svg>
    <div class="timeline">
      <button type="button" id="play" aria-label="Play">▶</button>
      <input type="range" id="t" min="0" max="288" step="1" aria-label="Time of day">
      <button type="button" id="now">Now</button>
    </div>
  </div>
  <div class="card readout">
    <div class="lamp" id="lamp" title="Approximate light color at this time"></div>
    <div>
      <div class="stats">
        <div class="stat"><small>Time</small><b id="rTime"></b></div>
        <div class="stat"><small>Brightness sent</small><b id="rB"></b></div>
        <div class="stat"><small>Color temp sent</small><b id="rK"></b></div>
        <div class="stat"><small>Phase</small><b id="rPhase"></b></div>
        <div class="stat"><small>Shaped</small><b id="rShaped"></b></div>
      </div>
      <div class="suntimes" id="suntimes"></div>
    </div>
  </div>
</section>
</main>
`;

class PeriodicLightsPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.S = { ...DEFAULTS };
    this._seq = 0;
    this._idx = null;
    this._day = null;
    this._timer = null;
    this._debounce = null;
    this._started = false;
    this._live = null;
  }

  set hass(hass) {
    this._hass = hass;
    if (this._menu) this._menu.hass = hass;
    if (!this._started && this.isConnected) this._start();
  }

  set narrow(narrow) {
    this._narrow = narrow;
    if (this._menu) this._menu.narrow = narrow;
  }

  set panel(_panel) {}

  connectedCallback() {
    if (this._hass && !this._started) this._start();
  }

  disconnectedCallback() {
    this._stopPlay();
    // Leaving the panel ends a live preview; closing the page does too, on the server.
    this._stopLive();
  }

  $(id) { return this.shadowRoot.getElementById(id); }

  _start() {
    this._started = true;
    this.shadowRoot.innerHTML = `<style>${STYLE}</style>${TEMPLATE}`;
    // Home Assistant's own sidebar toggle, shown on narrow screens.
    this._menu = document.createElement("ha-menu-button");
    this._menu.hass = this._hass;
    this._menu.narrow = this._narrow;
    this.$("menu").appendChild(this._menu);
    for (const s of this.shadowRoot.querySelectorAll(".fnsel")) for (const [id, label] of FNS) s.add(new Option(label, id));
    this.S.date = this._today();
    this._syncInputs();
    this.shadowRoot.querySelectorAll("aside input, aside select").forEach((e) => e.addEventListener("input", (ev) => this._onInput(ev)));
    this.$("t").addEventListener("input", (ev) => { this._idx = +ev.target.value; this._drawCursor(); });
    this.$("reload").onclick = () => this._loadSetup();
    this.$("save").onclick = () => this._askSave();
    this.$("saveYes").onclick = () => this._save();
    this.$("saveNo").onclick = () => this._setSaveConfirm(false);
    this.$("create").onclick = () => this._openCreate();
    this.$("createYes").onclick = () => this._create();
    this.$("createNo").onclick = () => this._closeCreate();
    this.$("newFilter").addEventListener("input", () => this._filterCreate());
    this.$("newLights").addEventListener("change", () => this._countCreate());
    this.$("live").addEventListener("change", (ev) => (ev.target.checked ? this._startLive() : this._stopLive()));
    this.$("now").onclick = () => this._goNow();
    this.$("play").onclick = () => (this._timer ? this._stopPlay() : this._startPlay());
    this._loadEntries();
  }

  // ---------- Home Assistant ----------
  _zone() { return this._hass?.config?.time_zone || Intl.DateTimeFormat().resolvedOptions().timeZone; }

  _nowParts() {
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { timeZone: this._zone(), hourCycle: "h23",
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" })
      .formatToParts(new Date()).map((x) => [x.type, x.value]));
    return { date: `${p.year}-${p.month}-${p.day}`, min: +p.hour * 60 + +p.minute };
  }

  _today() { return this._nowParts().date; }

  _lightName(id) { return this._hass?.states?.[id]?.attributes?.friendly_name || id; }

  async _loadEntries() {
    let entries = [];
    try {
      entries = await this._hass.callWS({ type: `${DOMAIN}/setups` });
    } catch (err) {
      this._listError = `Could not list setups: ${err.message || err.code || err}`;
      this._showError(this._listError);
    }
    const select = this.$("entry");
    select.innerHTML = "";
    for (const e of entries) select.add(new Option(e.title, e.entry_id));
    select.add(new Option("Default settings (no setup)", ""));
    const saved = localStorage.getItem(STORAGE_KEY);
    this.S.entry = entries.some((e) => e.entry_id === saved) ? saved : entries[0]?.entry_id || "";
    select.value = this.S.entry;
    await this._loadSetup();
  }

  // Fill the controls from a setup's current settings, or from defaults.
  async _loadSetup() {
    const result = await this._simulate({ settings: {} }, { useControls: false });
    if (!result) return;
    this._fromSettings(result.settings);
    const lights = this.$("light");
    lights.innerHTML = "";
    lights.add(new Option("Setup ranges", ""));
    for (const id of result.lights) lights.add(new Option(this._lightName(id), id));
    if (!result.lights.includes(this.S.light)) this.S.light = "";
    lights.value = this.S.light;
    this.$("lightRow").hidden = !this.S.entry;
    this.$("live").disabled = !this.S.entry;
    this.$("save").disabled = !this.S.entry;
    this._setSaveConfirm(false);
    this._syncInputs();
    this._refresh(true);
  }

  _settings(extra) {
    const S = this.S;
    return {
      min_brightness: S.minB, max_brightness: S.maxB, min_kelvin: S.minK, max_kelvin: S.maxK,
      shaping_function: S.fn, shaping_param: S.param, use_fixed_min_time: S.fixed, fixed_min_time: S.fixedT,
      separate_temperature_curve: S.sep, temperature_shaping_function: S.tFn, temperature_shaping_param: S.tParam,
      temperature_use_fixed_min_time: S.tFixed, temperature_fixed_min_time: S.tFixedT,
      brightness_enabled: S.bEn, color_temp_enabled: S.kEn,
      boost_shaping_function: S.bFn, boost_shaping_param: S.bParam,
      boost_active: false, bedtime: false, ...extra,
    };
  }

  async _simulate(request, { useControls = true } = {}) {
    const msg = { type: `${DOMAIN}/simulate`, date: this.S.date, step_minutes: 5, ...request };
    if (this.S.entry) msg.entry_id = this.S.entry;
    if (this.S.entry && this.S.light && useControls) msg.light_id = this.S.light;
    try {
      return await this._hass.callWS(msg);
    } catch (err) {
      this._showError(`Could not simulate: ${err.message || err.code || err}`);
      return null;
    }
  }

  _fromSettings(st) {
    const S = this.S, hhmm = (v) => String(v).slice(0, 5);
    Object.assign(S, {
      minB: st.min_brightness, maxB: st.max_brightness, minK: st.min_kelvin, maxK: st.max_kelvin,
      fn: st.shaping_function, param: st.shaping_param, fixed: st.use_fixed_min_time, fixedT: hhmm(st.fixed_min_time),
      sep: st.separate_temperature_curve, tFn: st.temperature_shaping_function, tParam: st.temperature_shaping_param,
      tFixed: st.temperature_use_fixed_min_time, tFixedT: hhmm(st.temperature_fixed_min_time),
      bEn: st.brightness_enabled, kEn: st.color_temp_enabled,
      bFn: st.boost_shaping_function, bParam: st.boost_shaping_param,
      boost: st.boost_active, bed: st.bedtime,
    });
    // An active boost or bedtime is shown as starting now; the setup keeps no start time.
    const now = this._nowParts(), start = fmt(Math.floor(now.min / 5) * 5);
    if (st.boost_active) {
      S.bStart = start;
      S.bDur = st.boost_until ? Math.max(5, Math.round((Date.parse(st.boost_until) - Date.now()) / 3e5) * 5) : 0;
    }
    if (st.bedtime) S.bedOn = start;
  }

  // ---------- Requests ----------
  _refresh(now = false) {
    clearTimeout(this._debounce);
    this._debounce = setTimeout(() => { this._fetch(); this._pushLive(); }, now ? 0 : 120);
  }

  async _fetch() {
    const seq = ++this._seq;
    this.$("chartCard").classList.add("loading");
    // Boost and bedtime are windows within the day: simulate each all day, then pick
    // the right result for each sample.
    const calls = [this._simulate({ settings: this._settings({}) })];
    if (this.S.boost) calls.push(this._simulate({ settings: this._settings({ boost_active: true, boost_until: null }) }));
    if (this.S.bed) calls.push(this._simulate({ settings: this._settings({ bedtime: true }) }));
    const [base, ...rest] = await Promise.all(calls);
    if (seq !== this._seq) return;
    this.$("chartCard").classList.remove("loading");
    if (!base || rest.some((r) => !r)) return;
    const boost = this.S.boost ? rest.shift() : null;
    const bed = this.S.bed ? rest.shift() : null;
    this._showError(null);
    this._setDay(base, boost, bed);
  }

  _setDay(base, boost, bed) {
    const S = this.S, t0 = Date.parse(base.points[0].time);
    const bA = toMin(S.bStart), bB = S.bDur === 0 ? 1440 : (bA + S.bDur) % 1440;
    const points = base.points.map((p, i) => {
      const wall = wallMin(p.time);
      const inBoost = !!boost && (S.bDur === 0 ? wall >= bA : S.bDur >= 1440 || inWindow(wall, bA, bB));
      const inBed = !!bed && inWindow(wall, toMin(S.bedOn), toMin(S.bedOff));
      const chosen = inBed ? bed.points[i] : inBoost ? boost.points[i] : p;
      return { ...chosen, wall, elapsed: (Date.parse(p.time) - t0) / 6e4, inBoost, inBed, base: p };
    });
    const ranges = base.light_ranges || {};
    const parts = [];
    if (ranges.min_brightness != null || ranges.max_brightness != null) parts.push(`brightness ${ranges.min_brightness ?? S.minB}–${ranges.max_brightness ?? S.maxB}%`);
    if (ranges.min_kelvin != null || ranges.max_kelvin != null) parts.push(`color temperature ${ranges.min_kelvin ?? S.minK}–${ranges.max_kelvin ?? S.maxK} K`);
    this.$("lightRanges").hidden = !parts.length;
    this.$("lightRanges").textContent = parts.length ? `This light has its own range: ${parts.join(", ")}. The range sliders don't apply to it.` : "";
    this._day = { points, sun: base.sun, total: points[points.length - 1].elapsed };
    const slider = this.$("t");
    slider.max = points.length - 1;
    if (this._idx == null || this._idx >= points.length) {
      const now = this._nowParts();
      this._idx = this._indexAt(now.date === S.date ? now.min : 720);
    }
    slider.value = this._idx;
    this._drawSun();
    this._drawCursor();
  }

  _indexAt(min) {
    const pts = this._day.points;
    const i = pts.findIndex((p) => p.wall >= min && (p.elapsed > 0 || min === 0));
    return i < 0 ? pts.length - 1 : i;
  }

  // ---------- Inputs ----------
  _syncInputs() {
    const S = this.S;
    for (const k of NUM) this.$(k).value = S[k];
    for (const k of TXT) this.$(k).value = S[k];
    for (const k of BOOL) this.$(k).checked = !!S[k];
    this.$("doy").value = doyOf(S.date);
    this._syncLabels();
  }

  _syncLabels() {
    const S = this.S, $ = (id) => this.$(id);
    $("minBOut").value = `${S.minB}%`; $("maxBOut").value = `${S.maxB}%`;
    $("minKOut").value = `${S.minK} K`; $("maxKOut").value = `${S.maxK} K`;
    $("paramOut").value = (+S.param).toFixed(1); $("tParamOut").value = (+S.tParam).toFixed(1); $("bParamOut").value = (+S.bParam).toFixed(1);
    $("bDurOut").value = S.bDur === 0 ? "until off" : S.bDur >= 60 ? `${Math.floor(S.bDur / 60)} h${S.bDur % 60 ? ` ${S.bDur % 60} m` : ""}` : `${S.bDur} m`;
    $("doyOut").value = doyOf(S.date);
    $("fixedBox").hidden = !S.fixed; $("sepBox").hidden = !S.sep; $("sepHint").hidden = S.sep;
    $("tFixedBox").hidden = !S.tFixed; $("boostBox").hidden = !S.boost; $("bedBox").hidden = !S.bed;
    $("lgBase").hidden = !S.boost; $("lgBoost").hidden = !S.boost;
  }

  _onInput(ev) {
    const S = this.S, id = ev.target.id, $ = (x) => this.$(x);
    if (NUM.includes(id)) S[id] = +ev.target.value;
    else if (TXT.includes(id)) { if (!ev.target.value) return; S[id] = ev.target.value; }
    else if (BOOL.includes(id)) S[id] = ev.target.checked;
    else if (id === "live") return;
    else if (id === "doy") {
      const d = new Date(Date.UTC(+S.date.slice(0, 4), 0, +ev.target.value));
      S.date = d.toISOString().slice(0, 10); $("date").value = S.date;
    } else if (id === "entry") {
      this._stopLive();
      S.entry = ev.target.value; S.light = "";
      localStorage.setItem(STORAGE_KEY, S.entry);
      this._loadSetup();
      return;
    } else if (id === "light") S.light = ev.target.value;
    // Keep min at or below max while dragging.
    if (id === "minB" && S.minB > S.maxB) { S.maxB = S.minB; $("maxB").value = S.maxB; }
    if (id === "maxB" && S.maxB < S.minB) { S.minB = S.maxB; $("minB").value = S.minB; }
    if (id === "minK" && S.minK > S.maxK) { S.maxK = S.minK; $("maxK").value = S.maxK; }
    if (id === "maxK" && S.maxK < S.minK) { S.minK = S.maxK; $("minK").value = S.minK; }
    if (id === "date" || id === "doy") this._idx = null;
    this._syncLabels();
    this._refresh();
  }

  _goNow() {
    const now = this._nowParts();
    if (this.S.date !== now.date) {
      this.S.date = now.date; this._syncInputs(); this._idx = null; this._refresh(true);
      return;
    }
    this._idx = this._indexAt(now.min); this.$("t").value = this._idx; this._drawCursor();
  }

  _startPlay() {
    this.$("play").textContent = "❚❚";
    this._timer = setInterval(() => {
      if (!this._day) return;
      this._idx = (this._idx + 1) % this._day.points.length;
      this.$("t").value = this._idx; this._drawCursor();
    }, 60);
  }

  _stopPlay() {
    clearInterval(this._timer); this._timer = null;
    if (this.shadowRoot.getElementById("play")) this.$("play").textContent = "▶";
  }

  // ---------- Live preview ----------
  // The settings that apply now: boost and bedtime are on if now is in their window.
  _liveSettings() {
    const S = this.S, now = this._nowParts().min, bA = toMin(S.bStart);
    const inBoost = S.boost && (S.bDur === 0 ? now >= bA : S.bDur >= 1440 || inWindow(now, bA, (bA + S.bDur) % 1440));
    const inBed = S.bed && inWindow(now, toMin(S.bedOn), toMin(S.bedOff));
    return this._settings({ boost_active: inBoost, boost_until: null, bedtime: inBed });
  }

  async _startLive() {
    if (!this.S.entry || this._live) return;
    const entry = this.S.entry, settings = this._liveSettings();
    const conn = this._hass.connection;
    // After a lost connection, Home Assistant's library sends this message again. It is
    // kept up to date, so the preview resumes with the latest settings.
    const message = { type: `${DOMAIN}/live_preview`, entry_id: entry, settings };
    const live = { entry, message, conn, sent: JSON.stringify(settings), unsub: null, timer: null };
    // Send the settings again then too: if the setup is gone, that ends the preview here.
    live.onReady = () => { live.sent = null; this._pushLive(); };
    this._live = live;
    try {
      live.unsub = await conn.subscribeMessage((ev) => this._onLiveEvent(live, ev), message);
    } catch (err) {
      if (this._live === live) this._live = null;
      this.$("live").checked = false;
      this._showError(`Could not start live preview: ${err.message || err.code || err}`);
      return;
    }
    if (this._live !== live) { live.unsub(); return; }
    // Boost and bedtime windows start and end as time passes.
    live.timer = setInterval(() => this._pushLive(), 30000);
    conn.addEventListener("ready", live.onReady);
    this._setLiveNotice(`Live preview is on. ${this.$("entry").selectedOptions[0]?.text || "The setup"}'s lights follow these settings.`);
  }

  _onLiveEvent(live, ev) {
    if (ev.state !== "ended" || this._live !== live) return;
    this._releaseLive(live);
    this._live = null;
    this.$("live").checked = false;
    const why = ev.reason === "replaced" ? "a live preview was started somewhere else" : "the setup was reloaded";
    this._setLiveNotice(`Live preview ended because ${why}.`);
  }

  _releaseLive(live) {
    clearInterval(live.timer);
    live.conn.removeEventListener("ready", live.onReady);
  }

  async _pushLive() {
    const live = this._live;
    if (!live || !live.unsub) return;
    const settings = this._liveSettings(), sent = JSON.stringify(settings);
    if (sent === live.sent) return;
    live.message.settings = settings;
    // The preview resumes with these once the connection is back.
    if (!live.conn.connected) return;
    live.sent = sent;
    try {
      await this._hass.callWS({ type: `${DOMAIN}/live_preview/update`, entry_id: live.entry, settings });
    } catch (err) {
      if (live.conn.connected) this._onLiveEvent(live, { state: "ended", reason: "unloaded" });
    }
  }

  _stopLive() {
    const live = this._live;
    this._live = null;
    if (!live) return;
    this._releaseLive(live);
    if (live.unsub) live.unsub().catch(() => {});
    if (this.shadowRoot.getElementById("live")) {
      this.$("live").checked = false;
      this._setLiveNotice(null);
    }
  }

  // ---------- Save to setup ----------
  _setupName() { return this.$("entry").selectedOptions[0]?.text || "the setup"; }

  _askSave() {
    if (!this.S.entry) return;
    this.$("saveQuestion").textContent = `Save these ranges, curves, and switches to ${this._setupName()}? `
      + "They replace the setup's current settings. Boost and bedtime windows are not saved.";
    this._setSaveConfirm(true);
    this._setSaveStatus(null);
  }

  _setSaveConfirm(show) {
    this.$("saveConfirm").hidden = !show;
    this.$("save").hidden = show;
  }

  _setSaveStatus(text) {
    this.$("saveStatus").hidden = !text;
    this.$("saveStatus").textContent = text || "";
  }

  async _save() {
    const entry = this.S.entry, name = this._setupName();
    this.$("saveYes").disabled = true;
    try {
      // Boost and bedtime are left out: the setup keeps its own.
      const settings = this._settings();
      delete settings.boost_active; delete settings.bedtime;
      const result = await this._hass.callWS({ type: `${DOMAIN}/apply`, entry_id: entry, settings });
      const n = result.changed.length;
      let text = n ? `Saved ${n} setting${n === 1 ? "" : "s"} to ${name}.` : `${name} already has these settings.`;
      if (result.skipped.length) {
        text += ` Not saved, because the control is missing or disabled: ${result.skipped.map((k) => KEY_LABELS[k] || k).join(", ")}.`;
      }
      this._setSaveStatus(text);
    } catch (err) {
      this._setSaveStatus(`Could not save to ${name}: ${err.message || err.code || err}`);
    } finally {
      this.$("saveYes").disabled = false;
      this._setSaveConfirm(false);
    }
  }

  // ---------- New setup ----------
  _openCreate() {
    this._setSaveConfirm(false);
    this._setSaveStatus(null);
    const list = this.$("newLights");
    list.innerHTML = "";
    // Lights that only switch on and off cannot be adapted; the config flow drops them too.
    const lights = Object.values(this._hass.states || {})
      .filter((s) => s.entity_id.startsWith("light.")
        && !(s.attributes.supported_color_modes || []).every((m) => m === "onoff"))
      .map((s) => [s.entity_id, s.attributes.friendly_name || s.entity_id])
      .sort((a, b) => a[1].localeCompare(b[1]));
    for (const [id, name] of lights) {
      const label = document.createElement("label");
      label.className = "check";
      label.dataset.search = `${name} ${id}`.toLowerCase();
      const box = document.createElement("input");
      box.type = "checkbox"; box.value = id;
      label.append(box, ` ${name}`);
      list.append(label);
    }
    if (!lights.length) list.textContent = "No lights that can be adapted.";
    this.$("newName").value = "";
    this.$("newFilter").value = "";
    this._countCreate();
    this.$("createForm").hidden = false;
    this.$("create").hidden = true;
    this.$("newName").focus();
  }

  _closeCreate() {
    this.$("createForm").hidden = true;
    this.$("create").hidden = false;
  }

  _filterCreate() {
    const q = this.$("newFilter").value.trim().toLowerCase();
    for (const label of this.$("newLights").querySelectorAll("label")) label.hidden = !!q && !label.dataset.search.includes(q);
  }

  _pickedLights() {
    return [...this.$("newLights").querySelectorAll("input:checked")].map((b) => b.value);
  }

  _countCreate() {
    const n = this._pickedLights().length;
    this.$("newCount").textContent = `${n} light${n === 1 ? "" : "s"} selected.`;
  }

  async _create() {
    const name = this.$("newName").value.trim(), lights = this._pickedLights();
    if (!name || !lights.length) {
      this._setSaveStatus(!name ? "Enter a name for the new setup." : "Select at least one light.");
      return;
    }
    const settings = this._settings();
    delete settings.boost_active; delete settings.bedtime;
    this.$("createYes").disabled = true;
    try {
      const result = await this._hass.callWS({ type: `${DOMAIN}/create`, name, lights, settings });
      this._closeCreate();
      this._stopLive();
      localStorage.setItem(STORAGE_KEY, result.entry_id);
      await this._loadEntries();
      let text = `Created ${name} with these settings.`;
      if (result.skipped.length) text += ` Not saved: ${result.skipped.map((k) => KEY_LABELS[k] || k).join(", ")}.`;
      this._setSaveStatus(text);
    } catch (err) {
      this._setSaveStatus(`Could not create ${name}: ${err.message || err.code || err}`);
    } finally {
      this.$("createYes").disabled = false;
    }
  }

  _setLiveNotice(text) {
    this.$("liveNotice").hidden = !text;
    this.$("liveNotice").textContent = text || "";
  }

  _showError(text) {
    text = text || this._listError;
    this.$("error").hidden = !text;
    this.$("error").textContent = text || "";
  }

  // ---------- Drawing ----------
  _X(elapsed) { return PAD.l + (elapsed / this._day.total) * PW; }

  _drawSun() {
    const sun = this._day.sun, at = (iso) => iso.slice(11, 16);
    const length = (Date.parse(sun.sunset) - Date.parse(sun.sunrise)) / 6e4;
    this.$("suntimes").innerHTML =
      `<span>Sunrise <b>${at(sun.sunrise)}</b></span><span>Midday <b>${at(sun.midday)}</b></span>` +
      `<span>Sunset <b>${at(sun.sunset)}</b></span><span>Night midpoint <b>${at(sun.night_midpoint)}</b></span>` +
      `<span>Day length <b>${Math.floor(length / 60)} h ${Math.round(length % 60)} min</b></span>`;
  }

  // Contiguous runs of samples that match a test, as [start, end] elapsed minutes.
  _runs(test) {
    const pts = this._day.points, runs = [];
    let start = null;
    for (let i = 0; i < pts.length - 1; i++) {
      if (test(pts[i])) { if (start == null) start = pts[i].elapsed; }
      else if (start != null) { runs.push([start, pts[i].elapsed]); start = null; }
    }
    if (start != null) runs.push([start, this._day.total]);
    return runs;
  }

  _drawChart() {
    const svg = this.$("chart"), { points, sun } = this._day, S = this.S, X = (e) => this._X(e);
    svg.innerHTML = "";
    const rise = wallMin(sun.sunrise), set = wallMin(sun.sunset);
    for (const [a, b] of this._runs((p) => !inWindow(p.wall, rise, set))) {
      el("rect", { x: X(a), y: PAD.t, width: X(b) - X(a), height: PH, style: "fill: var(--night)" }, svg);
    }
    for (const [a, b] of this._runs((p) => p.inBed)) {
      el("rect", { x: X(a), y: PAD.t, width: X(b) - X(a), height: PH, style: "fill: var(--line); opacity: .5" }, svg);
    }
    for (const [a, b] of this._runs((p) => p.inBoost)) {
      el("rect", { x: X(a), y: PAD.t - 6, width: X(b) - X(a), height: 4, rx: 2, style: "fill: var(--boost)" }, svg);
    }
    for (let v = 0; v <= 100; v += 25) {
      el("line", { x1: PAD.l, x2: PAD.l + PW, y1: YB(v), y2: YB(v), style: "stroke: var(--line)" }, svg);
      el("text", { x: PAD.l - 8, y: YB(v) + 4, "text-anchor": "end" }, svg, `${v}%`);
    }
    for (let k = K_MIN; k <= K_MAX; k += 1000) el("text", { x: PAD.l + PW + 8, y: YK(k) + 4 }, svg, `${k} K`);
    points.forEach((p, i) => {
      if (p.wall % 180 !== 0 || (i > 0 && points[i - 1].wall === p.wall)) return;
      el("line", { x1: X(p.elapsed), x2: X(p.elapsed), y1: PAD.t, y2: PAD.t + PH, style: "stroke: var(--line)" }, svg);
      el("text", { x: X(p.elapsed), y: PAD.t + PH + 15, "text-anchor": "middle" }, svg, fmt(p.wall));
    });

    // What the lights look like: color temperature at brightness.
    const stripY = PAD.t + PH + 24, stripH = 14;
    el("rect", { x: PAD.l, y: stripY, width: PW, height: stripH, fill: "#0d0f13", rx: 2 }, svg);
    for (let i = 0; i < points.length - 1; i++) {
      const p = points[i], bri = this._bri(p) ?? p.desired_brightness, k = p.color_temp_kelvin ?? p.desired_color_temp;
      el("rect", { x: X(p.elapsed), y: stripY, width: X(points[i + 1].elapsed) - X(p.elapsed) + 0.6, height: stripH,
        fill: rgba(kelvinRGB(k), 0.08 + 0.92 * bri / 100) }, svg);
    }
    el("rect", { x: PAD.l, y: stripY, width: PW, height: stripH, fill: "none", style: "stroke: var(--line)", rx: 2 }, svg);
    el("text", { x: PAD.l - 8, y: stripY + 11, "text-anchor": "end" }, svg, "light");

    const markers = [[wallMin(sun.sunrise), "sunrise"], [wallMin(sun.sunset), "sunset"], [wallMin(sun.midday), "midday"]];
    markers.push(S.fixed ? [toMin(S.fixedT), "fixed min"] : [wallMin(sun.night_midpoint), "night midpoint"]);
    if (S.sep && S.tFixed) markers.push([toMin(S.tFixedT), "temp min"]);
    const placed = [];
    for (const [m, label] of markers) {
      const x = X(points[this._indexAt(m)].elapsed);
      el("line", { x1: x, x2: x, y1: PAD.t, y2: PAD.t + PH, style: "stroke: var(--muted); opacity: .7", "stroke-dasharray": "2 4" }, svg);
      let row = 0;
      while (placed.some((p) => p.row === row && Math.abs(p.x - x) < 80)) row++;
      placed.push({ x, row });
      el("text", { x, y: PAD.t - 10 - row * 12, "text-anchor": "middle" }, svg, `${label} ${fmt(m)}`);
    }

    const path = (value) => {
      let d = "", pen = false;
      for (const p of points) {
        const v = value(p);
        if (v == null) { pen = false; continue; }
        d += `${pen ? "L" : "M"}${X(p.elapsed).toFixed(1)},${v.toFixed(1)}`;
        pen = true;
      }
      return d;
    };
    const line = (d, color, extra = {}) => el("path", { d, fill: "none", style: `stroke: var(${color})`, "stroke-width": 2.5, "stroke-linejoin": "round", ...extra }, svg);
    if (S.boost) {
      const dashed = { "stroke-width": 1.5, "stroke-dasharray": "5 4", opacity: 0.55 };
      // Only inside the boost window, where it shows what boost changes.
      const unboosted = (value) => (p) => (p.inBoost && value(p.base) != null ? value(p.base) : null);
      line(path(unboosted((q) => (this._bri(q) == null ? null : YB(this._bri(q))))), "--accent", dashed);
      if (!S.sep) line(path(unboosted((q) => (q.color_temp_kelvin == null ? null : YK(q.color_temp_kelvin)))), "--kelvin", dashed);
    }
    line(path((p) => (p.color_temp_kelvin == null ? null : YK(p.color_temp_kelvin))), "--kelvin");
    line(path((p) => (this._bri(p) == null ? null : YB(this._bri(p)))), "--accent");

    const now = this._nowParts();
    if (now.date === S.date) {
      const x = X(points[this._indexAt(now.min)].elapsed);
      el("line", { x1: x, x2: x, y1: PAD.t, y2: PAD.t + PH, style: "stroke: var(--boost); opacity: .6" }, svg);
      el("text", { x: x + 4, y: PAD.t + PH - 4, style: "fill: var(--boost)" }, svg, "now");
    }

    const p = points[this._idx], x = X(p.elapsed);
    el("line", { x1: x, x2: x, y1: PAD.t, y2: stripY + stripH, style: "stroke: var(--text); opacity: .5" }, svg);
    if (this._bri(p) != null) el("circle", { cx: x, cy: YB(this._bri(p)), r: 5, style: "fill: var(--accent); stroke: var(--panel)", "stroke-width": 2 }, svg);
    if (p.color_temp_kelvin != null) el("circle", { cx: x, cy: YK(p.color_temp_kelvin), r: 5, style: "fill: var(--kelvin); stroke: var(--panel)", "stroke-width": 2 }, svg);

    const hit = el("rect", { x: PAD.l, y: 0, width: PW, height: H, fill: "transparent", style: "cursor: crosshair" }, svg);
    const move = (ev) => {
      const r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) * (W / r.width);
      const e = ((px - PAD.l) / PW) * this._day.total;
      let best = 0;
      points.forEach((q, i) => { if (Math.abs(q.elapsed - e) < Math.abs(points[best].elapsed - e)) best = i; });
      if (best !== this._idx) { this._idx = best; this.$("t").value = best; this._drawCursor(); }
    };
    hit.addEventListener("pointermove", move);
    hit.addEventListener("pointerdown", move);
  }

  // Brightness a light gets: 0 when it is turned off, null when brightness is not controlled.
  _bri(p) { return p.turns_off ? 0 : p.brightness_pct; }

  _drawCursor() {
    if (!this._day) return;
    const p = this._day.points[this._idx], $ = (id) => this.$(id);
    $("rTime").textContent = fmt(p.wall) + (p.inBoost ? " · boost" : "") + (p.inBed ? " · bedtime" : "");
    $("rB").textContent = p.turns_off ? "off" : p.brightness_pct == null ? "—" : `${p.brightness_pct}%`;
    $("rK").textContent = p.color_temp_kelvin == null ? "—" : `${p.color_temp_kelvin} K`;
    $("rPhase").textContent = p.phase.toFixed(4);
    $("rShaped").textContent = `${(p.shaped * 100).toFixed(1)}%`;
    const bri = this._bri(p) ?? p.desired_brightness, rgb = kelvinRGB(p.color_temp_kelvin ?? p.desired_color_temp), f = 0.08 + 0.92 * bri / 100;
    $("lamp").style.background = `rgb(${rgb.map((v) => Math.round(13 + (v - 13) * f)).join(",")})`;
    $("lamp").style.setProperty("--glow", rgba(rgb, 0.55 * bri / 100));
    this._drawChart();
  }
}

if (!customElements.get("periodic-lights-panel")) customElements.define("periodic-lights-panel", PeriodicLightsPanel);
