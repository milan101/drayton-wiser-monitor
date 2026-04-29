const state = {
  snapshot: null,
  controlsEnabled: false,
  configured: false,
  hotWaterId: null,
  deepDive: null,
  deepDiveMode: "devices",
  deepDiveSelectedId: null,
  deepDiveLoadedOnce: false,
};

const elements = {
  connectionDot: document.getElementById("connectionDot"),
  connectionText: document.getElementById("connectionText"),
  lastUpdated: document.getElementById("lastUpdated"),
  setupPanel: document.getElementById("setupPanel"),
  setupForm: document.getElementById("setupForm"),
  setupHost: document.getElementById("setupHost"),
  setupSecret: document.getElementById("setupSecret"),
  setupEnableControl: document.getElementById("setupEnableControl"),
  saveConfigButton: document.getElementById("saveConfigButton"),
  summaryGrid: document.getElementById("summaryGrid"),
  alertsBand: document.getElementById("alertsBand"),
  alertsList: document.getElementById("alertsList"),
  roomsGrid: document.getElementById("roomsGrid"),
  controlNotice: document.getElementById("controlNotice"),
  refreshButton: document.getElementById("refreshButton"),
  cancelAllButton: document.getElementById("cancelAllButton"),
  hotWaterBand: document.getElementById("hotWaterBand"),
  hotWaterStatus: document.getElementById("hotWaterStatus"),
  devicesTable: document.getElementById("devicesTable"),
  deviceCaption: document.getElementById("deviceCaption"),
  loadDeepDiveButton: document.getElementById("loadDeepDiveButton"),
  deepDiveCounts: document.getElementById("deepDiveCounts"),
  deepDiveMode: document.getElementById("deepDiveMode"),
  deepDiveSearch: document.getElementById("deepDiveSearch"),
  rawSourceFilter: document.getElementById("rawSourceFilter"),
  deepDiveList: document.getElementById("deepDiveList"),
  deepDiveDetails: document.getElementById("deepDiveDetails"),
  rawJsonTree: document.getElementById("rawJsonTree"),
  copyRawJsonButton: document.getElementById("copyRawJsonButton"),
  toast: document.getElementById("toast"),
};

document.addEventListener("DOMContentLoaded", () => {
  elements.refreshButton.addEventListener("click", () => refreshStatus(true));
  elements.cancelAllButton.addEventListener("click", cancelAllOverrides);
  elements.setupForm.addEventListener("submit", saveConfig);
  elements.roomsGrid.addEventListener("click", handleRoomAction);
  elements.hotWaterBand.addEventListener("click", handleHotWaterAction);
  elements.loadDeepDiveButton.addEventListener("click", () => loadDeepDive(true));
  elements.deepDiveMode.addEventListener("change", () => {
    state.deepDiveMode = elements.deepDiveMode.value;
    state.deepDiveSelectedId = null;
    renderDeepDive();
  });
  elements.deepDiveSearch.addEventListener("input", renderDeepDive);
  elements.rawSourceFilter.addEventListener("change", renderDeepDive);
  elements.deepDiveList.addEventListener("click", handleDeepDiveSelection);
  elements.copyRawJsonButton.addEventListener("click", copyRawJson);

  refreshStatus(false);
  setInterval(() => refreshStatus(false), 15000);
});

async function refreshStatus(force) {
  setBusy(elements.refreshButton, true);
  try {
    const data = await getJson(`/api/status${force ? "?refresh=true" : ""}`);
    state.configured = data.configured;
    state.controlsEnabled = data.controls_enabled;
    state.snapshot = data.snapshot;
    renderStatus(data);
    if (data.snapshot) {
      if (!state.deepDiveLoadedOnce) {
        loadDeepDive(false);
      }
    }
  } catch (error) {
    showToast(error.message);
    renderConnection("error", error.message);
  } finally {
    setBusy(elements.refreshButton, false);
  }
}

