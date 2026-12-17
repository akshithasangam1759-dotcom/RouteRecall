const $ = (s) => document.querySelector(s);
const api = async (path, body) => {
  const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
};
const md = (s) => esc(s).replace(/^#{1,4} (.*)$/gm, "<b>$1</b>").replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/^\s*[*-] /gm, "• ");
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

let META, current = null, lastRec = null;
const map = L.map("map", { zoomControl: true }).setView([17.42, 78.45], 12);
L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", { attribution: "© OpenStreetMap, © CARTO", maxZoom: 18 }).addTo(map);
const hospLayer = L.layerGroup().addTo(map), callLayer = L.layerGroup().addTo(map);
const hospMarkers = {};

function hospIcon(cls) {
  return L.divIcon({ className: "", html: `<div style="width:14px;height:14px;border-radius:3px;background:${cls};border:2px solid #fff"></div>`, iconSize: [14, 14] });
}

async function init() {
  META = await api("/api/meta");
  $("#backend").textContent = "memory: " + (META.memory_backend === "hindsight" ? `Hindsight (${META.bank_id})` : "local (offline)");
  $("#backend").classList.toggle("on", META.memory_backend === "hindsight");
  $("#llm").textContent = "llm: " + (META.llm || "off (template briefings)");
  $("#llm").classList.toggle("on", !!META.llm);
  for (const h of META.hospitals) {
    hospMarkers[h.id] = L.marker([h.lat, h.lon], { icon: hospIcon("#5ea2ff") }).bindTooltip(h.name).addTo(hospLayer);
    $("#noteHosp").insertAdjacentHTML("beforeend", `<option value="${h.id}">${esc(h.name)}</option>`);
  }
  for (const s of META.hotspots) $("#spotSel").insertAdjacentHTML("beforeend", `<option value="${s.id}">${esc(s.name)}</option>`);
  for (const [k, v] of Object.entries(META.injuries)) $("#injSel").insertAdjacentHTML("beforeend", `<option value="${k}">${esc(v)}</option>`);
  const sc = await api("/api/scenarios");
  $("#scenarios").innerHTML = sc.map((s, i) => `<button class="scenario" data-i="${i}"><div class="t">${esc(s.title)}</div><div class="s">${esc(s.call.injury_label)} · sev ${s.call.severity} · ${s.call.ts.slice(11, 16)}</div></button>`).join("");
  document.querySelectorAll(".scenario").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll(".scenario").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    takeCall(sc[+b.dataset.i].call);
  }));
  refreshStats(); loadBeliefs(); loadCurve();
}

async function refreshStats() {
  const s = await api("/api/memory/stats");
  $("#memcount").textContent = s.seeding.running ? `loading history… ${s.seeding.done}/${s.seeding.total}` : `${s.outcomes} outcomes remembered · ${s.refusals} refusals`;
  if (s.seeding.error) $("#memcount").textContent = "seed error: " + s.seeding.error;
  if (s.seeding.running) setTimeout(refreshStats, 1500); else $("#seedBtn").disabled = false;
}

async function takeCall(call) {
  current = call;
  callLayer.clearLayers();
  L.circleMarker([call.lat, call.lon], { radius: 10, color: "#ff5a4e", fillOpacity: 0.8 }).addTo(callLayer);
  map.setView([call.lat, call.lon], 12);
  $("#callbar").classList.remove("hidden");
  $("#callbar").innerHTML = `<b>☎ ${esc(call.id)}</b> · ${esc(call.location)} · ${esc(call.injury_label)} (severity ${call.severity}/5) · ${esc(call.band_label)} · ${call.ts.replace("T", " ").slice(0, 16)}<br><span class="muted">“${esc(call.caller_note)}”</span>`;
  $("#empty").classList.add("hidden");
  $("#rec").classList.add("hidden");
  $("#outcome").classList.add("hidden");
  $("#empty").classList.remove("hidden");
  $("#empty").textContent = "Checking memory…";
  try {
    const r = await api("/api/recommend", call);
    lastRec = r; render(r);
  } catch (e) { $("#empty").textContent = "Error: " + e.message; }
}

