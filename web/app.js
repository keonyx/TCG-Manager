"use strict";

const $ = id => document.getElementById(id);
const esc = value => String(value ?? "").replace(/[&<>"']/g, char =>
  ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[char]));
const gameName = game => game === "mtg" ? "Magic" : "Gundam";
const gameClass = game => game === "mtg" ? "magic" : "gundam";
const dot = game => `<span class="game-dot ${gameClass(game)}"></span>`;
const statusName = status => ({available:"Disponible", deck:"En deck", collection:"Colección"}[status] || status);
const formatName = format => ({gun_standard:"Standard", mtg_commander:"Commander"}[format] || format || "Formato no registrado");
const fmt = new Intl.NumberFormat("es-CL");
const money = minor => minor == null ? "—" : new Intl.NumberFormat("es-CL", {
  minimumFractionDigits: 2, maximumFractionDigits: 2
}).format(minor / 100);
const sum = rows => rows.reduce((total, row) => total + row.quantity, 0);
const distinct = rows => new Set(rows.map(row => row.printing_id)).size;
const dateLabel = value => value ? new Date(value).toLocaleString("es-CL", {
  day:"2-digit", month:"short", year:"numeric", hour:"2-digit", minute:"2-digit"
}) : "Sin registros";
const safeUrl = value => {
  try { const url = new URL(value); return url.protocol === "https:" ? url.href : ""; }
  catch { return ""; }
};
let state = {rows:[], imports:[], warnings:[], reviews:[], runs:[], job:{status:"idle"}};
let page = "collection", activeGame = "all", view = "table", selectedDeck = null, pollTimer;

function image(row, cssClass, eager = false) {
  const url = safeUrl(row.image_url);
  if (!url) return `<span class="${cssClass}" role="img" aria-label="Sin imagen"></span>`;
  return `<img class="${cssClass}" src="${esc(url)}" alt="${esc(row.card_name)}" loading="${eager ? "eager" : "lazy"}" referrerpolicy="no-referrer">`;
}

function metric(label, icon, value, note) {
  return `<article class="metric"><div class="metric-label">${label}<span>${icon}</span></div><div class="metric-value">${fmt.format(value)}</div><div class="metric-note">${note}</div></article>`;
}

function deckKey(row) {
  return JSON.stringify([row.game, row.location, row.parent_type, row.parent_name, row.format]);
}

function decks() {
  const grouped = new Map();
  state.rows.filter(row => row.status === "deck").forEach(row => {
    const key = deckKey(row);
    if (!grouped.has(key)) grouped.set(key, []);
    grouped.get(key).push(row);
  });
  return [...grouped.entries()].map(([key, rows]) => ({
    key, rows, game: rows[0].game, name: rows[0].location, format: rows[0].format,
    cover: rows.find(row => row.board === "Commander" && row.image_url) ||
      rows.find(row => row.image_url && rows[0].location.toLowerCase().split(/\s+/)
        .every(word => row.card_name.toLowerCase().includes(word))) ||
      rows.find(row => row.image_url) || rows[0]
  }));
}

function updateMetrics() {
  const rows = state.rows, magic = rows.filter(r => r.game === "mtg"), gundam = rows.filter(r => r.game === "gun");
  const available = rows.filter(r => r.status === "available");
  $("metrics").innerHTML = [
    metric("Cartas físicas", "▦", sum(rows), `${fmt.format(distinct(rows))} impresiones distintas`),
    metric("Magic: The Gathering", "✦", sum(magic), `${distinct(magic)} impresiones · ${decks().filter(d => d.game === "mtg").length} mazos`),
    metric("Gundam Card Game", "◇", sum(gundam), `${distinct(gundam)} impresiones · ${decks().filter(d => d.game === "gun").length} mazos`),
    metric("Disponibles", "↔", sum(available), `${sum(rows.filter(r => r.status === "deck"))} cartas asignadas a decks`)
  ].join("");
  $("deck-count").textContent = decks().length;
  $("last-update").innerHTML = `<strong>Última importación</strong>${esc(dateLabel(state.imports[0]?.imported_at))}`;
}

function updateSetFilter() {
  const old = $("set-filter").value;
  const sets = [...new Set(state.rows.filter(row => activeGame === "all" || row.game === activeGame)
    .map(row => row.set_code))].sort();
  $("set-filter").innerHTML = '<option value="all">Todas las ediciones</option>' +
    sets.map(set => `<option value="${esc(set)}">${esc(set)}</option>`).join("");
  $("set-filter").value = sets.includes(old) ? old : "all";
}