async function loadDeepDive(showSuccess) {
  if (!state.configured) {
    return;
  }
  setBusy(elements.loadDeepDiveButton, true);
  try {
    state.deepDive = await getJson("/api/deep-dive");
    state.deepDiveLoadedOnce = true;
    renderDeepDive();
    if (showSuccess) {
      showToast("Deep dive refreshed");
    }
  } catch (error) {
    showToast(error.message);
  } finally {
    setBusy(elements.loadDeepDiveButton, false);
  }
}

function renderStatus(data) {
  elements.setupPanel.classList.toggle("hidden", data.configured && Boolean(data.snapshot));
  if (data.wiser_host && !elements.setupHost.value) {
    elements.setupHost.value = data.wiser_host;
  }
  elements.setupEnableControl.checked = Boolean(data.controls_enabled);
  elements.cancelAllButton.disabled = !data.configured || !data.controls_enabled;

  if (!data.configured) {
    renderConnection("unknown", "Not configured");
    elements.summaryGrid.innerHTML = "";
    elements.roomsGrid.innerHTML = "";
    elements.devicesTable.innerHTML = "";
    elements.deepDiveCounts.innerHTML = "";
    elements.deepDiveList.innerHTML = "";
    elements.deepDiveDetails.innerHTML = "";
    elements.rawJsonTree.textContent = "";
    return;
  }

  if (data.last_error) {
    renderConnection("error", data.last_error);
  } else {
    renderConnection("ok", "Connected");
  }

  const snapshot = data.snapshot;
  if (!snapshot) {
    return;
  }

  const updated = new Date(snapshot.captured_at);
  elements.lastUpdated.textContent = `Updated ${formatTime(updated)}`;
  state.hotWaterId = snapshot.hot_water?.id ?? null;
  elements.controlNotice.textContent = state.controlsEnabled
    ? "Controls are enabled for this local server."
    : "Controls are disabled. Set WISER_ENABLE_CONTROL=true to change heating.";

  renderSummary(snapshot);
  renderAlerts(snapshot.alerts || []);
  renderRooms();
  renderHotWater(snapshot.hot_water);
  renderDevices(snapshot.devices || []);
}

async function saveConfig(event) {
  event.preventDefault();
  setBusy(elements.saveConfigButton, true);
  try {
    const data = await postJson("/api/config", {
      host: elements.setupHost.value,
      secret: elements.setupSecret.value,
      enable_control: elements.setupEnableControl.checked,
    });
    state.configured = data.configured;
    state.controlsEnabled = data.controls_enabled;
    state.snapshot = data.snapshot;
    renderStatus(data);
    if (data.snapshot) {
      await loadDeepDive(false);
    }
    showToast(data.last_error ? data.last_error : "Connected to Heat Hub");
  } catch (error) {
    showToast(error.message);
  } finally {
    setBusy(elements.saveConfigButton, false);
  }
}

function renderConnection(kind, text) {
  elements.connectionDot.className = `status-dot ${kind}`;
  elements.connectionText.textContent = text;
}

function renderSummary(snapshot) {
  const system = snapshot.system;
  const hotWater = snapshot.hot_water;
  const metrics = [
    ["Heat demand", `${valueOrDash(system.heating_demand)}%`, system.heating_on ? "Relay on" : "Relay off"],
    ["Rooms calling", valueOrDash(system.rooms_calling_for_heat), `${system.room_count || 0} rooms total`],
    ["Average temp", temp(system.average_room_temperature), "Across reporting rooms"],
    ["Hot water", hotWater ? (hotWater.is_heating ? "On" : "Off") : "None", hotWater?.mode || "No channel"],
    ["Overrides", system.user_overrides_active ? "Active" : "Clear", system.away_mode_enabled ? "Away mode" : "Normal"],
    ["Hub", system.system_mode || "Unknown", system.cloud_connection_status || "Local"],
  ];

  elements.summaryGrid.innerHTML = metrics
    .map(
      ([label, value, sub]) => `
        <article class="metric-card">
          <div class="metric-label">${escapeHtml(label)}</div>
          <div class="metric-value">${escapeHtml(String(value))}</div>
          <div class="metric-sub">${escapeHtml(String(sub))}</div>
        </article>
      `,
    )
    .join("");
}

