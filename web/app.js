/* Просмотрщик пожаров: карта, поиск сцен MPC, FIRMS, выгрузка. */

const $ = (id) => document.getElementById(id);

const state = {
  aoi: null,
  sensor: "sentinel2",
  dates: [],
  selectedDate: null,
  searchId: null,
  maxCloud: 60,
  layers: [],
  activeLayer: null,
  selectedLayerId: null,
  firms: null,
};

/* ---------- карта ---------- */

const map = L.map("map", { zoomControl: true, minZoom: 2 }).setView([61.5, 105], 4);

const baseEsri = L.tileLayer(
  "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
  { maxZoom: 19, attribution: "Esri, Maxar, Earthstar Geographics" }
);
const baseOsm = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: "&copy; OpenStreetMap contributors",
});

baseEsri.addTo(map);
L.control
  .layers(
    { "Esri Imagery": baseEsri, OpenStreetMap: baseOsm },
    null,
    { position: "topright", collapsed: true }
  )
  .addTo(map);

L.control.scale({ position: "bottomleft", imperial: false }).addTo(map);

const coordBox = L.control({ position: "bottomleft" });
coordBox.onAdd = () => {
  const div = L.DomUtil.create("div", "coord-box");
  div.textContent = "—";
  return div;
};
coordBox.addTo(map);
map.on("mousemove", (e) => {
  const el = document.querySelector(".coord-box");
  if (el) el.textContent = `${e.latlng.lng.toFixed(5)}, ${e.latlng.lat.toFixed(5)}`;
});

const drawn = new L.FeatureGroup().addTo(map);
const aoiGroup = new L.FeatureGroup().addTo(map);
const previewGroup = L.layerGroup().addTo(map);
const firesGroup = L.layerGroup().addTo(map);

const drawControl = new L.Control.Draw({
  draw: {
    polygon: { allowIntersection: false, showArea: true, shapeOptions: { color: "#d9480f", weight: 2 } },
    rectangle: { shapeOptions: { color: "#d9480f", weight: 2 } },
    polyline: false,
    circle: false,
    circlemarker: false,
    marker: false,
  },
  edit: { featureGroup: drawn, remove: true },
});
map.addControl(drawControl);

map.on(L.Draw.Event.CREATED, (event) => {
  drawn.addLayer(event.layer);
  setNote(
    "aoiNote",
    "Контур нарисован. Нажмите «Зафиксировать область» (если фигур несколько — возьмётся последняя).",
    "warn"
  );
});

function startDrawing(type) {
  const mode = drawControl._toolbars.draw._modes[type];
  if (!mode || !mode.handler) {
    toast("Инструмент рисования не загрузился. Обновите страницу.", "err", 6000);
    return;
  }
  Object.values(drawControl._toolbars.draw._modes).forEach((m) => {
    if (m.handler) m.handler.disable();
  });
  mode.handler.enable();
  map.getContainer().style.cursor = "crosshair";
  setNote(
    "aoiNote",
    type === "polygon"
      ? "Кликайте по карте, двойной клик — завершить."
      : "Растяните прямоугольник на карте.",
    "warn"
  );
}

document.getElementById("drawPolygon").addEventListener("click", () => startDrawing("polygon"));
document.getElementById("drawRectangle").addEventListener("click", () => startDrawing("rectangle"));
map.on("draw:drawstop", () => { map.getContainer().style.cursor = ""; });
map.on("draw:created", () => { map.getContainer().style.cursor = ""; });

/* ---------- утилиты ---------- */

let toastTimer = null;

function toast(text, kind = "", ms = 6000) {
  const el = $("toast");
  el.textContent = text;
  el.className = `toast ${kind}`;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), ms);
}

function setNote(id, text, kind = "") {
  const el = $(id);
  if (!el) return;
  el.textContent = text;
  el.className = `note ${kind}`;
}

function setBusy(button, busy, busyText) {
  if (!button) return;
  if (busy) {
    button.dataset.label = button.textContent;
    button.textContent = busyText;
    button.disabled = true;
  } else {
    if (button.dataset.label) button.textContent = button.dataset.label;
    button.disabled = false;
  }
}

async function api(path, payload) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    /* не JSON */
  }
  if (!response.ok) {
    throw new Error((data && data.error) || `HTTP ${response.status}`);
  }
  return data;
}