function table(rows) {
  if (!rows.length) return '<div class="empty">No se encontraron cartas con esos filtros.</div>';
  return `<div class="table-scroll"><table><thead><tr><th>Carta</th><th>Edición</th><th>Acabado</th><th>Ubicación</th><th>Copias</th><th>Precio unit.</th></tr></thead>
  <tbody>${rows.map(row => `<tr data-card="${state.rows.indexOf(row)}" tabindex="0" role="button" aria-label="Abrir ${esc(row.card_name)}">
    <td><div class="card-cell">${image(row,"thumb")}<div><div class="card-name">${esc(row.card_name)}</div><div class="card-subtitle">${dot(row.game)} ${gameName(row.game)} · ${esc(row.rarity || "—")}</div></div></div></td>
    <td><span class="number">${esc(row.set_code)}</span><br><span class="muted">${esc(row.collector_number)}</span></td>
    <td>${esc(row.finish)}<br><span class="muted">${esc(row.condition)}</span></td>
    <td><span class="badge ${esc(row.status)}">${esc(statusName(row.status))}</span><br><span class="muted">${esc(row.location)}</span></td>
    <td class="number">${fmt.format(row.quantity)}</td><td class="price">${row.review_required ? '<span class="badge warning">Revisar</span>' : row.market_price_minor == null ? '<span class="muted">Sin precio</span>' : esc(money(row.market_price_minor) + (row.currency ? " " + row.currency : ""))}</td>
    </tr>`).join("")}</tbody></table></div>`;
}

function gallery(rows) {
  if (!rows.length) return '<div class="empty">No se encontraron cartas con esos filtros.</div>';
  return `<div class="card-gallery">${rows.map(row => `<button class="gallery-card" data-card="${state.rows.indexOf(row)}">
  ${image(row,"gallery-image")}<div class="gallery-card-name">${esc(row.card_name)}</div>
  <div class="gallery-card-meta"><span>${esc(row.set_code)} · ${esc(row.finish)}</span><strong>×${row.quantity}</strong></div>
  <div class="gallery-card-meta"><span>${gameName(row.game)}</span><span>${esc(statusName(row.status))}</span></div></button>`).join("")}</div>`;
}

function renderCollection() {
  let rows = [...state.rows];
  const search = $("search").value.trim().toLocaleLowerCase();
  const status = $("status-filter").value, set = $("set-filter").value, sort = $("sort-filter").value;
  rows = rows.filter(row => (activeGame === "all" || row.game === activeGame)
    && (status === "all" || row.status === status)
    && (set === "all" || row.set_code === set)
    && (!search || [row.card_name,row.set_name,row.set_code,row.collector_number,row.location,row.card_type]
      .some(value => String(value ?? "").toLocaleLowerCase().includes(search))));
  const compareName = (a,b) => a.card_name.localeCompare(b.card_name);
  rows.sort(sort === "quantity" ? (a,b) => b.quantity - a.quantity || compareName(a,b)
    : sort === "value" ? (a,b) => (b.review_required ? -1 : b.market_price_minor ?? -1) - (a.review_required ? -1 : a.market_price_minor ?? -1) || compareName(a,b)
    : sort === "set" ? (a,b) => a.set_code.localeCompare(b.set_code) || compareName(a,b) : compareName);
  $("result-count").textContent = `${fmt.format(rows.length)} registros · ${fmt.format(distinct(rows))} impresiones`;
  $("result-quantity").textContent = `${fmt.format(sum(rows))} cartas físicas`;
  $("inventory-description").textContent = state.imports[0] && !state.imports[0].currency ?
    "Precios de Sorted · moneda sin confirmar" : "Cartas, impresiones y ubicaciones registradas.";
  $("inventory-results").innerHTML = view === "grid" ? gallery(rows) : table(rows);
}