function renderAlerts(alerts) {
  elements.alertsBand.classList.toggle("hidden", alerts.length === 0);
  elements.alertsList.innerHTML = alerts
    .map((alert) => `<div class="alert-item">${escapeHtml(alert.message)}</div>`)
    .join("");
}

function renderRooms() {
  const snapshot = state.snapshot;
  if (!snapshot) {
    return;
  }
  const rooms = [...(snapshot.rooms || [])];
  elements.roomsGrid.innerHTML = rooms.map(renderRoomCard).join("");
}

function renderRoomCard(room) {
  const heatingClass = room.is_heating || room.percentage_demand > 0 ? "heating" : "";
  const stateClass = room.is_heating || room.percentage_demand > 0 ? "heat" : "";
  const demand = clamp(Number(room.percentage_demand || 0), 0, 100);
  const disabled = state.controlsEnabled ? "" : "disabled";
  const targetValue = room.target_temperature && room.target_temperature > 0 ? room.target_temperature : 20;
  return `
    <article class="room-card ${heatingClass}">
      <div class="room-top">
        <h3>${escapeHtml(room.name)}</h3>
        <span class="room-state ${stateClass}">${room.is_heating ? "Heating" : room.mode}</span>
      </div>
      <div class="temperature-line">
        <div class="temperature-value">${temp(room.current_temperature)}</div>
        <div class="target-value">Target ${temp(room.target_temperature)}</div>
      </div>
      <div>
        <div class="demand-bar" aria-label="Demand ${demand}%">
          <div class="demand-fill" style="width:${demand}%"></div>
        </div>
      </div>
      <div class="room-details">
        <span>Demand ${demand}%</span>
        <span>Schedule ${temp(room.scheduled_temperature)}</span>
        <span>${escapeHtml(room.setpoint_origin || "Unknown")}</span>
        <span>${escapeHtml(room.override_type || "None")}</span>
        <span>${room.humidity == null ? "Humidity -" : `Humidity ${room.humidity}%`}</span>
        <span>${escapeHtml(room.window_state || "Window unknown")}</span>
      </div>
      <div class="room-control">
        <div class="room-control-row">
          <input ${disabled} data-room-input="${room.id}" type="number" min="5" max="30" step="0.5" value="${targetValue}">
          <select ${disabled} data-room-duration="${room.id}">
            <option value="">Until next event</option>
            <option value="30">30 minutes</option>
            <option value="60">1 hour</option>
            <option value="120">2 hours</option>
          </select>
        </div>
        <div class="room-actions">
          <button ${disabled} data-room-action="set" data-room-id="${room.id}" class="primary-button" type="button">Set</button>
          <button ${disabled} data-room-action="boost" data-room-id="${room.id}" class="quiet-button" type="button">Boost</button>
          <button ${disabled} data-room-action="cancel" data-room-id="${room.id}" class="quiet-button" type="button">Cancel</button>
        </div>
      </div>
    </article>
  `;
}

function renderHotWater(hotWater) {
  elements.hotWaterBand.classList.toggle("hidden", !hotWater);
  if (!hotWater) {
    return;
  }
  elements.hotWaterStatus.textContent = `${hotWater.is_heating ? "On" : "Off"} · ${hotWater.mode} · ${hotWater.control_source}`;
  elements.hotWaterBand.querySelectorAll("button").forEach((button) => {
    button.disabled = !state.controlsEnabled;
  });
}

function renderDevices(devices) {
  elements.deviceCaption.textContent = `${devices.length} devices reporting through the hub`;
  elements.devicesTable.innerHTML = devices
    .map((device) => {
      const battery = healthValue(device.battery_percent);
      const signal = healthValue(device.device_signal_percent ?? device.controller_signal_percent);
      return `
        <tr>
          <td>
            <strong>${escapeHtml(device.name)}</strong><br>
            <span class="muted">${escapeHtml(device.product_model || device.product_type || "Unknown")}</span>
          </td>
          <td>${escapeHtml(device.room_name || "-")}</td>
          <td>${healthPill(battery, device.battery_percent == null ? "No battery" : `${device.battery_percent}%`)}</td>
          <td>${healthPill(signal, signal.value == null ? device.displayed_signal_strength || "-" : `${signal.value}%`)}</td>
          <td>${temp(device.current_temperature)}</td>
          <td>${device.percentage_demand == null ? "-" : `${device.percentage_demand}%`}</td>
        </tr>
      `;
    })
    .join("");
}