function toIsoDate(date) {
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function isoDaysAgo(days) {
  const date = new Date();
  date.setDate(date.getDate() - days);
  return toIsoDate(date);
}

function todayIso() {
  return toIsoDate(new Date());
}

function addDays(iso, days) {
  const date = new Date(iso + "T00:00:00Z");
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function requireAoi() {
  if (!state.aoi) throw new Error("Сначала нарисуйте и зафиксируйте область интереса.");
  return state.aoi;
}
/* ---------- область ---------- */

function resetResults() {
  state.dates = [];
  state.selectedDate = null;
  state.searchId = null;
  state.layers = [];
  state.selectedLayerId = null;
  $("dateList").innerHTML = "";
  $("mosaicInfo").textContent = "";
  previewGroup.clearLayers();
  $("layerList").innerHTML = '<p class="note">Сначала выберите дату снимка.</p>';
  firesGroup.clearLayers();
  state.firms = null;
  $("firmsStats").classList.add("hidden");
  $("firmsWarnings").innerHTML = "";
  $("firmsCsv").disabled = true;
  $("firmsShp").disabled = true;
  const firmsVisible = $("firmsVisible");
  if (firmsVisible) {
    firmsVisible.checked = true;
    firmsVisible.disabled = true;
  }
}

$("fixAoi").addEventListener("click", async () => {
  try {
    const layers = drawn.getLayers();
    if (!layers.length) throw new Error("Сначала нарисуйте полигон или прямоугольник на карте.");

    const layer = layers[layers.length - 1];
    const feature = layer.toGeoJSON();
    const aoi = feature.geometry;

    const info = await api("/api/aoi", { aoi });

    state.aoi = aoi;
    drawn.clearLayers();
    aoiGroup.clearLayers();
    L.geoJSON(aoi, {
      style: { color: "#39a0ff", weight: 2, dashArray: "7 5", fillOpacity: 0.03 },
    }).addTo(aoiGroup);

    aoiGroup.getLayers()[0].bindTooltip("Область интереса", { permanent: false });
    map.fitBounds(L.geoJSON(aoi).getBounds(), { padding: [30, 30] });

    const stats = $("aoiStats");
    stats.classList.remove("hidden");
    stats.textContent =
      `Площадь: ${info.area_ha.toLocaleString("ru-RU")} га` +
      `  ·  ${(info.area_ha / 100).toFixed(1)} км²\n` +
      `Периметр: ${info.perimeter_km.toFixed(1)} км  ·  UTM ${info.utm_epsg}`;

    setNote("aoiNote", "✅ Область зафиксирована", "ok");
    resetResults();
    toast("Область зафиксирована. Теперь найдите снимки.", "ok", 3500);
  } catch (error) {
    toast(error.message, "err", 8000);
  }
});

/* ---------- поиск сцен ---------- */

const maxCloudInput = $("maxCloud");
maxCloudInput.addEventListener("input", () => {
  state.maxCloud = Number(maxCloudInput.value);
  $("cloudValue").textContent = `${state.maxCloud}%`;
});

function renderDates(dates) {
  const list = $("dateList");
  list.innerHTML = "";

  if (!dates.length) {
    list.innerHTML =
      '<p class="note">За этот период сцен не найдено. Расширьте период или поднимите порог облачности.</p>';
    return;
  }

  dates.forEach((entry) => {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "date-item";
    const cloud =
      entry.cloud_min === null
        ? "облачность н/д"
        : `облака ${entry.cloud_min}%${entry.cloud_mean !== entry.cloud_min ? ` (ср. ${entry.cloud_mean}%)` : ""}`;
    item.innerHTML =
      `<span>${esc(entry.date)}</span>` +
      `<span class="scenes">${entry.scenes} сц.</span>` +
      `<span class="cloud">${esc(cloud)}</span>`;
    item.addEventListener("click", () => selectDate(entry.date, item));
    list.appendChild(item);
  });
}

$("searchBtn").addEventListener("click", async () => {
  const button = $("searchBtn");
  try {
    const aoi = requireAoi();
    const start = $("dateStart").value;
    const end = $("dateEnd").value;
    if (!start || !end) throw new Error("Укажите период поиска снимков.");
    if (end < start) throw new Error("Конец периода раньше начала.");

    setBusy(button, true, "⏳ Ищу сцены…");
    const data = await api("/api/search", {
      aoi,
      sensor: state.sensor,
      start,
      end,
      max_cloud: state.maxCloud,
    });

    state.dates = data.dates;
    renderDates(data.dates);
    setNote("mosaicInfo", `Найдено дат: ${data.dates.length}. Выберите строку, чтобы посмотреть снимок.`);
    toast(`Найдено дат: ${data.dates.length}`, data.dates.length ? "ok" : "wait", 3500);
  } catch (error) {
    toast(error.message, "err", 9000);
  } finally {
    setBusy(button, false);
  }
});

async function selectDate(date, element) {
  try {
    const aoi = requireAoi();
    document.querySelectorAll(".date-item").forEach((el) => el.classList.remove("active"));
    element?.classList.add("active");

    setNote("mosaicInfo", `⏳ Готовлю мозаику за ${date}…`);

    const data = await api("/api/mosaic", {
      aoi,
      sensor: state.sensor,
      date,
      max_cloud: state.maxCloud,
    });

    state.selectedDate = date;
    state.searchId = data.searchid;
    state.layers = data.layers;
    state.activeLayer = null;
    state.selectedLayerId = null;

    renderLayers(data.layers);
    const coverage = data.coverage ?? 1;
    const pct = Math.round(coverage * 100);
    setNote("mosaicInfo", `✅ ${date} · сцен: ${data.scenes} · покрытие ${pct}%`,
      coverage >= 0.9 ? "ok" : "");
    if (coverage < 0.9) {
      toast(`Сцены покрывают только ${pct}% области. Попробуйте Landsat или больший период.`,
        "wait", 9000);
    }
    applySceneDates(date);
  } catch (error) {
    setNote("mosaicInfo", "");
    toast(error.message, "err", 9000);
  }
}

/* ---------- слои ---------- */

function renderLayers(layers) {
  const list = $("layerList");
  list.innerHTML = "";
  previewGroup.clearLayers();

  layers.forEach((layer, index) => {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "radio";
    input.name = "composite";
    input.value = layer.id;
    input.checked = index === 0;

    const tile = L.tileLayer(layer.url, {
      opacity: Number($("opacity").value) / 100,
      maxZoom: 16,
      zIndex: 10,
      attribution: "Copernicus / USGS via Microsoft Planetary Computer",
    });

    input.addEventListener("change", () => {
      previewGroup.clearLayers();
      state.activeLayer = tile;
      state.selectedLayerId = layer.id;
      tile.addTo(previewGroup);
    });

    label.appendChild(input);
    label.appendChild(document.createTextNode(layer.title));
    list.appendChild(label);

    if (index === 0) {
      state.activeLayer = tile;
      state.selectedLayerId = layer.id;
      tile.addTo(previewGroup);
    }
  });

  if (!layers.length) {
    list.innerHTML = '<p class="note">Для этой даты нет композитов.</p>';
  }
}

$("opacity").addEventListener("input", () => {
  const value = Number($("opacity").value);
  $("opacityValue").textContent = `${value}%`;
  if (state.activeLayer) state.activeLayer.setOpacity(value / 100);
});

$("sensor").addEventListener("change", () => {
  state.sensor = $("sensor").value;
  updateResolutionOptions();
  if (state.aoi) resetResults();
});

function updateResolutionOptions() {
  const select = $("tifResolution");
  const options = state.sensor === "sentinel2" ? ["10", "20", "30", "60"] : ["30", "60", "120"];
  select.innerHTML = options.map((value) => `<option value="${value}">${value} м</option>`).join("");
}
/* ---------- FIRMS ---------- */

function applySceneDates(date) {
  $("firmsEnd").value = date;
  $("firmsStart").value = addDays(date, -2);
}

$("useSceneDate").addEventListener("click", () => {
  if (!state.selectedDate) {
    toast("Сначала выберите дату снимка.", "wait", 4000);
    return;
  }
  applySceneDates(state.selectedDate);
});

$("firmsBtn").addEventListener("click", async () => {
  const button = $("firmsBtn");
  try {
    const aoi = requireAoi();
    const start = $("firmsStart").value;
    const end = $("firmsEnd").value;
    if (!start || !end) throw new Error("Укажите период FIRMS.");

    const sources = [...document.querySelectorAll(".checks input:checked")].map((el) => el.value);
    if (!sources.length) throw new Error("Выберите хотя бы один источник FIRMS.");

    const minConfidence = $("confidence").value;
    setBusy(button, true, "⏳ Загружаю FIRMS…");

    const data = await api("/api/firms", {
      aoi,
      start,
      end,
      sources,
      min_confidence: minConfidence,
    });

    state.firms = data;
    renderFirms(data);
    renderWarnings(data.warnings || []);
  } catch (error) {
    toast(error.message, "err", 10000);
  } finally {
    setBusy(button, false);
  }
});

function confidenceColor(label) {
  if (label === "high") return "#c92a2a";
  if (label === "nominal") return "#e8590c";
  return "#e8b30c";
}

function renderFirms(data) {
  firesGroup.clearLayers();
  const features = data.features || [];

  features.forEach((feature) => {
    const p = feature.properties;
    const [lon, lat] = feature.geometry.coordinates;
    const frp = p.frp ?? 0;
    const radius = Math.max(3.2, Math.min(11, 3.2 + Math.sqrt(Math.max(frp, 0)) * 0.8));
    const time = (p.acq_time || "").replace(/^(\d{2})(\d{2})$/, "$1:$2");

    const marker = L.circleMarker([lat, lon], {
      radius,
      color: "#7a1f1f",
      weight: 1,
      fillColor: confidenceColor(p.confidence_label),
      fillOpacity: 0.85,
    });

    marker.bindPopup(
      `<b>${esc(p.source_title)}</b><br>` +
        `${esc(p.acq_date)} ${esc(time)}<br>` +
        `Уверенность: <b>${esc(p.confidence_label)}</b> (${esc(p.confidence_raw)})<br>` +
        `FRP: ${p.frp === null ? "—" : esc(p.frp) + " МВт"}<br>` +
        `Яркость: ${p.brightness === null ? "—" : esc(p.brightness) + " K"}<br>` +
        `Спутник: ${esc(p.satellite)} / ${esc(p.instrument)}<br>` +
        `<span style="color:#666">${lon.toFixed(5)}, ${lat.toFixed(5)}</span>`
    );
    marker.addTo(firesGroup);
  });

  const firmsVisible = $("firmsVisible");
  if (firmsVisible) {
    firmsVisible.disabled = false;
    firmsVisible.checked = true;
  }
  firesGroup.addTo(map);

  const stats = $("firmsStats");
  stats.classList.remove("hidden");
  const bySource = Object.entries(data.stats?.by_source || {})
    .map(([name, count]) => `${name}: ${count}`)
    .join(" · ");

  stats.textContent =
    `Точек: ${data.stats?.total ?? 0}\n` +
    (bySource ? `Источники: ${bySource}\n` : "") +
    `Период: ${data.stats?.first_date || "—"} — ${data.stats?.last_date || "—"}` +
    (data.stats?.max_frp !== null && data.stats?.max_frp !== undefined
      ? `\nМакс. FRP: ${data.stats.max_frp} МВт`
      : "");

  $("firmsCsv").disabled = !features.length;
  $("firmsShp").disabled = !features.length;

  if (features.length) {
    map.fitBounds(L.geoJSON({ type: "FeatureCollection", features }).getBounds(), {
      padding: [40, 40],
      maxZoom: 12,
    });
  }
}

$("firmsVisible").addEventListener("change", () => {
  if (!state.firms || !(state.firms.features || []).length) return;
  if ($("firmsVisible").checked) {
    firesGroup.addTo(map);
  } else {
    map.removeLayer(firesGroup);
  }
});

function renderWarnings(warnings) {
  const box = $("firmsWarnings");
  box.innerHTML = "";
  warnings.forEach((text) => {
    const p = document.createElement("p");
    p.textContent = "⚠ " + text;
    box.appendChild(p);
  });
}

/* ---------- выгрузка ---------- */

function contourFeatures() {
  const layers = drawn.getLayers();
  const now = new Date().toISOString();

  if (layers.length) {
    return layers.map((layer, index) => {
      const feature = layer.toGeoJSON();
      feature.properties = {
        name: `Контур ${index + 1}`,
        source: "operator",
        created_at: now,
      };
      return feature;
    });
  }

  if (state.aoi) {
    return [
      {
        type: "Feature",
        geometry: state.aoi,
        properties: { name: "AOI", source: "operator", created_at: now },
      },
    ];
  }
  return [];
}

function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

async function downloadFromApi(path, payload, fallbackName, button, busyText) {
  try {
    setBusy(button, true, busyText);
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (!response.ok) {
      let data = null;
      try {
        data = await response.json();
      } catch {
        /* ignore */
      }
      throw new Error((data && data.error) || `HTTP ${response.status}`);
    }

    const blob = await response.blob();
    const disposition = response.headers.get("Content-Disposition") || "";
    const match = disposition.match(/filename="([^"]+)"/);
    const name = match ? match[1] : fallbackName;
    saveBlob(blob, name);
    toast(`Файл готов: ${name}`, "ok", 4000);
  } catch (error) {
    toast(error.message, "err", 10000);
  } finally {
    setBusy(button, false);
  }
}

$("exportShp").addEventListener("click", () => {
  const features = contourFeatures();
  if (!features.length) {
    toast("Нет контура для выгрузки: нарисуйте фигуру или зафиксируйте область.", "err", 7000);
    return;
  }
  downloadFromApi(
    "/api/export/shp",
    { features, name: `contour_${todayIso()}` },
    "contour.zip",
    $("exportShp"),
    "⏳ Собираю SHP…"
  );
});

$("exportGeojson").addEventListener("click", () => {
  const features = contourFeatures();
  if (!features.length) {
    toast("Нет контура для выгрузки.", "err", 6000);
    return;
  }
  downloadFromApi(
    "/api/export/geojson",
    { features, name: `contour_${todayIso()}` },
    "contour.geojson",
    $("exportGeojson"),
    "⏳…"
  );
});

$("exportKml").addEventListener("click", () => {
  const features = contourFeatures();
  if (!features.length) {
    toast("Нет контура для выгрузки.", "err", 6000);
    return;
  }
  downloadFromApi(
    "/api/export/kml",
    { features, name: `contour_${todayIso()}` },
    "contour.kml",
    $("exportKml"),
    "⏳…"
  );
});

$("firmsCsv").addEventListener("click", () => {
  const features = state.firms?.features || [];
  if (!features.length) {
    toast("Сначала загрузите точки FIRMS.", "err", 6000);
    return;
  }
  const rows = [
    ["lat", "lon", "acq_date", "acq_time", "satellite", "instrument", "confidence_raw",
     "confidence", "confidence_label", "frp", "brightness", "daynight", "source", "source_title"],
  ];
  features.forEach((feature) => {
    const p = feature.properties;
    rows.push([
      feature.geometry.coordinates[1],
      feature.geometry.coordinates[0],
      p.acq_date, p.acq_time, p.satellite, p.instrument, p.confidence_raw,
      p.confidence, p.confidence_label, p.frp ?? "", p.brightness ?? "", p.daynight,
      p.source, p.source_title,
    ]);
  });

  const csv = rows
    .map((row) => row.map((value) => `"${String(value ?? "").replaceAll('"', '""')}"`).join(","))
    .join("\r\n");

  saveBlob(new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8" }),
    `fires_${$("firmsStart").value}_${$("firmsEnd").value}.csv`);
});

$("firmsShp").addEventListener("click", () => {
  const features = state.firms?.features || [];
  if (!features.length) {
    toast("Сначала загрузите точки FIRMS.", "err", 6000);
    return;
  }
  downloadFromApi(
    "/api/export/shp",
    { features, name: `fires_${$("firmsStart").value}_${$("firmsEnd").value}` },
    "fires.zip",
    $("firmsShp"),
    "⏳ Собираю SHP…"
  );
});

$("exportTif").addEventListener("click", () => {
  try {
    const aoi = requireAoi();
    if (!state.selectedDate) throw new Error("Сначала выберите дату снимка.");

    downloadFromApi(
      "/api/export/geotiff",
      {
        aoi,
        sensor: state.sensor,
        date: state.selectedDate,
        mode: $("tifMode").value,
        layer: state.selectedLayerId || "",
        resolution: Number($("tifResolution").value),
        mask_clouds: $("maskClouds").checked,
        max_cloud: state.maxCloud,
      },
      "scene.tif",
      $("exportTif"),
      "⏳ Режу GeoTIFF…"
    );
  } catch (error) {
    toast(error.message, "err", 8000);
  }
});
/* ---------- оригиналы MPC ---------- */

async function showOriginals() {
  const button = $("originalsBtn");
  try {
    const aoi = requireAoi();
    if (!state.selectedDate) throw new Error("Сначала выберите дату снимка.");
    setBusy(button, true, "⏳ Готовлю ссылки…");
    const data = await api("/api/scene/assets", {
      aoi,
      sensor: state.sensor,
      date: state.selectedDate,
      max_cloud: state.maxCloud,
    });
    renderOriginals(data.items || []);
  } catch (error) {
    toast(error.message, "err", 9000);
  } finally {
    setBusy(button, false);
  }
}

function renderOriginals(items) {
  const box = $("originalsList");
  box.innerHTML = "";
  if (!items.length) {
    box.innerHTML = '<p class="note">Сцен не найдено.</p>';
    return;
  }

  items.forEach((item) => {
    const block = document.createElement("div");
    block.className = "original-item";

    const meta = document.createElement("div");
    meta.className = "original-meta";
    meta.textContent =
      `${item.date || ""} · ${item.id || ""}` +
      (item.cloud !== null && item.cloud !== undefined ? ` · облака ${item.cloud}%` : "");
    block.appendChild(meta);

    const links = document.createElement("div");
    links.className = "original-links";
    (item.assets || []).forEach((asset) => {
      const link = document.createElement("a");
      link.href = asset.href;
      link.target = "_blank";
      link.rel = "noopener";
      const size = asset.size ? ` · ${(asset.size / 1048576).toFixed(0)} МБ` : "";
      link.textContent = `${asset.title}${asset.gsd ? ` (${asset.gsd} м)` : ""}${size}`;
      links.appendChild(link);
    });
    block.appendChild(links);
    box.appendChild(block);
  });

  const note = document.createElement("p");
  note.className = "hint small";
  note.textContent =
    "Это полные тайлы MPC (COG GeoTIFF), не обрезанные по AOI. " +
    "Ссылки живут около часа; если истекли — нажмите кнопку снова.";
  box.appendChild(note);
}

document.getElementById("originalsBtn").addEventListener("click", showOriginals);

/* ---------- настройки ---------- */

async function loadConfig() {
  try {
    const response = await fetch("/api/config");
    const cfg = await response.json();
    const status = $("keyStatus");
    if (cfg.server_mode) {
      const card = document.getElementById("settingsCard");
      if (card) card.classList.add("hidden");
      if (!cfg.has_firms_key) {
        const box = document.getElementById("firmsWarnings");
        box.innerHTML =
          "<p>⚠ Ключ NASA FIRMS не настроен на сервере. Обратитесь к администратору.</p>";
      }
      return;
    }

    if (cfg.has_firms_key) {
      status.textContent = "✅ MAP_KEY задан";
      status.className = "note ok";
    } else {
      status.textContent = "⚠ MAP_KEY не задан — точки FIRMS загружаться не будут.";
      status.className = "note";
    }
  } catch {
    /* игнорируем */
  }
}

$("saveKey").addEventListener("click", async () => {
  const input = $("firmsKey");
  const value = input.value.trim();
  if (!value) {
    toast("Вставьте ключ или оставьте поле пустым, чтобы не менять.", "wait", 5000);
    return;
  }
  try {
    await api("/api/config", { firms_map_key: value });
    input.value = "";
    await loadConfig();
    toast("Ключ сохранён локально.", "ok", 4000);
  } catch (error) {
    toast(error.message, "err", 8000);
  }
});

/* ---------- старт ---------- */

$("dateEnd").value = isoDaysAgo(0);
$("dateStart").value = isoDaysAgo(30);
$("firmsEnd").value = isoDaysAgo(0);
$("firmsStart").value = isoDaysAgo(8);
updateResolutionOptions();
loadConfig();

toast("Нарисуйте область интереса на карте (кнопка ✏️ слева сверху).", "", 7000);