function render(r) {
  $("#empty").classList.add("hidden"); $("#rec").classList.remove("hidden");
  const byId = Object.fromEntries(r.with_memory.map((c) => [c.hospital_id, c]));
  const base = byId[r.baseline_id], top = byId[r.recommended_id];
  const baseNoMem = r.without_memory[0];
  $("#baseName").textContent = baseNoMem.name;
  $("#baseWhy").textContent = `Nearest capable · map ETA ${baseNoMem.map_eta_min} min`;
  $("#recName").textContent = top.name;
  $("#recWhy").textContent = `Expected ${top.expected_min} min to admission` + (base && base.hospital_id !== top.hospital_id ? ` (nearest: ${base.expected_min} min)` : "");
  document.querySelector(".card.copilot").classList.toggle("same", r.recommended_id === r.baseline_id);
  $("#briefing").textContent = r.briefing;
  $("#warnings").innerHTML = (r.warnings || []).map((w) => `<li>${esc(w)}</li>`).join("");
  $("#radio").textContent = r.radio_script ? "📻 " + r.radio_script : "";
  if (r.override_reason) $("#briefing").insertAdjacentHTML("beforeend", `<div class="muted small">Overrode the ranking: ${esc(r.override_reason)}</div>`);
  $("#rankTable tbody").innerHTML = r.with_memory.slice(0, 6).map((c) => {
    const rc = c.p_refusal >= 0.35 ? "risk-hi" : c.p_refusal >= 0.18 ? "risk-mid" : "";
    return `<tr class="${c.hospital_id === r.recommended_id ? "top" : ""}" title="${esc(c.refusal_evidence + " " + c.delay_evidence)}"><td>${c.rank}</td><td>${esc(c.name)}</td><td>${c.map_eta_min}</td><td>${c.road_delay_factor}×</td><td class="${rc}">${Math.round(c.p_refusal * 100)}%</td><td><b>${c.expected_min}</b></td></tr>`;
  }).join("");
  $("#recallMeta").textContent = `· ${r.memory_records} outcomes read · ${r.memories.length} memories recalled · ${r.llm_used}` + (r.tool_calls.length ? ` · ${r.tool_calls.length} extra recall(s) by the agent` : "");
  $("#memories").innerHTML = r.memories.map((m) => `<li><span class="k">${esc(m.kind)}</span>${m.when ? `<span class="muted small">${esc(String(m.when).slice(0, 10))}</span> ` : ""}${esc(m.text)}</li>`).join("") || `<li class="muted">Nothing relevant in memory yet.</li>`;
  for (const [id, mk] of Object.entries(hospMarkers)) mk.setIcon(hospIcon(id === r.recommended_id ? "#ff5a4e" : id === r.baseline_id ? "#9aa0a6" : "#5ea2ff"));
  callLayer.eachLayer((l) => { if (l instanceof L.Polyline && !(l instanceof L.CircleMarker)) callLayer.removeLayer(l); });
  const c = [current.lat, current.lon];
  if (base && base.hospital_id !== top.hospital_id) L.polyline([c, [base.lat, base.lon]], { color: "#9aa0a6", dashArray: "6 6", weight: 3 }).addTo(callLayer);
  L.polyline([c, [top.lat, top.lon]], { color: "#ff5a4e", weight: 4 }).addTo(callLayer);
  map.fitBounds(L.latLngBounds([c, [top.lat, top.lon], ...(base ? [[base.lat, base.lon]] : [])]).pad(0.3));
}