function renderDecks() {
  const all = decks();
  if (!all.some(deck => deck.key === selectedDeck)) selectedDeck = all[0]?.key ?? null;
  $("deck-grid").innerHTML = all.length ? all.map((deck,index) =>
    `<button class="deck-card ${deck.key === selectedDeck ? "active" : ""}" data-deck="${index}">${image(deck.cover,"deck-cover")}
       <div><span class="card-subtitle">${dot(deck.game)} ${gameName(deck.game)}</span><h3>${esc(deck.name)}</h3>
       <p>${esc(formatName(deck.format))}</p><span class="deck-quantity">${sum(deck.rows)}</span> <span class="muted">cartas</span></div></button>`).join("")
    : '<div class="empty">Todavía no hay decks. Importa una colección desde Sorted.</div>';
  const deck = all.find(d => d.key === selectedDeck);
  $("deck-detail").hidden = !deck;
  if (!deck) return;
  $("deck-title").textContent = deck.name;
  $("deck-description").textContent = `${gameName(deck.game)} · ${formatName(deck.format)} · Cartas físicas registradas en Sorted`;
  $("deck-tag").textContent = formatName(deck.format);
  const boards = new Map(), types = new Map();
  deck.rows.forEach(row => {
    const board = row.board || "Sin sección";
    boards.set(board, (boards.get(board) || 0) + row.quantity);
    const type = row.card_type || "Sin tipo";
    types.set(type, (types.get(type) || 0) + row.quantity);
  });
  const metrics = [["Cartas", sum(deck.rows)], ["Impresiones", distinct(deck.rows)], ...boards];
  $("deck-stats").innerHTML = metrics.map(([label,value]) => `<div class="deck-stat"><small>${esc(label)}</small><strong>${value}</strong></div>`).join("");
  $("deck-composition").innerHTML = `<div class="composition">${[...types].sort((a,b)=>b[1]-a[1]).map(([type,qty])=>`<span class="badge">${esc(type)} · ${qty}</span>`).join("")}</div>`;
  $("deck-rows").innerHTML = table(deck.rows);
}

function event(title, content) {
  return `<div class="event"><strong>${esc(title)}</strong><p>${esc(content)}</p></div>`;
}
function activityBox(title, contents) {
  return `<article class="activity-box"><h2>${esc(title)}</h2>${contents || '<p class="muted">Sin registros.</p>'}</article>`;
}
function renderActivity() {
  $("activity-results").innerHTML = [
    activityBox("Importaciones de Sorted", state.imports.map(row => event(row.filename,
      `${dateLabel(row.imported_at)} · ${row.total_quantity} cartas · ${row.consolidated_rows} registros`)).join("")),
    activityBox("Catálogos externos", state.runs.map(row => event(dateLabel(row.completed_at || row.started_at),
      `${row.matched} coincidencias · ${row.unmatched} pendientes · ${row.errors} errores`)).join("")),
    activityBox("Revisiones abiertas", state.reviews.map(row => event(row.card_name,row.note)).join("")),
    activityBox("Advertencias de la importación", state.warnings.map(row => event(row.code,row.detail)).join(""))
  ].join("");
}

function render() {
  updateMetrics();
  updateSetFilter();
  renderCollection();
  renderDecks();
  renderActivity();
  $("sync-button").disabled = state.job.status === "running";
  $("sync-button").textContent = state.job.status === "running" ? "↻ Sincronizando…" : "↻ Sincronizar";
}

function setPage(next) {
  page = next;
  ["collection","decks","activity"].forEach(name => $(name + "-page").hidden = name !== page);
  document.querySelectorAll("[data-page]").forEach(button => button.classList.toggle("active",button.dataset.page === page));
  $("breadcrumb").textContent = {collection:"Colección",decks:"Mis decks",activity:"Actividad"}[page];
}

function setGame(game) {
  activeGame = game;
  setPage("collection");
  document.querySelectorAll("#game-tabs [data-game], #games-nav [data-game]").forEach(button =>
    button.classList.toggle("active",button.dataset.game === game));
  updateSetFilter();
  renderCollection();
}

function notice(message, problem = false) {
  $("notice").hidden = false;
  $("notice").classList.toggle("problem",problem);
  $("notice").textContent = message;
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Error de conexión.");
  return data;
}

async function reload() {
  state = await api("/api/state");
  render();
}