function renderDeepDive() {
  const data = state.deepDive;
  if (!data) {
    elements.deepDiveCounts.innerHTML = "";
    elements.deepDiveList.innerHTML = '<div class="deep-dive-item"><strong>No data loaded</strong><span>Refresh to query the hub</span></div>';
    elements.deepDiveDetails.innerHTML = "";
    elements.rawJsonTree.textContent = "";
    return;
  }

  const mode = elements.deepDiveMode.value;
  state.deepDiveMode = mode;
  elements.rawSourceFilter.disabled = mode !== "raw";
  elements.deepDiveCounts.innerHTML = renderEntityCounts(data.entity_counts || {});

  const query = elements.deepDiveSearch.value.trim().toLowerCase();
  const records = getDeepDiveRecords(mode).filter((record) => {
    if (!query) {
      return true;
    }
    return JSON.stringify(record).toLowerCase().includes(query);
  });

  if (!records.length) {
    elements.deepDiveList.innerHTML = '<div class="deep-dive-item"><strong>No matches</strong><span>Adjust the search text</span></div>';
    elements.deepDiveDetails.innerHTML = "";
    elements.rawJsonTree.textContent = "";
    return;
  }

  if (!records.some((record) => record.key === state.deepDiveSelectedId)) {
    state.deepDiveSelectedId = records[0].key;
  }

  elements.deepDiveList.innerHTML = records
    .map(
      (record) => `
        <button class="deep-dive-item ${record.key === state.deepDiveSelectedId ? "active" : ""}" data-deep-key="${escapeHtml(record.key)}" type="button">
          <strong>${escapeHtml(record.name)}</strong>
          <span>${escapeHtml(record.subtitle)}</span>
        </button>
      `,
    )
    .join("");

  const selected = records.find((record) => record.key === state.deepDiveSelectedId) || records[0];
  elements.deepDiveDetails.innerHTML = renderDeepDiveDetails(selected);
  elements.rawJsonTree.textContent = JSON.stringify(selected.rawPayload, null, 2);
}

function renderEntityCounts(counts) {
  return Object.entries(counts)
    .filter(([, value]) => Number(value) > 0)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, value]) => `<span class="entity-count">${escapeHtml(key)} ${escapeHtml(value)}</span>`)
    .join("");
}