async function dispatch(hid) {
  const o = await api("/api/outcome", { call: current, hospital_id: hid, simulate: true });
  const out = o.outcome;
  const el = $("#outcome");
  el.className = "outcome " + (out.accepted ? "good" : "bad");
  el.innerHTML = `<b>${out.accepted ? "✓ Admitted" : "✗ Refused at the door"}</b> · ${out.time_to_care_min} min to care<br><span class="muted">Retained into memory:</span> ${esc(o.narrative)}`;
  refreshStats(); setTimeout(loadBeliefs, 1500);
}
$("#sendRec").onclick = () => dispatch(lastRec.recommended_id);
$("#sendBase").onclick = () => dispatch(lastRec.baseline_id);

$("#randomBtn").onclick = async () => takeCall(await api("/api/calls/random", {}));
$("#customForm").onsubmit = (e) => {
  e.preventDefault();
  const f = new FormData(e.target), s = META.hotspots.find((h) => h.id === f.get("spot"));
  const [hh, mm] = f.get("time").split(":");
  takeCall({ id: "CUSTOM-" + Date.now().toString().slice(-5), ts: `${META.demo_day}T${hh}:${mm}:00`, lat: s.lat, lon: s.lon, location: s.name, injury: f.get("injury"), severity: +f.get("severity"), caller_note: "Custom call", injury_label: META.injuries[f.get("injury")], band_label: "" });
};
$("#seedBtn").onclick = async () => {
  if (!confirm("Replace memory with 3 weeks of simulated call history?")) return;
  $("#seedBtn").disabled = true; await api("/api/seed", { days: 21, per_day: 8, reset: true }); setTimeout(refreshStats, 500);
};
$("#resetBtn").onclick = async () => { if (confirm("Wipe all memory?")) { await api("/api/reset", {}); refreshStats(); loadBeliefs(); } };

async function loadBeliefs() {
  const b = (await api("/api/beliefs")).beliefs;
  $("#beliefs").innerHTML = b.map((x) => `<div class="belief ${x.severity || ""}"><b>${esc(x.name)}</b><div class="c">${md(x.content)}</div></div>`).join("") || `<div class="muted">No beliefs yet. Load history or dispatch some calls.</div>`;
}
async function loadCurve() {
  try {
    const r = await api("/api/results");
    $("#curveImg").src = "/docs-assets/learning_curve.png?" + Date.now();
    const o = r.overall;
    $("#curveTable").innerHTML = `<table><tr><th></th><th>Map only</th><th>RouteRecall</th></tr>
      <tr><td>Avg min to admission (trap calls)</td><td>${o.trap_map_only_avg_min}</td><td><b>${o.trap_routerecall_avg_min}</b></td></tr>
      <tr><td>Avg min to admission (all calls)</td><td>${o.map_only_avg_min}</td><td><b>${o.routerecall_avg_min}</b></td></tr>
      <tr><td>Refused at the door</td><td>${o.map_only_refusals}</td><td><b>${o.routerecall_refusals}</b></td></tr>
      <tr><td>Calls simulated</td><td colspan=2>${o.calls}</td></tr></table>`;
  } catch { $("#curveTable").textContent = "Run `python -m sim.simulate` to generate the learning curve."; }
}
$("#askForm").onsubmit = async (e) => {
  e.preventDefault(); $("#answer").textContent = "Reflecting…";
  try { $("#answer").innerHTML = md((await api("/api/reflect", { question: new FormData(e.target).get("q") })).answer); } catch (err) { $("#answer").textContent = err.message; }
};
$("#noteForm").onsubmit = async (e) => {
  e.preventDefault(); const f = new FormData(e.target);
  await api("/api/notes", { text: f.get("text"), hospital_id: f.get("hospital") || null, location: current?.location || null });
  $("#noteMsg").textContent = "Remembered. It will be recalled on the next relevant call."; e.target.reset();
};
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active")); t.classList.add("active");
  document.querySelectorAll(".tabpane").forEach((p) => p.classList.add("hidden")); $("#tab-" + t.dataset.tab).classList.remove("hidden");
  if (t.dataset.tab === "beliefs") loadBeliefs();
}));
init();