function cardDetail(row) {
  const fields = [["Edición",row.set_name],["Código",row.collector_number],["Acabado",row.finish],
    ["Rareza",row.rarity],["Idioma",row.language],["Condición",row.condition],["Copias",row.quantity],
    ["Ubicación",row.location],["Precio unitario",row.review_required ? "Revisión pendiente" :
      money(row.market_price_minor) + (row.market_price_minor != null ? " " + (row.currency || "(moneda sin confirmar)") : "")],
    ["Catálogo",({matched:"Verificado", pending:"Pendiente", unsynced:"Sin sincronizar"})[row.catalog_status]]];
  const review = state.reviews.find(note => note.game === row.game && note.card_name === row.card_name);
  const link = safeUrl(row.canonical_url);
  $("card-detail").innerHTML = `<div class="detail-layout"><div>${image(row,"detail-image",true)}
    <div class="image-credit">${link ? `<a href="${esc(link)}" target="_blank" rel="noreferrer">Ver en ${esc(row.catalog_provider === "scryfall" ? "Scryfall" : "Deckodex")} ↗</a>` : "Imagen no disponible"}</div></div>
    <div class="detail-right"><span class="card-subtitle">${dot(row.game)} ${gameName(row.game)}</span><h2>${esc(row.card_name)}</h2>
    <p>${esc(row.card_type || "Tipo sin confirmar")}</p><div class="details-grid">${fields.map(([label,value])=>
      `<div><small>${esc(label)}</small><strong>${esc(value ?? "—")}</strong></div>`).join("")}</div>
    ${row.rules_text ? `<h3>Texto de la carta</h3><p>${esc(row.rules_text)}</p>` : ""}
    ${review ? `<h3>Revisión física</h3><p>${esc(review.note)}</p>` : ""}
    ${row.catalog_issue ? `<h3>Incidencia de catálogo</h3><p>${esc(row.catalog_issue)}</p>` : ""}
    </div></div>`;
  $("card-dialog").showModal();
}

document.addEventListener("click", event => {
  const card = event.target.closest("[data-card]");
  if (card) cardDetail(state.rows[Number(card.dataset.card)]);
  const deck = event.target.closest("[data-deck]");
  if (deck) { selectedDeck = decks()[Number(deck.dataset.deck)].key; renderDecks(); }
  const nav = event.target.closest("[data-page]");
  if (nav) setPage(nav.dataset.page);
  const game = event.target.closest("[data-game]");
  if (game) setGame(game.dataset.game);
});
document.addEventListener("keydown", event => {
  if ((event.key === "Enter" || event.key === " ") && event.target.matches("tr[data-card]")) {
    event.preventDefault(); cardDetail(state.rows[Number(event.target.dataset.card)]);
  }
});
["search","status-filter","set-filter","sort-filter"].forEach(id => $(id).addEventListener(id === "search" ? "input" : "change",renderCollection));
["table","grid"].forEach(mode => $(mode+"-view").addEventListener("click",() => {
  view=mode;
  ["table","grid"].forEach(item => $(item+"-view").classList.toggle("selected",item===view));
  renderCollection();
}));
$("close-card").addEventListener("click",()=> $("card-dialog").close());
$("card-dialog").addEventListener("click",event=> { if(event.target === $("card-dialog")) $("card-dialog").close(); });
$("import-button").addEventListener("click",()=>{
  $("import-form").reset(); $("currency").value = state.imports[0]?.currency || "";
  $("import-error").textContent = ""; $("import-dialog").showModal();
});
$("close-import").addEventListener("click",()=> $("import-dialog").close());
$("import-form").addEventListener("submit",async event=>{
  event.preventDefault();
  const file = $("csv-file").files[0];
  if (!file || !$("full-confirm").checked) return;
  $("submit-import").disabled = true; $("import-error").textContent = "";
  try {
    const result = await api("/api/import",{method:"POST",headers:{"X-TCG-Token":state.token,
      "X-Filename":encodeURIComponent(file.name),"X-Full-Snapshot":"yes","X-Currency":$("currency").value,
      "Content-Type":"application/octet-stream"},body:file});
    $("import-dialog").close();
    await reload();
    notice(result.status === "unchanged" ? "Esta instantánea ya estaba importada." :
      `Importación completada: ${result.quantity} cartas.`);
  } catch(error) { $("import-error").textContent=error.message; }
  finally { $("submit-import").disabled=false; }
});
async function pollSync() {
  clearTimeout(pollTimer);
  try {
    await reload();
    const job=state.job;
    if (job.status === "running") { pollTimer=setTimeout(pollSync,1300); return; }
    if (job.status === "complete") {
      const result=job.result;
      notice(`Catálogo actualizado: ${result.matched}/${result.total} coincidencias · ${result.unmatched} pendientes · ${result.errors} errores.`,
        Boolean(result.unmatched || result.errors));
    } else if (job.status === "error") notice(job.message,true);
  } catch(error) { notice(error.message,true); $("sync-button").disabled=false; }
}
$("sync-button").addEventListener("click",async()=>{
  $("sync-button").disabled=true;
  try {
    await api("/api/sync",{method:"POST",headers:{"X-TCG-Token":state.token}});
    notice("Sincronizando los catálogos de Magic y Gundam…");
    pollSync();
  } catch(error) { notice(error.message,true); $("sync-button").disabled=false; }
});
reload().then(()=>{ if(state.job.status === "running") pollSync(); })
  .catch(error=>notice("No se pudo cargar la colección: "+error.message,true));