function getDeepDiveRecords(mode) {
  const data = state.deepDive;
  if (!data) {
    return [];
  }

  if (mode === "rooms") {
    return (data.rooms || []).map((room) => ({
      key: `room:${room.id}`,
      name: room.name || `Room ${room.id}`,
      subtitle: `${room.normalized?.device_ids?.length || 0} devices · schedule ${room.normalized?.schedule_id ?? "-"}`,
      normalized: room.normalized || {},
      rawPayload: room.raw || {},
      relationships: {
        "Heating channel": room.heating_channel?.name,
        "Schedule": scheduleLabel(room.schedule),
      },
    }));
  }

  if (mode === "system") {
    return [
      {
        key: "system:hub",
        name: data.system?.normalized?.name || "Wiser Heat Hub",
        subtitle: `${data.system?.normalized?.model || "Hub"} · ${data.system?.normalized?.firmware_version || "firmware unknown"}`,
        normalized: data.system?.normalized || {},
        rawPayload: data.system?.raw || {},
        relationships: {
          "Cloud": data.system?.normalized?.cloud_connection_status,
          "OpenTherm": data.system?.normalized?.opentherm_connection_status,
        },
      },
    ];
  }

  if (mode === "hot_water") {
    if (!data.hot_water) {
      return [
        {
          key: "hot_water:none",
          name: "No hot water channel",
          subtitle: "No HotWater entity reported by the hub",
          normalized: {},
          rawPayload: {},
          relationships: {},
        },
      ];
    }
    return [
      {
        key: `hot_water:${data.hot_water.id}`,
        name: data.hot_water.name || "Hot Water",
        subtitle: `${data.hot_water.normalized?.mode || "Unknown"} · ${data.hot_water.normalized?.current_state || "Unknown"}`,
        normalized: data.hot_water.normalized || {},
        rawPayload: data.hot_water.raw || {},
        relationships: {
          "Schedule": scheduleLabel(data.hot_water.schedule),
        },
      },
    ];
  }

  if (mode === "raw") {
    const source = elements.rawSourceFilter.value;
    const raw = data.raw?.[source] || {};
    return Object.entries(raw).map(([key, value]) => ({
      key: `raw:${source}:${key}`,
      name: key,
      subtitle: Array.isArray(value) ? `${value.length} records` : typeof value,
      normalized: { source, key, records: Array.isArray(value) ? value.length : Object.keys(value || {}).length },
      rawPayload: value,
      relationships: {},
    }));
  }

  return (data.devices || []).map((device) => ({
    key: `device:${device.id}`,
    name: device.name || `${device.product_type}-${device.id}`,
    subtitle: `${device.product_type || "Unknown"} · ${device.room?.name || "No room"} · ${device.field_count || 0} fields`,
    normalized: device.normalized || {},
    rawPayload: device.raw || {},
    relationships: {
      "Room": device.room?.name,
      "Heating channel": device.heating_channel?.name,
      "Schedule": scheduleLabel(device.schedule),
      "Detail source": device.detail_collection,
    },
  }));
}

function renderDeepDiveDetails(record) {
  const fields = Object.entries(record.normalized || {}).slice(0, 18);
  const relationships = Object.entries(record.relationships || {}).filter(([, value]) => value !== undefined && value !== null);
  const rawSections = record.rawPayload && typeof record.rawPayload === "object" && !Array.isArray(record.rawPayload)
    ? Object.entries(record.rawPayload)
    : [["Value", record.rawPayload]];

  return `
    <div class="detail-header">
      <div>
        <h3>${escapeHtml(record.name)}</h3>
        <p class="muted">${escapeHtml(record.subtitle || "")}</p>
      </div>
      <div class="detail-chips">
        ${relationships.map(([key, value]) => `<span class="detail-chip">${escapeHtml(key)}: ${escapeHtml(formatValue(value))}</span>`).join("")}
      </div>
    </div>
    <div class="detail-grid">
      ${fields.map(([key, value]) => renderDetailBox(key, value)).join("")}
    </div>
    ${rawSections.map(([name, value]) => renderFieldTable(name, value)).join("")}
  `;
}

function renderDetailBox(key, value) {
  return `
    <div class="detail-box">
      <span>${escapeHtml(key)}</span>
      <strong>${escapeHtml(formatValue(value))}</strong>
    </div>
  `;
}

function renderFieldTable(title, value) {
  if (value === null || value === undefined) {
    return "";
  }
  const rows = Array.isArray(value)
    ? value.map((item, index) => [String(index), item])
    : typeof value === "object"
      ? Object.entries(value)
      : [["value", value]];
  return `
    <table class="field-table">
      <thead>
        <tr><th colspan="2">${escapeHtml(title)}</th></tr>
      </thead>
      <tbody>
        ${rows
          .map(
            ([key, item]) => `
              <tr>
                <td><code>${escapeHtml(key)}</code></td>
                <td>${escapeHtml(formatValue(item))}</td>
              </tr>
            `,
          )
          .join("")}
      </tbody>
    </table>
  `;
}

function handleDeepDiveSelection(event) {
  const button = event.target.closest("button[data-deep-key]");
  if (!button) {
    return;
  }
  state.deepDiveSelectedId = button.dataset.deepKey;
  renderDeepDive();
}

