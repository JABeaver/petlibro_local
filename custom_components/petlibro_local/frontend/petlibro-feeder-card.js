/**
 * Petlibro Feeder card
 *
 * Ships with the petlibro_local integration, which serves this file and loads
 * it on every dashboard, so the card appears in the "Add card" picker as
 * "Petlibro Feeder" with nothing to install or register.
 *
 *   type: custom:petlibro-feeder-card
 *   device_id: <optional, picked in the editor; first feeder if left out>
 *   title: <optional>
 *   warn_portions: 60            # only used if the feeder has no "Warn portions" number
 *   entity_prefix: <optional, only if the entities cannot be found by device>
 *
 * The yellow "getting low" threshold is the feeder's "Warn portions" number entity
 * (set it on the device page under Controls; the card only reads it).
 *
 * Shows the food level, the last feed / refill / clean, action buttons, the
 * meal schedule in tabs (the open tab is local to this screen and resets when
 * the page is reloaded) and the device switches.
 */
(() => {
  const CARD_TYPE = "petlibro-feeder-card";
  const EDITOR_TYPE = "petlibro-feeder-card-editor";
  const DOMAIN = "petlibro_local";

  // Entities that exist once per feeder: translation key -> [domain, entity id suffix].
  // The suffix is only used when entity_prefix is given.
  const SINGLE = {
    low_food: ["binary_sensor", "low_food"],
    portions_dispensed: ["number", "portions_since_refill"],
    warn_portions: ["number", "warn_portions"],
    feed: ["button", "feed"],
    reboot: ["button", "reboot_device"],
    mark_cleaned: ["button", "mark_cleaned"],
    mark_refilled: ["button", "mark_refilled"],
    send_schedule: ["button", "send_schedule"],
    grain_dispensed: ["event", "grain_dispensed"],
    last_cleaned: ["sensor", "last_cleaned"],
    last_refill: ["sensor", "last_refill"],
    indicator_lights: ["light", "indicator_lights"],
    hardware_button_lock: ["switch", "hardware_button_lock"],
    sound: ["switch", "sound"],
  };
  // Meal slot entities: translation key -> [field, domain, id suffix after meal_<n>_].
  const MEAL = {
    plan_enabled: ["enabled", "switch", "enabled"],
    plan_time: ["time", "time", "time"],
    plan_portions: ["portions", "number", "portions"],
    plan_days: ["days", "select", "days"],
  };

  // ------------------------------------------------------------------ helpers

  /** The meal number in an entity id: the last run of digits in its name. */
  function slotNumber(entityId) {
    const m = String(entityId).split(".")[1].match(/(\d+)(?!.*\d)/);
    return m ? parseInt(m[1], 10) : null;
  }

  /** Find the feeder's entities, by device (default) or by entity_prefix. */
  function discover(hass, config) {
    const registry = hass.entities || {};
    const found = { error: null, deviceId: null, entities: {}, meals: [] };

    if (config.entity_prefix) {
      const p = config.entity_prefix;
      for (const [key, [domain, suffix]] of Object.entries(SINGLE)) {
        const id = `${domain}.${p}_${suffix}`;
        if (hass.states[id]) found.entities[key] = id;
      }
      const slots = new Map();
      const re = new RegExp(`^time\\.${p}_meal_(\\d+)_time$`);
      for (const id of Object.keys(hass.states)) {
        const m = id.match(re);
        if (!m) continue;
        const n = parseInt(m[1], 10);
        const meal = { n };
        for (const [field, domain, suffix] of Object.values(MEAL)) {
          const eid = `${domain}.${p}_meal_${n}_${suffix}`;
          if (hass.states[eid]) meal[field] = eid;
        }
        slots.set(n, meal);
      }
      found.meals = [...slots.values()].sort((a, b) => a.n - b.n);
    } else {
      let ids = Object.keys(registry).filter((id) => registry[id].platform === DOMAIN);
      if (!ids.length) {
        found.error =
          "No Petlibro Local entities found. Is the integration set up? " +
          "If they exist but are not detected, add entity_prefix to the card.";
        return found;
      }
      found.deviceId = config.device_id || registry[ids[0]].device_id;
      ids = ids.filter((id) => registry[id].device_id === found.deviceId);
      if (!ids.length) {
        found.error = "The chosen feeder has no Petlibro Local entities.";
        return found;
      }
      const slots = new Map();
      for (const id of ids) {
        const key = registry[id].translation_key;
        if (SINGLE[key]) found.entities[key] = id;
        else if (MEAL[key]) {
          const n = slotNumber(id);
          if (n === null) continue;
          if (!slots.has(n)) slots.set(n, { n });
          slots.get(n)[MEAL[key][0]] = id;
        }
      }
      found.meals = [...slots.values()].sort((a, b) => a.n - b.n);
    }

    if (!found.entities.portions_dispensed && !found.entities.low_food) {
      found.error = "Could not find the feeder's food entities.";
    }
    found.signature = JSON.stringify([found.entities, found.meals]);
    return found;
  }

  const stateOf = (hass, id) => (id && hass.states[id] ? hass.states[id].state : undefined);

  /** offline / low / warn / ok, from the low food sensor and the portion count. */
  function foodLevel(lowState, count, warnAt) {
    if (lowState === "unavailable") return "offline";
    if (lowState === "on") return "low";
    if (count >= warnAt) return "warn";
    return "ok";
  }

  /** Portions at which the card turns yellow: the number entity, else the card config, else 25. */
  function warnThreshold(hass, entityId, config) {
    const fromEntity = parseFloat(stateOf(hass, entityId));
    if (Number.isFinite(fromEntity) && fromEntity > 0) return fromEntity;
    return Number(config && config.warn_portions) || 60;
  }

  function statusText(level, count) {
    const portions = `${count} ${count === 1 ? "portion" : "portions"} since refill`;
    if (level === "offline") return `Offline · ${portions}`;
    if (level === "low") return "Food is low · Refill needed";
    return portions;
  }

  /** "3 hours ago" for an ISO timestamp, or null if it is not one. */
  function relTime(iso, nowMs, lang) {
    const t = Date.parse(iso);
    if (!Number.isFinite(t)) return null;
    const seconds = Math.max(0, Math.round((nowMs - t) / 1000));
    let rtf;
    try {
      rtf = new Intl.RelativeTimeFormat(lang || "en", { numeric: "auto" });
    } catch (e) {
      rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
    }
    for (const [unit, size] of [["day", 86400], ["hour", 3600], ["minute", 60]]) {
      if (seconds >= size) return rtf.format(-Math.floor(seconds / size), unit);
    }
    return rtf.format(0, "second");
  }

  /** Tab label like "1 · 6:00a" from a time entity state such as "06:00:00". */
  function pillLabel(n, timeState) {
    const m = /^(\d{2}):(\d{2})/.exec(timeState || "");
    if (!m) return `${n} · —`;
    const h = parseInt(m[1], 10);
    return `${n} · ${h % 12 || 12}:${m[2]}${h < 12 ? "a" : "p"}`;
  }

  function h(tag, props = {}, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid) el.appendChild(kid);
    return el;
  }

  const STYLE = `
    :host { display: block; }
    ha-card { overflow: hidden; }
    .msg { padding: 16px; color: var(--secondary-text-color); }
    .header { display: flex; align-items: center; gap: 12px; padding: 14px 16px 8px; cursor: pointer; }
    .icon { --c: var(--success-color, #43a047); position: relative; width: 44px; height: 44px; flex: none;
      border-radius: 50%; display: flex; align-items: center; justify-content: center;
      color: var(--c); background: color-mix(in srgb, var(--c) 20%, transparent); }
    .icon.warn { --c: var(--warning-color, #ffa726); }
    .icon.low { --c: var(--error-color, #db4437); }
    .icon.offline { --c: var(--disabled-text-color, #9e9e9e); }
    .badge { position: absolute; right: -4px; bottom: -4px; width: 18px; height: 18px; border-radius: 50%;
      display: none; align-items: center; justify-content: center; --mdc-icon-size: 12px;
      background: var(--error-color, #db4437); color: #fff; }
    .icon.offline .badge { display: flex; }
    .title { font-weight: 500; font-size: 16px; color: var(--primary-text-color); }
    .status { font-size: 13px; color: var(--secondary-text-color); }
    .chips, .tabs, .device { display: flex; flex-wrap: wrap; gap: 8px; padding: 4px 16px 8px; }
    .chip { display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border-radius: 16px; border: 0;
      background: var(--secondary-background-color); color: var(--primary-text-color); font: inherit; font-size: 12px; --mdc-icon-size: 16px; }
    button.chip { cursor: pointer; }
    button.chip.active { background: color-mix(in srgb, var(--primary-color) 22%, transparent); color: var(--primary-color); }
    .actions { display: grid; grid-template-columns: repeat(auto-fit, minmax(72px, 1fr)); gap: 8px; padding: 4px 16px 8px; }
    .action { display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 10px 4px; border: 0;
      border-radius: 12px; cursor: pointer; font: inherit; font-size: 12px; color: var(--primary-text-color);
      background: var(--secondary-background-color); --mdc-icon-size: 22px; }
    .action ha-icon { color: var(--c); }
    .tab { flex: 1; min-width: 56px; height: 32px; border-radius: 16px; border: 2px solid transparent; cursor: pointer;
      background: var(--disabled-text-color, #777); color: #fff; font: inherit; font-size: 12px; font-weight: 600; }
    .tab.on { background: var(--success-color, #388e3c); }
    .tab.sel { border-color: var(--primary-color); }
    .panel { --ha-card-box-shadow: none; --ha-card-border-width: 0; --ha-card-background: transparent; padding: 0 4px; }
    .device { padding-bottom: 14px; }
  `;

  // --------------------------------------------------------------------- card

  class PetlibroFeederCard extends HTMLElement {
    static getConfigElement() {
      return document.createElement(EDITOR_TYPE);
    }
    static getStubConfig() {
      return {};
    }

    constructor() {
      super();
      this._config = { warn_portions: 60 };
      this._tab = 0;
      this._signature = null;
      this._root = this.attachShadow({ mode: "open" });
    }

    setConfig(config) {
      this._config = { warn_portions: 60, ...config };
      this._signature = null; // rebuild with the new config
      if (this._hass) this._update();
    }

    set hass(hass) {
      this._hass = hass;
      this._update();
    }

    getCardSize() {
      return 9;
    }

    getGridOptions() {
      return { columns: 12, min_columns: 6, rows: "auto" };
    }

    connectedCallback() {
      this._timer = setInterval(() => this._updateTimes(), 30000);
    }

    disconnectedCallback() {
      clearInterval(this._timer);
    }

    // -- building ----------------------------------------------------------

    _update() {
      if (!this._hass) return;
      const found = discover(this._hass, this._config);
      if (found.error) {
        this._signature = null;
        this._root.replaceChildren(
          h("style", { text: STYLE }),
          h("ha-card", {}, h("div", { class: "msg", text: found.error }))
        );
        return;
      }
      if (found.signature !== this._signature) {
        this._signature = found.signature;
        this._found = found;
        if (this._tab >= found.meals.length) this._tab = 0;
        this._build(found);
      }
      this._refresh();
    }

    _call(domain, service, entityId, confirmText) {
      if (confirmText && !window.confirm(confirmText)) return;
      Promise.resolve(this._hass.callService(domain, service, { entity_id: entityId })).catch((err) => {
        this.dispatchEvent(
          new CustomEvent("hass-notification", {
            detail: { message: (err && err.message) || String(err) },
            bubbles: true,
            composed: true,
          })
        );
      });
    }

    _moreInfo(entityId) {
      if (!entityId) return;
      this.dispatchEvent(
        new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true })
      );
    }

    _build(found) {
      const e = found.entities;
      const parts = {};
      this._parts = parts;

      parts.icon = h("div", { class: "icon" }, h("ha-icon", { icon: "mdi:cat" }), h("ha-icon", { class: "badge", icon: "mdi:wifi-off" }));
      parts.title = h("div", { class: "title" });
      parts.status = h("div", { class: "status" });
      const header = h(
        "div",
        { class: "header", onclick: () => this._moreInfo(e.portions_dispensed || e.low_food) },
        parts.icon,
        h("div", {}, parts.title, parts.status)
      );

      parts.times = [];
      const chips = [];
      for (const [key, icon, label] of [
        ["grain_dispensed", "mdi:food-drumstick", "Fed"],
        ["last_refill", "mdi:grain", "Refilled"],
        ["last_cleaned", "mdi:spray-bottle", "Cleaned"],
      ]) {
        if (!e[key]) continue;
        const text = h("span");
        parts.times.push({ key, label, text });
        chips.push(h("div", { class: "chip", onclick: () => this._moreInfo(e[key]) }, h("ha-icon", { icon }), text));
      }

      const actionDefs = [
        ["feed", "mdi:food-drumstick", "Feed", "var(--success-color, #43a047)", null],
        ["mark_refilled", "mdi:grain", "Refill", "var(--warning-color, #ffa726)",
          "Mark the hopper as refilled? This also resets the portion count."],
        ["mark_cleaned", "mdi:spray-bottle", "Clean", "var(--info-color, #2196f3)", null],
        ["send_schedule", "mdi:calendar-sync", "Send schedule", "var(--primary-color)", null],
      ];
      const actions = actionDefs
        .filter(([key]) => e[key])
        .map(([key, icon, label, color, confirm]) =>
          h("button", { class: "action", style: `--c: ${color}`, onclick: () => this._call("button", "press", e[key], confirm) },
            h("ha-icon", { icon }), h("span", { text: label }))
        );

      parts.tabs = found.meals.map((meal, i) =>
        h("button", { class: "tab", onclick: () => { this._tab = i; this._refresh(); this._renderPanel(); } })
      );
      parts.panel = h("div", { class: "panel" });

      const device = [];
      parts.toggles = [];
      for (const [key, icon, domain] of [
        ["indicator_lights", "mdi:lightbulb", "light"],
        ["hardware_button_lock", "mdi:lock", "switch"],
        ["sound", "mdi:volume-high", "switch"],
      ]) {
        if (!e[key]) continue;
        const chip = h("button", { class: "chip", onclick: () => this._call(domain, "toggle", e[key]) },
          h("ha-icon", { icon }), h("span", { text: this._label(key) }));
        parts.toggles.push({ key, chip });
        device.push(chip);
      }
      for (const [key, icon, label, confirm] of [
        ["reboot", "mdi:restart", "Reboot", "Reboot the feeder?"],
      ]) {
        if (e[key]) device.push(h("button", { class: "chip", onclick: () => this._call("button", "press", e[key], confirm) },
          h("ha-icon", { icon }), h("span", { text: label })));
      }

      this._root.replaceChildren(
        h("style", { text: STYLE }),
        h("ha-card", {},
          header,
          chips.length ? h("div", { class: "chips" }, chips) : null,
          actions.length ? h("div", { class: "actions" }, actions) : null,
          parts.tabs.length ? h("div", { class: "tabs" }, parts.tabs) : null,
          parts.tabs.length ? parts.panel : null,
          device.length ? h("div", { class: "device" }, device) : null)
      );
      this._panelEl = null;
      this._renderPanel();
    }

    _label(key) {
      return { indicator_lights: "Lights", hardware_button_lock: "Button lock", sound: "Sound" }[key] || key;
    }

    async _renderPanel() {
      const meal = this._found && this._found.meals[this._tab];
      if (!meal || !window.loadCardHelpers) return;
      const rows = [];
      for (const [field, name] of [["enabled", "Enabled"], ["time", "Time"], ["portions", "Portions"], ["days", "Days"]]) {
        if (meal[field]) rows.push({ entity: meal[field], name });
      }
      const token = (this._panelToken = (this._panelToken || 0) + 1);
      const helpers = await window.loadCardHelpers();
      if (token !== this._panelToken) return; // a newer tab click won
      const el = helpers.createCardElement({ type: "entities", show_header_toggle: false, state_color: true, entities: rows });
      el.hass = this._hass;
      this._panelEl = el;
      this._parts.panel.replaceChildren(el);
    }

    // -- updating ----------------------------------------------------------

    _refresh() {
      const hass = this._hass;
      const found = this._found;
      const parts = this._parts;
      if (!found || !parts) return;
      const e = found.entities;

      const count = Math.round(parseFloat(stateOf(hass, e.portions_dispensed)) || 0);
      const lowState = e.low_food ? stateOf(hass, e.low_food) : "off";
      const warnAt = warnThreshold(hass, e.warn_portions, this._config);
      const level = foodLevel(lowState, count, warnAt);
      parts.icon.className = `icon ${level}`;
      const device = found.deviceId && hass.devices ? hass.devices[found.deviceId] : null;
      parts.title.textContent = this._config.title || (device && (device.name_by_user || device.name)) || "Feeder";
      parts.status.textContent = statusText(level, count);

      this._updateTimes();

      found.meals.forEach((meal, i) => {
        const tab = parts.tabs[i];
        tab.textContent = pillLabel(meal.n, stateOf(hass, meal.time));
        tab.classList.toggle("on", stateOf(hass, meal.enabled) === "on");
        tab.classList.toggle("sel", i === this._tab);
      });

      for (const { key, chip } of parts.toggles) {
        chip.classList.toggle("active", stateOf(hass, e[key]) === "on");
      }
      if (this._panelEl) this._panelEl.hass = hass;
    }

    _updateTimes() {
      if (!this._hass || !this._parts) return;
      const lang = (this._hass.locale && this._hass.locale.language) || this._hass.language;
      for (const { key, label, text } of this._parts.times) {
        const rel = relTime(stateOf(this._hass, this._found.entities[key]), Date.now(), lang);
        text.textContent = rel ? `${label} ${rel}` : `${label}: —`;
      }
    }
  }

  // ------------------------------------------------------------------- editor

  class PetlibroFeederCardEditor extends HTMLElement {
    setConfig(config) {
      this._config = config;
      this._render();
    }

    set hass(hass) {
      this._hass = hass;
      if (this._form) this._form.hass = hass;
    }

    _render() {
      if (!this._form) {
        this._form = document.createElement("ha-form");
        this._form.computeLabel = (schema) =>
          ({
            device_id: "Feeder (first one if left empty)",
            title: "Title",
          })[schema.name] || schema.name;
        this._form.schema = [
          { name: "device_id", selector: { device: { integration: DOMAIN } } },
          { name: "title", selector: { text: {} } },
        ];
        this._form.addEventListener("value-changed", (ev) => {
          const value = { ...ev.detail.value };
          for (const key of Object.keys(value)) {
            if (value[key] === "" || value[key] === undefined || value[key] === null) delete value[key];
          }
          this.dispatchEvent(
            new CustomEvent("config-changed", {
              detail: { config: { ...this._config, ...value, type: this._config.type } },
              bubbles: true,
              composed: true,
            })
          );
        });
        this.appendChild(this._form);
      }
      this._form.hass = this._hass;
      this._form.data = { ...this._config };
    }
  }

  if (!customElements.get(CARD_TYPE)) customElements.define(CARD_TYPE, PetlibroFeederCard);
  if (!customElements.get(EDITOR_TYPE)) customElements.define(EDITOR_TYPE, PetlibroFeederCardEditor);

  window.customCards = window.customCards || [];
  if (!window.customCards.some((c) => c.type === CARD_TYPE)) {
    window.customCards.push({
      type: CARD_TYPE,
      name: "Petlibro Feeder",
      description: "Food level, feeding schedule and controls for a Petlibro Local feeder.",
      preview: true,
    });
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { discover, foodLevel, warnThreshold, statusText, relTime, pillLabel, slotNumber, PetlibroFeederCard, PetlibroFeederCardEditor };
  }
})();