async function copyRawJson() {
  const text = elements.rawJsonTree.textContent;
  if (!text) {
    return;
  }
  try {
    await navigator.clipboard.writeText(text);
    showToast("Raw JSON copied");
  } catch {
    showToast("Clipboard access was blocked");
  }
}

function scheduleLabel(schedule) {
  if (!schedule) {
    return undefined;
  }
  const id = schedule.raw?.id ?? "-";
  return `${schedule.type || "Schedule"} ${id}`;
}

async function handleRoomAction(event) {
  const button = event.target.closest("button[data-room-action]");
  if (!button) {
    return;
  }
  const roomId = button.dataset.roomId;
  const action = button.dataset.roomAction;
  const input = document.querySelector(`[data-room-input="${roomId}"]`);
  const duration = document.querySelector(`[data-room-duration="${roomId}"]`);
  setBusy(button, true);
  try {
    if (action === "set") {
      await postJson(`/api/rooms/${roomId}/target`, {
        temperature: Number(input.value),
        duration_minutes: duration.value ? Number(duration.value) : null,
      });
    } else if (action === "boost") {
      await postJson(`/api/rooms/${roomId}/boost`, {
        increase_c: 1,
        duration_minutes: duration.value ? Number(duration.value) : 30,
      });
    } else if (action === "cancel") {
      await postJson(`/api/rooms/${roomId}/cancel`, {});
    }
    await refreshStatus(true);
    showToast("Command sent");
  } catch (error) {
    showToast(error.message);
  } finally {
    setBusy(button, false);
  }
}

async function cancelAllOverrides() {
  setBusy(elements.cancelAllButton, true);
  try {
    await postJson("/api/system/cancel-overrides", {});
    await refreshStatus(true);
    showToast("Overrides cancelled");
  } catch (error) {
    showToast(error.message);
  } finally {
    setBusy(elements.cancelAllButton, false);
  }
}

async function handleHotWaterAction(event) {
  const button = event.target.closest("button[data-hot-water-action]");
  if (!button || state.hotWaterId == null) {
    return;
  }
  const action = button.dataset.hotWaterAction;
  setBusy(button, true);
  try {
    if (action === "cancel") {
      await postJson(`/api/hot-water/${state.hotWaterId}/cancel`, {});
    } else {
      await postJson(`/api/hot-water/${state.hotWaterId}/override`, {
        state: action,
        duration_minutes: action === "on" ? 30 : null,
      });
    }
    await refreshStatus(true);
    showToast("Command sent");
  } catch (error) {
    showToast(error.message);
  } finally {
    setBusy(button, false);
  }
}

async function getJson(url) {
  const response = await fetch(url);
  return parseResponse(response);
}

async function postJson(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return parseResponse(response);
}

async function parseResponse(response) {
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.detail || `HTTP ${response.status}`);
  }
  return data;
}

function formatTime(date) {
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  return new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);
}

function temp(value) {
  return value === null || value === undefined ? "-" : `${Number(value).toFixed(1)}C`;
}

function valueOrDash(value) {
  return value === null || value === undefined ? "-" : value;
}

function formatValue(value) {
  if (value === null || value === undefined) {
    return "-";
  }
  if (typeof value === "boolean") {
    return value ? "true" : "false";
  }
  if (typeof value === "number") {
    return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(2)));
  }
  if (typeof value === "string") {
    return value;
  }
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function healthValue(value) {
  if (value === null || value === undefined) {
    return { value: null, className: "" };
  }
  if (value <= 20) {
    return { value, className: "bad" };
  }
  if (value <= 40) {
    return { value, className: "warn" };
  }
  return { value, className: "ok" };
}

function healthPill(health, label) {
  return `<span class="health-pill ${health.className}">${escapeHtml(label)}</span>`;
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function setBusy(button, busy) {
  button.disabled = busy;
  button.dataset.originalText ||= button.textContent;
  button.textContent = busy ? "Working" : button.dataset.originalText;
}

let toastTimer = null;
function showToast(message) {
  elements.toast.textContent = message;
  elements.toast.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => elements.toast.classList.add("hidden"), 4200);
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}
