"use strict";

const $ = id => document.getElementById(id);
const esc = value => String(value ?? "").replace(/[&<>"']/g, char =>
  ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[char]));
const gameName = game => game === "mtg" ? "Magic" : "Gundam";
const gameClass = game => game === "mtg" ? "magic" : "gundam";
const dot = game => `<span class="game-dot ${gameClass(game)}"></span>`;
const statusName = status => ({available:"Disponible", deck:"En deck", collection:"Colección"}[status] || status);
const formatName = format => ({gun_standard:"Standard", gun_bo3:"Best of Three", gun_casual:"Casual", mtg_commander:"Commander",
  mtg_standard:"Standard", mtg_pioneer:"Pioneer", mtg_modern:"Modern", mtg_pauper:"Pauper",
  mtg_casual:"Casual"}[format] || format || "Formato no registrado");
const fmt = new Intl.NumberFormat("es-CL");
const money = minor => minor == null ? "—" : new Intl.NumberFormat("es-CL", {
  minimumFractionDigits: 2, maximumFractionDigits: 2
}).format(minor / 100);
const sum = rows => rows.reduce((total, row) => total + row.quantity, 0);
const distinct = rows => new Set(rows.map(row => row.printing_id)).size;
const counted = (quantity, singular, plural) => `${fmt.format(quantity)} ${quantity === 1 ? singular : plural}`;
const dateLabel = value => value ? new Date(value).toLocaleString("es-CL", {
  day:"2-digit", month:"short", year:"numeric", hour:"2-digit", minute:"2-digit"
}) : "Sin registros";
const safeUrl = value => {
  try { const url = new URL(value); return url.protocol === "https:" ? url.href : ""; }
  catch { return ""; }
};
let state = {rows:[], lists:[], conflicts:[], imports:[], warnings:[], reviews:[], runs:[], operations:[], deck_plans:[], job:{status:"idle"}};
let page = "collection", activeGame = "all", view = "table", selectedDeck = null, selectedFolder = null, pollTimer;
let editingList = null, listKind = "Folder", moveContext = {};
let collectionPage = 0;
const PAGE_SIZE = 50;

function image(row, cssClass, eager = false) {
  const url = safeUrl(row.image_url);
  if (!url) return `<span class="${cssClass}" role="img" aria-label="Sin imagen"></span>`;
  return `<img class="${cssClass}" src="${esc(url)}" alt="${esc(row.card_name)}" loading="${eager ? "eager" : "lazy"}" referrerpolicy="no-referrer">`;
}

function metric(label, icon, value, note) {
  return `<article class="metric"><div class="metric-label">${label}<span>${icon}</span></div><div class="metric-value">${fmt.format(value)}</div><div class="metric-note">${note}</div></article>`;
}

function organizedLists(kind) {
  return state.lists.filter(list => list.kind === kind).map(list => {
    const rows = state.rows.filter(row => row.location_key === list.key);
    return {...list, rows,
      cover: rows.find(row => row.board === "Commander" && row.image_url) ||
        rows.find(row => row.image_url && list.name.toLowerCase().split(/\s+/)
          .every(word => row.card_name.toLowerCase().includes(word))) ||
        rows.find(row => row.image_url) || rows[0]};
  });
}
const decks = () => organizedLists("Deck");
const folders = () => organizedLists("Folder");

function updateMetrics() {
  const rows = state.rows, magic = rows.filter(r => r.game === "mtg"), gundam = rows.filter(r => r.game === "gun");
  const available = rows.filter(r => r.status !== "deck");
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
  const oldLocation = $("location-filter").value;
  const lists = state.lists.filter(list => activeGame === "all" || list.game === activeGame);
  $("location-filter").innerHTML = '<option value="all">Todas las listas</option>' +
    lists.map(list => `<option value="${esc(list.key)}">${esc(list.name)} · ${gameName(list.game)}</option>`).join("");
  $("location-filter").value = lists.some(list => list.key === oldLocation) ? oldLocation : "all";
}

function groupRows(rows) {
  const groups = new Map();
  for (const row of rows) {
    // An exact printing includes the full collector number (including alternate-art suffixes),
    // edition, finish and language. Only copies of that printing share an inventory row.
    const key = row.printing_id;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  return [...groups.values()].map(members => ({members, row:members.find(row=>row.image_url) || members[0],
    quantity:sum(members), locations:new Set(members.map(row=>row.location_key)).size,
    priceCurrency:members.find(row=>!row.review_required && row.market_price_minor != null)?.currency || "",
    price:Math.max(-1,...members.map(row=>row.review_required ? -1 : row.market_price_minor ?? -1))}));
}

const groupAttr = group => group.members.length === 1 ? `data-card="${state.rows.indexOf(group.row)}"` :
  `data-group="${group.members.map(row=>state.rows.indexOf(row)).join(",")}"`;
function priceSummary(rows, explicitCurrency = false) {
  const prices = new Map();
  for (const row of rows) {
    if (row.review_required || row.market_price_minor == null) continue;
    const currency = row.currency || "";
    const values = prices.get(currency) || [];
    values.push(row.market_price_minor);
    prices.set(currency, values);
  }
  const values = [...prices].map(([currency, amounts]) => {
    const low = Math.min(...amounts), high = Math.max(...amounts);
    const amount = low === high ? money(low) : `${money(low)}–${money(high)}`;
    return `${amount}${currency ? " " + currency : explicitCurrency || prices.size > 1 ? " (moneda sin confirmar)" : ""}`;
  });
  const review = rows.some(row => row.review_required);
  const missing = rows.some(row => !row.review_required && row.market_price_minor == null);
  return {values, review, missing};
}

function groupPrice(group) {
  const {values, review, missing} = priceSummary(group.members);
  return [...values.map(esc), ...(review ? ['<span class="badge warning">Revisar precio</span>'] : []),
    ...(missing ? ['<span class="muted">Sin precio</span>'] : [])].join("<br>");
}

function referencePrice(rows) {
  const {values, review, missing} = priceSummary(rows, true);
  return [...values, ...(review ? ["Revisar precio"] : []), ...(missing ? ["Sin precio"] : [])].join(" · ");
}
const priceSourceName = source => ({sorted:"Sorted", manabox:"ManaBox", dragon_shield:"Dragon Shield", manual:"Manual", scryfall:"Scryfall", tcgcsv:"TCGplayer / TCGCSV"}[source] || "Importación");
const commerceButton = row => row.status === "deck" ? "" : `<button class="move-button commerce-button" data-commerce="${state.rows.indexOf(row)}">Comerciar</button>`;

function table(groups) {
  if (!groups.length) return '<div class="empty">No se encontraron cartas con esos filtros.</div>';
  return `<div class="table-scroll"><table><thead><tr><th>Carta</th><th>Código / edición</th><th>Acabado / idioma</th><th>Ubicación</th><th>Copias</th><th>Precio unit.</th><th>Acción</th></tr></thead>
  <tbody>${groups.map(group => { const {row,members} = group; return `<tr ${groupAttr(group)} tabindex="0" aria-label="Abrir ${esc(row.card_name)} · ${esc(row.set_code)} ${esc(row.collector_number)} · ${esc(row.finish)} · ${esc(row.language)}">
    <td><div class="card-cell">${image(row,"thumb")}<div><div class="card-name">${esc(row.card_name)}</div><div class="card-subtitle">${dot(row.game)} ${gameName(row.game)} · ${esc(row.rarity || "—")}</div></div></div></td>
    <td><span class="number">${esc(row.collector_number)}</span><br><span class="muted">${esc(row.set_code)}</span></td>
    <td>${esc(row.finish)} · ${esc(row.language)}<br><span class="muted">${new Set(members.map(r=>r.condition)).size > 1 ? "Varias condiciones" : esc(row.condition)}</span></td>
    <td>${group.locations > 1 ? `<strong>${group.locations} ubicaciones</strong>` : `<span class="badge ${esc(row.status)}">${esc(statusName(row.status))}</span><br><span class="muted">${esc(row.location)}</span>`}</td>
    <td class="number">${fmt.format(group.quantity)}</td><td class="price"><button class="price-reference-button" type="button" data-price="${row.printing_id}" aria-label="Actualizar precio de ${esc(row.card_name)} · ${esc(row.collector_number)}">${groupPrice(group)}</button><small class="price-source-label">${esc(priceSourceName(row.price_source))}</small></td>
    <td><div class="group-actions">${members.length > 1 ? `<button class="move-button" ${groupAttr(group)}>Ver copias</button>` : `<button class="move-button" data-move="${state.rows.indexOf(row)}" title="Mover copias de ${esc(row.card_name)}">↔ Mover</button>${commerceButton(row)}`}</div></td>
    </tr>`; }).join("")}</tbody></table></div>`;
}

function gallery(groups) {
  if (!groups.length) return '<div class="empty">No se encontraron cartas con esos filtros.</div>';
  return `<div class="card-gallery">${groups.map(group => {const row=group.row; return `<button class="gallery-card" ${groupAttr(group)}>
  ${image(row,"gallery-image")}<div class="gallery-card-name">${esc(row.card_name)}</div>
  <div class="gallery-card-meta"><strong class="number">${esc(row.collector_number)}</strong><strong>×${group.quantity}</strong></div>
  <div class="gallery-card-meta"><span>${esc(row.set_code)} · ${esc(row.finish)} · ${esc(row.language)}</span></div>
  <div class="gallery-card-meta"><span class="gallery-price">${groupPrice(group)}</span><span>${esc(priceSourceName(row.price_source))}</span></div>
  <div class="gallery-card-meta"><span>${gameName(row.game)}</span><span>${group.locations > 1 ? `${group.locations} ubicaciones` : esc(statusName(row.status))}</span></div></button>`;}).join("")}</div>`;
}

function renderCollection() {
  let rows = [...state.rows];
  const search = $("search").value.trim().toLocaleLowerCase();
  const status = $("status-filter").value, set = $("set-filter").value, sort = $("sort-filter").value;
  const location = $("location-filter").value;
  rows = rows.filter(row => (activeGame === "all" || row.game === activeGame)
    && (status === "all" || row.status === status || (status === "available" && row.status === "collection"))
    && (location === "all" || row.location_key === location)
    && (set === "all" || row.set_code === set)
    && (!search || [row.card_name,row.set_name,row.set_code,row.collector_number,row.location,row.card_type]
      .some(value => String(value ?? "").toLocaleLowerCase().includes(search))));
  const groups = groupRows(rows);
  const compareName = (a,b) => a.row.card_name.localeCompare(b.row.card_name) || a.row.set_code.localeCompare(b.row.set_code) ||
    a.row.collector_number.localeCompare(b.row.collector_number,undefined,{numeric:true}) || a.row.finish.localeCompare(b.row.finish) || a.row.language.localeCompare(b.row.language);
  groups.sort(sort === "quantity" ? (a,b) => b.quantity - a.quantity || compareName(a,b)
    : sort === "value" ? (a,b) => (a.price < 0) - (b.price < 0) || (a.priceCurrency || "ZZZ").localeCompare(b.priceCurrency || "ZZZ") || b.price - a.price || compareName(a,b)
    : sort === "set" ? (a,b) => a.row.set_code.localeCompare(b.row.set_code) || compareName(a,b) : compareName);
  $("result-count").textContent = counted(groups.length,"impresión distinta","impresiones distintas");
  $("result-quantity").textContent = counted(sum(rows),"carta física","cartas físicas");
  $("inventory-description").textContent = state.imports[0] && !state.imports[0].currency ?
    "Precios por impresión y fuente · moneda de importación sin confirmar" : "Cartas, impresiones y precios por fuente y moneda.";
  const totalPages = Math.max(1,Math.ceil(groups.length/PAGE_SIZE));
  collectionPage = Math.min(collectionPage,totalPages-1);
  const visible = groups.slice(collectionPage*PAGE_SIZE,(collectionPage+1)*PAGE_SIZE);
  $("inventory-results").innerHTML = view === "grid" ? gallery(visible) : table(visible);
  $("pagination").hidden = totalPages===1;
  $("page-number").textContent = `Página ${collectionPage+1} de ${totalPages}`;
  $("previous-page").disabled=collectionPage===0;
  $("next-page").disabled=collectionPage===totalPages-1;
}

function renderDecks() {
  const all = decks();
  if (!all.some(deck => deck.key === selectedDeck)) selectedDeck = all[0]?.key ?? null;
  $("deck-grid").innerHTML = all.length ? all.map((deck,index) =>
    `<button class="deck-card ${deck.key === selectedDeck ? "active" : ""}" data-deck="${index}">${image(deck.cover || {card_name:deck.name},"deck-cover")}
       <div><span class="card-subtitle">${dot(deck.game)} ${gameName(deck.game)}</span><h3>${esc(deck.name)}</h3>
       <p>${esc(formatName(deck.format))} · ${deck.local ? "Local" : esc(priceSourceName(deck.import_source))}</p><span class="deck-quantity">${sum(deck.rows)}</span> <span class="muted">cartas</span><p>${validationBadge(state.validations?.[deck.key])}</p></div></button>`).join("")
    : '<div class="empty">Todavía no hay decks. Crea uno o importa tu colección.</div>';
  const deck = all.find(d => d.key === selectedDeck);
  $("deck-detail").hidden = !deck;
  if (!deck) return;
  $("deck-title").textContent = deck.name;
  $("deck-description").textContent = `${gameName(deck.game)} · ${formatName(deck.format)} · ${deck.local ? "Creado en TCG Manager" : "Importado desde " + priceSourceName(deck.import_source)}`;
  $("deck-tag").textContent = formatName(deck.format);
  $("edit-deck").hidden = !deck.local;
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
  renderValidation(state.validations?.[deck.key]);
  $("deck-rows").innerHTML = table(groupRows(deck.rows));
}

function validationBadge(report) {
  const label = {valid:"Cumple comprobaciones",invalid:"Infracciones",review:"Revisión necesaria"}[report?.status] || "Sin validar";
  return `<span class="badge validation-${esc(report?.status || "review")}">${label}</span>`;
}

function renderValidation(report) {
  if(!report) { $("deck-validation").innerHTML=""; return; }
  const messages = (items, css) => items.length ? `<ul class="${css}">${items.map(item=>`<li>${esc(item)}</li>`).join("")}</ul>` : "";
  $("deck-validation").innerHTML = `<section class="validation-panel"><div class="validation-heading"><h3>Validación del deck</h3>${validationBadge(report)}</div>
    ${report.colors.length ? `<p>Colores: ${esc(report.colors.join(" · "))}</p>` : ""}
    ${messages(report.errors,"validation-errors")}${messages(report.warnings,"validation-warnings")}
    ${report.status === "valid" ? '<p>Las comprobaciones de construcción y catálogo registradas se cumplen.</p>' : ""}
    <small class="muted">Catálogo: ${esc(dateLabel(report.catalog_as_of))} · ${report.sources.map((url,index)=>`<a href="${esc(safeUrl(url))}" target="_blank" rel="noreferrer">${index===0 ? "Reglas oficiales" : "Restricciones"} ↗</a>`).join(" · ")}</small></section>`;
}

function renderFolders() {
  const all = folders();
  if (!all.some(folder => folder.key === selectedFolder)) selectedFolder = all[0]?.key ?? null;
  $("folder-grid").innerHTML = all.length ? all.map((folder,index) =>
    `<button class="deck-card folder-card ${folder.key === selectedFolder ? "active" : ""}" data-folder="${index}">
    <span class="folder-symbol ${gameClass(folder.game)}">▣</span><div><span class="card-subtitle">${dot(folder.game)} ${gameName(folder.game)}</span>
    <h3>${esc(folder.name)}</h3><p>${folder.local || folder.commerce ? "Carpeta local" : "Importada desde " + esc(priceSourceName(folder.import_source))}</p><span class="deck-quantity">${sum(folder.rows)}</span> <span class="muted">cartas</span></div></button>`).join("")
    : '<div class="empty">Crea una carpeta para organizar tus cartas.</div>';
  const folder = all.find(item => item.key === selectedFolder);
  $("folder-detail").hidden = !folder;
  if (!folder) return;
  $("folder-title").textContent = folder.name;
  $("folder-description").textContent = `${gameName(folder.game)} · ${sum(folder.rows)} cartas · ${folder.local || folder.commerce ? "Carpeta local" : priceSourceName(folder.import_source)}`;
  $("edit-folder").hidden = !folder.local;
  $("folder-rows").innerHTML = table(groupRows(folder.rows));
}

function event(title, content) {
  return `<div class="event"><strong>${esc(title)}</strong><p>${esc(content)}</p></div>`;
}
function activityBox(title, contents) {
  return `<article class="activity-box"><h2>${esc(title)}</h2>${contents || '<p class="muted">Sin registros.</p>'}</article>`;
}
function renderActivity() {
  const catalogRows = [...new Map(state.rows.map(row => [row.printing_id,row])).values()];
  const coverage = ["mtg","gun"].map(game => {
    const rows=catalogRows.filter(row=>row.game===game);
    return event(gameName(game),`${rows.filter(row=>row.catalog_status==="matched").length}/${rows.length} impresiones verificadas`);
  }).join("");
  const pending = catalogRows.filter(row=>row.catalog_status!=="matched");
  const priceJob = state.job.kind === "prices" && state.job.status === "complete" ? state.job.result : null;
  const priceIssues = catalogRows.filter(row=>row.price_issue);
  $("activity-results").innerHTML = [
    ...(priceJob ? [activityBox("Última actualización de precios",event(dateLabel(priceJob.completed_at),
      `${priceJob.updated} valoraciones registradas · ${priceJob.unchanged} sin cambios · ${priceJob.manual} manuales conservadas · ${priceJob.unavailable} sin coincidencia/precio · ${priceJob.errors} errores`))] : []),
    activityBox(`Precios pendientes de mercado (${priceIssues.length})`,priceIssues.map(row=>event(`${row.card_name} · ${row.set_code} ${row.collector_number}`,`${row.price_issue} · ${dateLabel(row.price_issue_at)}`)).join("")),
    activityBox("Importaciones de colección", state.imports.map(row => event(row.filename,
      `${priceSourceName(row.source)} · ${row.folder_scope ? `Carpeta: ${row.folder_scope}` : row.game_scope ? gameName(row.game_scope) : "Colección completa"} · ${dateLabel(row.imported_at)} · ${row.merge_mode ? `${row.added_quantity} añadidas, ${row.skipped_quantity} ya existentes · ` : ""}${row.total_quantity} cartas en total`)).join("")),
    activityBox("Catálogos externos", state.runs.map(row => event(dateLabel(row.completed_at || row.started_at),
      `${row.matched} coincidencias · ${row.unmatched} pendientes · ${row.errors} errores`)).join("")),
    activityBox("Cobertura del catálogo", coverage),
    activityBox("Impresiones pendientes", pending.map(row => event(
      `${gameName(row.game)} · ${row.card_name} · ${row.set_code} ${row.collector_number}`,
      row.catalog_issue || "Sin sincronizar")).join("")),
    activityBox("Revisiones abiertas", state.reviews.map(row => event(row.card_name,row.note)).join("")),
    activityBox("Advertencias de la importación", state.warnings.map(row => event(row.code,row.detail)).join("")),
    activityBox("Asignaciones pendientes", state.conflicts.map(item => `<div class="event"><strong>${esc(item.card_name)}</strong>
      <p>${esc(item.destination)} · ${item.applied}/${item.requested} copias disponibles</p>
      <button class="button secondary" data-resolve="${item.id}">Liberar ${item.missing} copias faltantes</button></div>`).join(""))
  ].join("");
}

function render() {
  $("app-version").textContent = `v${state.version} · SQLite`;
  updateMetrics();
  updateSetFilter();
  renderCollection();
  renderDecks();
  renderFolders();
  renderActivity();
  renderCommerce();
  renderBuilderSaved();
  renderSimulationChoices();
  $("sync-button").disabled = state.job.status === "running";
  $("sync-button").textContent = state.job.status === "running" ? "↻ Sincronizando…" : "↻ Sincronizar";
  $("price-sync-button").disabled = state.job.status === "running";
  $("price-sync-button").textContent = state.job.status === "running" && state.job.kind === "prices" ? "↻ Actualizando precios…" : "↻ Actualizar precios";
  if ($("price-dialog").open) updatePriceControls();
}

function setPage(next) {
  page = next;
  ["collection","folders","decks","activity","commerce","builder","simulator"].forEach(name => $(name + "-page").hidden = name !== page);
  document.querySelectorAll("[data-page]").forEach(button => button.classList.toggle("active",button.dataset.page === page));
  $("breadcrumb").textContent = {collection:"Colección",folders:"Carpetas",decks:"Mis decks",activity:"Actividad",commerce:"Ventas e intercambios",builder:"Deck Builder",simulator:"Simulador"}[page];
}

function setGame(game) {
  activeGame = game;
  collectionPage = 0;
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
  state.operations ??= [];
  state.deck_plans ??= [];
  render();
  if (state.conflicts.length) notice(`${state.conflicts.length} asignaciones requieren revisión. Consulta Actividad.`,true);
}

let builderMode = "local", builderReport = null, builderBusy = false, optimizerReport = null, optimizerRenderedReport = null;

const builderFormats = {mtg:[["mtg_commander","Commander"],["mtg_standard","Standard"],["mtg_modern","Modern"],["mtg_pioneer","Pioneer"],["mtg_pauper","Pauper"]],
  gun:[["gun_standard","Standard"],["gun_bo3","Best of Three"]]};
const builderColorNames = {W:"Blanco",U:"Azul",B:"Negro",R:"Rojo",G:"Verde",Blue:"Azul",Green:"Verde",Red:"Rojo",White:"Blanco",Purple:"Morado",Black:"Negro"};
const builderGame = () => $("builder-game").value;
const builderFormat = () => $("builder-format").value;

function updateBuilderCommander() {
  const commander=builderGame()==="mtg" && builderFormat()==="mtg_commander";
  $("builder-commander-field").hidden=!commander||builderMode==="improve";
  $("builder-commander").placeholder=builderMode==="local"?"Automático o nombre exacto":"Nombre si la lista no trae Commander";
  $("builder-commander-help").textContent=builderMode==="local"?"Deja vacío para una recomendación automática.":"Si la lista no tiene sección Commander, escribe el nombre exacto del comandante. Separa dos nombres con |.";
  const eligible=state.rows.filter(row=>row.game==="mtg" && row.status!=="deck" && row.catalog_status==="matched" && (/Legendary.*Creature|Legendary.*Vehicle|Legendary.*Spacecraft/.test(row.card_type||"") || (row.rules_text||"").toLowerCase().includes("can be your commander")));
  $("builder-commander-options").innerHTML=[...new Set(eligible.map(row=>row.card_name))].sort().map(name=>`<option value="${esc(name)}"></option>`).join("");
}

function updateBuilderGame() {
  const game=builderGame(), old=builderFormat();
  $("builder-format").innerHTML=builderFormats[game].map(([value,label])=>`<option value="${value}">${label}</option>`).join("");
  if(builderFormats[game].some(([key])=>key===old)) $("builder-format").value=old;
  const colors=game==="mtg"?["W","U","B","R","G"]:["Blue","Green","Red","White","Purple","Black"];
  $("builder-colors").innerHTML=colors.map(color=>`<label class="builder-color"><input type="checkbox" value="${color}"> <span>${builderColorNames[color]}</span></label>`).join("");
  $("builder-commander").value="";
  updateBuilderCommander();
}

function setBuilderMode(mode) {
  builderMode=mode;
  const local=mode==="local", improve=mode==="improve";
  document.querySelectorAll("[data-builder-mode]").forEach(button=>button.classList.toggle("active",button.dataset.builderMode===mode));
  ["builder-strategy-field","builder-theme-field","builder-color-field"].forEach(id=>$(id).hidden=!local);
  $("builder-create-fields").hidden=improve;
  $("optimizer-fields").hidden=!improve;
  $("builder-published-field").hidden=mode!=="published";
  document.querySelector(".builder-saved").hidden=improve;
  $("builder-run").textContent=improve?"Diagnosticar y recomendar mejoras":local?"Generar recomendación":"Analizar deck publicado";
  updateBuilderCommander();
  renderBuilderReport(); renderOptimizer();
}

function renderBuilderSaved() {
  const previous=$("builder-saved").value;
  const plans=state.deck_plans||[];
  $("builder-saved").innerHTML=plans.length?plans.map(plan=>`<option value="${plan.id}">${esc(plan.name)} · ${gameName(plan.game)} · ${esc(formatName(plan.format))}${plan.target_list_id?" · Construido":""}</option>`).join(""):'<option value="">Todavía no hay planes</option>';
  if(plans.some(plan=>String(plan.id)===previous)) $("builder-saved").value=previous;
  $("builder-load").disabled=!plans.length||builderBusy;
  updateBuilderCommander();
  const optimizerPrevious=$("optimizer-deck").value;
  const supported=state.lists.filter(list=>list.kind==="Deck"&&builderFormats[list.game]?.some(([fmt])=>fmt===list.format));
  $("optimizer-deck").innerHTML=supported.length?supported.map(deck=>`<option value="${esc(deck.key)}">${esc(deck.name)} · ${gameName(deck.game)} · ${esc(formatName(deck.format))}</option>`).join(""):'<option value="">No hay decks de formatos reglamentados</option>';
  if(supported.some(deck=>deck.key===optimizerPrevious)) $("optimizer-deck").value=optimizerPrevious;
}

function renderBuilderReport() {
  if(!builderReport||builderMode==="improve") { $("builder-result").hidden=true; return; }
  const report=builderReport, totals=report.totals, validation=report.validation;
  $("builder-result").hidden=false;
  $("builder-result-title").textContent=report.name|| (report.source==="local"?"Recomendación local":"Deck publicado");
  $("builder-result-summary").textContent=`${gameName(report.game)} · ${formatName(report.format)} · ${report.plan_id?`Plan #${report.plan_id}`:"Sin guardar"}${report.target_list_id?" · Vinculado a un deck físico":""}`;
  $("builder-name").value=report.name||$("builder-name").value;
  $("builder-name").disabled=Boolean(report.plan_id);
  $("builder-result-tag").innerHTML=validationBadge(validation);
  $("builder-metrics").innerHTML=[
    metric("Objetivo", "▤",totals.quantity,"Cartas de la lista"),
    metric("Pueden asignarse", "✓",totals.free,`${totals.assigned} ya en el deck físico`),
    metric("Ocupadas o bloqueadas", "↔",totals.reserved,"En decks o asignaciones pendientes"),
    metric("Faltan en colección", "＋",totals.missing,totals.unresolved?`${totals.unresolved} sin identificar`:"Copias para completar")
  ].join("");
  const issues=(items,css)=>items.length?`<ul class="${css}">${items.map(item=>`<li>${esc(item)}</li>`).join("")}</ul>`:"";
  $("builder-validation").innerHTML=`<div class="validation-panel builder-validation"><div class="validation-heading"><h3>Reglas del plan completo</h3>${validationBadge(validation)}</div>
    ${validation.colors.length?`<p>Colores: ${esc(validation.colors.map(color=>builderColorNames[color]||color).join(" · "))}</p>`:""}
    ${issues(validation.errors,"validation-errors")}${issues(validation.warnings,"validation-warnings")}
    ${validation.status==="valid"?'<p>El objetivo cumple las comprobaciones de construcción. Revisa la disponibilidad de copias antes de asignarlas.</p>':""}
    <small class="muted">${Object.entries(report.counts).map(([kind,count])=>`${esc(kind)} ${count}`).join(" · ")}</small>
    <p class="muted">Catálogo: ${esc(dateLabel(validation.catalog_as_of))} · ${validation.sources.map((url,index)=>`<a href="${esc(safeUrl(url))}" target="_blank" rel="noreferrer">${index===0?"Reglas oficiales":"Restricciones"} ↗</a>`).join(" · ")}</p></div>`;
  $("builder-notes").innerHTML=report.notes.length?`<ul class="builder-notes">${report.notes.map(note=>`<li>${esc(note)}</li>`).join("")}</ul>`:"";
  $("builder-save").disabled=Boolean(report.plan_id)||builderBusy;
  $("builder-save").textContent=report.plan_id?"Plan guardado":"Guardar plan";
  $("builder-build").disabled=!totals.free||builderBusy;
  $("builder-build").textContent=report.target_list_id?`Asignar ${totals.free} copias adicionales`:`Construir con ${totals.free} copias libres`;
  renderBuilderRows();
}

function renderBuilderRows() {
  if(!builderReport) return;
  const results=builderReport.results.filter(item=>!$("builder-only-missing").checked||item.reserved||item.missing||item.unresolved);
  $("builder-rows").innerHTML=results.length?`<div class="table-scroll"><table><thead><tr><th>Carta</th><th>Sección</th><th>Objetivo</th><th>Ya en deck</th><th>Libres</th><th>Ocupadas</th><th>Faltan</th><th>Catálogo</th></tr></thead><tbody>${results.map(item=>`<tr><td><strong class="card-name">${esc(item.display_name)}</strong><div class="card-subtitle">${esc([item.display_number,item.type].filter(Boolean).join(" · "))}</div></td><td>${esc(item.board)}</td><td>${item.quantity}</td><td>${item.assigned}</td><td class="number">${item.free}</td><td>${item.reserved?`<span class="badge warning">${item.reserved}</span>`:"0"}</td><td>${item.unresolved?`<span class="badge warning">Identificar ${item.unresolved}</span>`:item.missing?`<span class="badge validation-invalid">${item.missing}</span>`:"0"}</td><td><a href="${esc(safeUrl(item.link))}" target="_blank" rel="noreferrer">Ver ↗</a></td></tr>`).join("")}</tbody></table></div>`:'<div class="empty">Sin cartas pendientes en esta selección.</div>';
}

async function runBuilder(callback) {
  if(builderBusy) return;
  builderBusy=true;
  $("builder-run").disabled=$("builder-load").disabled=$("builder-save").disabled=$("builder-build").disabled=$("optimizer-apply").disabled=true;
  $("builder-progress").textContent="Analizando inventario y reglas…";
  $("builder-error").textContent=$("builder-action-error").textContent=$("optimizer-action-error").textContent="";
  try { await callback(); }
  catch(error) { $("builder-error").textContent=error.message; $("builder-action-error").textContent=error.message; $("optimizer-action-error").textContent=error.message; }
  finally { builderBusy=false; $("builder-run").disabled=false; $("builder-progress").textContent=""; renderBuilderSaved(); renderBuilderReport(); renderOptimizer(); }
}

const optimizerInputs=()=>({deck_key:$("optimizer-deck").value,mode:$("optimizer-mode").value,strategy:$("optimizer-strategy").value,theme:$("optimizer-theme").value,limit:Number($("optimizer-limit").value)});
const strategyLabel=strategy=>({balanced:"Equilibrado",aggressive:"Agresivo",control:"Control"}[strategy]||strategy);
function renderOptimizer() {
  if(!optimizerReport||builderMode!=="improve") { $("optimizer-result").hidden=true; return; }
  const report=optimizerReport, before=report.before, after=report.after;
  const selected=optimizerRenderedReport===report ? new Set([...$("optimizer-changes").querySelectorAll("[data-optimizer-change]:checked")].map(input=>Number(input.dataset.optimizerChange))) : null;
  $("optimizer-result").hidden=false;
  $("optimizer-title").textContent=report.name;
  $("optimizer-summary").textContent=`${gameName(report.game)} · ${formatName(report.format)} · Estrategia ${strategyLabel(report.strategy)} · ${report.colors.map(color=>builderColorNames[color]||color).join(" / ")||"Colores por revisar"}`;
  $("optimizer-tag").innerHTML=validationBadge(report.validation_before);
  const applicable=report.changes.filter(change=>change.applicable).length;
  $("optimizer-metrics").innerHTML=[metric("Propuestas", "✦",report.changes.length,"Reglas, estructura y estrategia"),metric("Aplicables", "✓",applicable,"Con las cartas libres"),metric("Copias por liberar", "↔",report.external_copies-report.missing_physical,"En otros decks o sin copias libres"),metric("Cartas por conseguir", "＋",report.missing_physical,"Para las mejoras proyectadas")].join("");
  const validationBox=(heading,validation)=>`<div class="validation-panel builder-validation"><div class="validation-heading"><h3>${heading}</h3>${validationBadge(validation)}</div>${validation.errors.length?`<ul class="validation-errors">${validation.errors.map(item=>`<li>${esc(item)}</li>`).join("")}</ul>`:""}${validation.warnings.length?`<ul class="validation-warnings">${validation.warnings.map(item=>`<li>${esc(item)}</li>`).join("")}</ul>`:""}${validation.status==="valid"?'<p>Comprobaciones de construcción superadas.</p>':""}</div>`;
  $("optimizer-diagnosis").innerHTML=validationBox("Deck actual",report.validation_before)+validationBox("Proyección con todas las mejoras",report.validation_after);
  const values=[["Deck principal",before.main,after.main,report.goal.main], [report.game==="mtg"?"Comandantes":"Recursos",report.game==="mtg"?before.commander:before.resource,report.game==="mtg"?after.commander:after.resource,report.game==="mtg"?"1–2":10], ["Sideboard",before.side,after.side,report.goal.side]];
  Object.entries(report.goal.roles).forEach(([role,target])=>values.push([role,before.roles[role]||0,after.roles[role]||0,target]));
  values.push([report.game==="mtg"?"Valor de maná medio":"Nivel medio",before.average??"—",after.average??"—","—"]);
  if(report.game==="gun") values.push(["Unidades con piloto compatible",before.linked_units,after.linked_units,"—"]);
  const curve=Array.from({length:8},(_,index)=>({label:index===7?"7+":String(index),before:before.curve[index]||0,after:after.curve[index]||0}));
  $("optimizer-profile").innerHTML=`<div class="optimizer-profile-grid"><div class="table-scroll"><table><thead><tr><th>Composición</th><th>Actual</th><th>Proyectada</th><th>Objetivo orientativo</th></tr></thead><tbody>${values.map(([name,a,b,goal])=>`<tr><td>${esc(name)}</td><td>${esc(a)}</td><td>${esc(b)}</td><td>${esc(goal)}</td></tr>`).join("")}</tbody></table></div><div class="optimizer-curve"><h3>${report.game==="mtg"?"Curva de maná":"Curva de niveles"}</h3><small class="muted">Actual / proyectada</small>${curve.map(item=>`<div class="curve-row"><span>${item.label}</span><strong>${item.before}</strong><span class="curve-bar"><progress max="${Math.max(1,...curve.flatMap(row=>[row.before,row.after]))}" value="${item.before}"></progress><progress max="${Math.max(1,...curve.flatMap(row=>[row.before,row.after]))}" value="${item.after}"></progress></span><strong>${item.after}</strong></div>`).join("")}</div></div>`;
  const source={local:"Colección local",catalog:"Catálogo en línea o caché vigente",cached:"Catálogo guardado",unavailable:"Búsqueda externa no disponible"}[report.source_status]||report.source_status;
  $("optimizer-notes").innerHTML=`<p class="muted">Fuente de candidatos: ${esc(source)}${report.source_date?` · ${esc(dateLabel(report.source_date))}`:""}. Los objetivos estratégicos son orientativos.</p>${report.related.length?`<p class="muted">Sinergias evaluadas: ${esc(report.related.join(" · "))}</p>`:""}${report.notes.length?`<ul class="builder-notes">${report.notes.map(note=>`<li>${esc(note)}</li>`).join("")}</ul>`:""}`;
  const folders=state.lists.filter(list=>list.kind==="Folder"&&list.game===report.game);
  const previous=$("optimizer-return").value;
  $("optimizer-return").innerHTML='<option value="">Seleccionar carpeta…</option>'+folders.map(folder=>`<option value="${esc(folder.key)}">${esc(folder.name)}</option>`).join("");
  if(folders.some(folder=>folder.key===previous)) $("optimizer-return").value=previous;
  $("optimizer-copy-missing").disabled=!report.missing_physical;
  $("optimizer-changes").innerHTML=report.changes.length?`<div class="table-scroll"><table><thead><tr><th>Aplicar</th><th>Retirar</th><th>Incorporar</th><th>Motivo</th><th>Disponibilidad</th></tr></thead><tbody>${report.changes.map(change=>{
    const out=change.remove,add=change.add;
    const checkbox=change.applicable?(selected?selected.has(change.id):change.category!=="Estrategia")?"checked":"":"disabled";
    return `<tr><td><input type="checkbox" class="optimizer-check" data-optimizer-change="${change.id}" ${checkbox} aria-label="Seleccionar propuesta ${change.id}"></td><td>${out?`<strong class="card-name">−${out.quantity} ${esc(out.name)}</strong><small class="card-subtitle">${esc(out.set_code)} ${esc(out.collector_number)} · ${esc(out.board)}</small>`:"—"}</td><td>${add?`<strong class="card-name">＋${add.quantity} ${esc(add.name)}</strong><small class="card-subtitle">${esc([add.number,add.type,add.board].filter(Boolean).join(" · "))}</small><a href="${esc(safeUrl(add.link))}" target="_blank" rel="noreferrer">Consultar carta ↗</a>`:"—"}</td><td><span class="badge ${change.category==="Reglas"?"warning":""}">${esc(change.category)}</span><p>${esc(change.reason)}</p></td><td>${change.applicable?'<span class="badge available">Disponible</span>':`<span class="badge warning">${add.missing} por liberar/conseguir</span>${add.occupied?`<small>${add.occupied} en otros decks</small>`:""}${add.missing_physical?`<small>${add.missing_physical} faltan físicamente</small>`:""}`}</td></tr>`;
  }).join("")}</tbody></table></div>`:'<div class="empty">No se encontraron cambios con los criterios seleccionados.</div>';
  optimizerRenderedReport=report;
  updateOptimizerApply();
}

function updateOptimizerApply() {
  const count=$("optimizer-changes").querySelectorAll("[data-optimizer-change]:checked").length;
  $("optimizer-apply").disabled=!count||builderBusy;
  $("optimizer-apply").textContent=`Aplicar ${count} seleccionadas`;
}

$("optimizer-changes").addEventListener("change",updateOptimizerApply);
["optimizer-deck","optimizer-mode","optimizer-strategy","optimizer-theme","optimizer-limit"].forEach(id=>$(id).addEventListener("change",()=>{optimizerReport=null;renderOptimizer();}));
$("optimizer-apply").addEventListener("click",()=>runBuilder(async()=>{
  const ids=new Set([...$("optimizer-changes").querySelectorAll("[data-optimizer-change]:checked")].map(input=>Number(input.dataset.optimizerChange)));
  const changes=optimizerReport.changes.filter(change=>ids.has(change.id));
  if(changes.some(change=>change.remove)&&!$("optimizer-return").value) throw new Error("Selecciona una carpeta de destino para las cartas retiradas.");
  const response=await postJson("/api/builder/apply-improvements",{deck_key:optimizerReport.deck_key,fingerprint:optimizerReport.fingerprint,changes,return_to:$("optimizer-return").value});
  selectedDeck=response.deck_key;
  optimizerReport=null;
  await reload();
  notice(`${response.removed} cartas retiradas y ${response.added} incorporadas. El deck se ha actualizado; vuelve a diagnosticarlo para revisar el resultado.`);
}));

function optimizerText(missing) {
  const grouped=new Map();
  const lines=missing?optimizerReport.changes.filter(change=>change.add?.missing_physical).map(change=>({name:change.add.name,number:change.add.number,board:change.add.board,quantity:change.add.missing_physical})):optimizerReport.lines;
  for(const line of lines) {
    const name=`${optimizerReport.game==="gun"&&line.number?line.number+" ":""}${line.name}`;
    if(!grouped.has(line.board)) grouped.set(line.board,new Map());
    const group=grouped.get(line.board); group.set(name,(group.get(name)||0)+line.quantity);
  }
  return [...grouped].map(([board,group])=>`${board}\n${[...group].map(([name,quantity])=>`${quantity} ${name}`).join("\n")}`).join("\n\n");
}
[["optimizer-copy-list",false],["optimizer-copy-missing",true]].forEach(([id,missing])=>$(id).addEventListener("click",async()=>{
  try { const text=optimizerText(missing); if(!text) throw new Error("No hay cartas físicas faltantes."); await navigator.clipboard.writeText(text);notice(missing?"Lista de cartas por conseguir copiada.":"Deck proyectado copiado."); }
  catch(error) { $("optimizer-action-error").textContent=error.message; }
}));

$("builder-game").addEventListener("change",updateBuilderGame);
$("builder-format").addEventListener("change",updateBuilderCommander);
document.querySelectorAll("[data-builder-mode]").forEach(button=>button.addEventListener("click",()=>setBuilderMode(button.dataset.builderMode)));
$("builder-source-url").addEventListener("input",()=>{
  const url=safeUrl($("builder-source-url").value); $("builder-open-source").hidden=!url; if(url) $("builder-open-source").href=url;
});
$("builder-run").addEventListener("click",()=>runBuilder(async()=>{
  if(builderMode==="improve") {
    optimizerReport=await postJson("/api/builder/improve",optimizerInputs());
    return;
  }
  const base={game:builderGame(),format:builderFormat(),commander:$("builder-commander-field").hidden?"":$("builder-commander").value};
  const local=builderMode==="local";
  builderReport=await postJson(local?"/api/builder/recommend":"/api/builder/analyse",local?{...base,strategy:$("builder-strategy").value,theme:$("builder-theme").value,colors:[...$("builder-colors").querySelectorAll(":checked")].map(input=>input.value)}:{...base,text:$("builder-deck-text").value,source_url:$("builder-source-url").value});
  $("builder-name").value="";
  $("builder-only-missing").checked=false;
}));
$("builder-load").addEventListener("click",()=>runBuilder(async()=>{
  builderReport=await postJson("/api/builder/load",{id:Number($("builder-saved").value)});
  $("builder-game").value=builderReport.game;updateBuilderGame();$("builder-format").value=builderReport.format;setBuilderMode(builderReport.source);
  $("builder-only-missing").checked=false;
}));
async function ensureSavedPlan() {
  if(builderReport.plan_id) return builderReport.plan_id;
  const name=$("builder-name").value.trim();
  if(!name) throw new Error("Introduce un nombre para guardar el plan.");
  const result=await postJson("/api/builder/save",{name,game:builderReport.game,format:builderReport.format,source:builderReport.source,source_url:builderReport.source_url,lines:builderReport.lines,notes:builderReport.plan_notes});
  builderReport.plan_id=result.id;builderReport.name=name;
  await reload();
  $("builder-saved").value=String(result.id);
  return result.id;
}
$("builder-save").addEventListener("click",()=>runBuilder(async()=>{await ensureSavedPlan();notice("Plan guardado. Puedes volver a analizarlo con el inventario actualizado.");}));
$("builder-build").addEventListener("click",()=>runBuilder(async()=>{
  const id=await ensureSavedPlan();
  const result=await postJson("/api/builder/build",{id});
  await reload();
  builderReport=await postJson("/api/builder/load",{id});
  selectedDeck=result.deck_key;
  renderDecks();
  notice(`${result.quantity} cartas asignadas al deck físico. El objetivo y los faltantes quedan guardados.`);
}));
$("builder-only-missing").addEventListener("change",renderBuilderRows);
function builderListText(missing) {
  const headings=new Map();
  for(const item of builderReport.results) {
    const qty=missing?item.missing:item.quantity;
    if(!qty) continue;
    const line=`${qty} ${builderReport.game==="gun"&&item.display_number?`${item.display_number} `:""}${item.display_name}`;
    if(!headings.has(item.board)) headings.set(item.board,[]);
    headings.get(item.board).push(line);
  }
  return [...headings].map(([board,lines])=>`${board}\n${lines.join("\n")}`).join("\n\n");
}
[["builder-copy-list",false],["builder-copy-missing",true]].forEach(([id,missing])=>$(id).addEventListener("click",async()=>{
  try { const text=builderListText(missing); if(!text) throw new Error("No hay cartas faltantes confirmadas."); await navigator.clipboard.writeText(text);notice(missing?"Lista de faltantes copiada.":"Decklist copiada."); }
  catch(error) { $("builder-action-error").textContent=error.message; }
}));
updateBuilderGame();

function postJson(path, data) {
  return api(path,{method:"POST",headers:{"Content-Type":"application/json","X-TCG-Token":state.token},
    body:JSON.stringify(data)});
}

let editingPrice = null, priceBusy = false;

function updatePriceControls() {
  const locked = priceBusy || state.job.status === "running";
  $("price-save").disabled = locked;
  $("price-fetch").disabled = locked;
  const row = state.rows.find(row=>row.printing_id === editingPrice);
  $("price-restore").disabled = locked || !row || row.price_source === row.import_source;
}

function priceCurrencyFields() {
  const clp = $("price-currency").value === "CLP";
  $("price-amount").step = clp ? "1" : "0.01";
  $("price-amount").min = clp ? "1" : "0.01";
}

async function openPriceEditor(identifier) {
  const rows = state.rows.filter(row=>row.printing_id === identifier);
  if (!rows.length) return;
  editingPrice = identifier;
  const row = rows[0];
  $("price-card-name").textContent = row.card_name;
  $("price-card-code").textContent = `${row.collector_number} · ${row.set_code} · ${row.finish} · ${row.language} · ${sum(rows)} copias`;
  $("price-current-value").textContent = referencePrice(rows);
  $("price-current-source").textContent = `${priceSourceName(row.price_source)} · ${dateLabel(row.price_updated_at)}`;
  const original = rows.map(item=>({...item,market_price_minor:item.imported_market_price_minor,currency:item.imported_currency}));
  $("price-imported").textContent = `Precio importado de ${priceSourceName(row.import_source)} · ${referencePrice(original)}`;
  $("price-issue").hidden = !row.price_issue;
  $("price-issue").textContent = row.price_issue ? `Última consulta de mercado · ${row.price_issue}` : "";
  const known = new Set(rows.map(item=>item.market_price_minor));
  $("price-currency").value = row.currency || "";
  $("price-amount").value = row.currency && known.size === 1 && row.market_price_minor != null ? row.market_price_minor / 100 : "";
  priceCurrencyFields();
  $("price-fetch").textContent = row.price_source === "manual" ? "↻ Reemplazar con precio de mercado (USD)" : "↻ Actualizar con precio de mercado (USD)";
  $("price-error").textContent = "";
  $("price-history").textContent = "Cargando historial…";
  updatePriceControls();
  if ($("card-dialog").open) $("card-dialog").close();
  if (!$("price-dialog").open) $("price-dialog").showModal();
  try {
    const report = await postJson("/api/prices/history",{printing_id:identifier});
    if (editingPrice !== identifier || !$("price-dialog").open) return;
    const historyRows = report.updates.map(item=>{
      const url = safeUrl(item.source_url);
      const source = priceSourceName(item.source);
      const amount = item.source === "sorted" ? "Restauración del precio importado" : `${money(item.amount_minor)} ${item.currency}`;
      return `<div class="event"><strong>${esc(amount)} · ${url ? `<a href="${esc(url)}" target="_blank" rel="noreferrer">${esc(source)} ↗</a>` : esc(source)}</strong><small>${esc(dateLabel(item.observed_at))}</small></div>`;
    });
    const imports = report.imports.map(item=>`<div class="event"><strong>${esc(referencePrice([{...item,review_required:false}]))} · ${esc(priceSourceName(item.import_source))}</strong><small>${esc(dateLabel(item.imported_at))} · ${esc(item.condition)} · ${esc(item.location)}</small></div>`);
    $("price-history").innerHTML = [...historyRows,...imports].join("") || '<p class="muted">Todavía no hay valoraciones registradas.</p>';
  } catch(error) { if (editingPrice === identifier) $("price-history").textContent = error.message; }
}

$("price-currency").addEventListener("change",priceCurrencyFields);
$("close-price").addEventListener("click",()=>{ $("price-dialog").close(); editingPrice=null; });
$("price-form").addEventListener("submit",async event=>{
  event.preventDefault();
  if (priceBusy || editingPrice == null) return;
  const identifier=editingPrice;
  priceBusy=true; updatePriceControls(); $("price-error").textContent="";
  try {
    await postJson("/api/prices/set",{printing_id:identifier,price:$("price-amount").value,currency:$("price-currency").value});
    await reload();
    if (editingPrice === identifier && $("price-dialog").open) await openPriceEditor(identifier);
    notice("Precio manual guardado para esta impresión.");
  } catch(error) { $("price-error").textContent=error.message; }
  finally { priceBusy=false; updatePriceControls(); }
});
$("price-restore").addEventListener("click",async()=>{
  if (priceBusy || editingPrice == null) return;
  const identifier=editingPrice;
  priceBusy=true; updatePriceControls(); $("price-error").textContent="";
  try {
    await postJson("/api/prices/restore",{printing_id:identifier}); await reload();
    if (editingPrice === identifier && $("price-dialog").open) await openPriceEditor(identifier);
    notice("Precio importado restaurado.");
  } catch(error) { $("price-error").textContent=error.message; }
  finally { priceBusy=false; updatePriceControls(); }
});

async function startPriceUpdate(data, dialog, errorId) {
  $(errorId).textContent="";
  try {
    await postJson("/api/prices/refresh",data);
    $(dialog).close(); editingPrice=null;
    notice("Consultando precios de mercado en USD…");
    pollSync();
  } catch(error) { $(errorId).textContent=error.message; }
}
$("price-fetch").addEventListener("click",async()=>{
  if (editingPrice == null || priceBusy) return;
  priceBusy=true; updatePriceControls();
  try { await startPriceUpdate({printing_id:editingPrice,overwrite_manual:true},"price-dialog","price-error"); }
  finally { priceBusy=false; updatePriceControls(); }
});
$("price-sync-button").addEventListener("click",()=>{
  $("price-sync-form").reset(); $("price-sync-error").textContent="";
  $("price-sync-game").value=activeGame; $("price-sync-dialog").showModal();
});
$("close-price-sync").addEventListener("click",()=>$("price-sync-dialog").close());
$("price-sync-form").addEventListener("submit",async event=>{
  event.preventDefault(); $("price-sync-submit").disabled=true;
  try { await startPriceUpdate({game:$("price-sync-game").value,overwrite_manual:$("price-sync-overwrite").checked},"price-sync-dialog","price-sync-error"); }
  finally { $("price-sync-submit").disabled=false; }
});

let simulationMode = "solo", simulationResult = null, simulationBusy = false;

function renderSimulationChoices() {
  const available = state.lists.filter(list => list.kind === "Deck" && builderFormats[list.game]?.some(([format]) => format === list.format));
  const selected = $("simulation-deck").value, previousOpponent = $("simulation-opponent").value;
  const option = list => `<option value="${esc(list.key)}">${esc(list.name)} · ${gameName(list.game)} · ${esc(formatName(list.format))}</option>`;
  $("simulation-deck").innerHTML = available.length ? available.map(option).join("") : '<option value="">Sin decks compatibles</option>';
  if (available.some(deck => deck.key === selected)) $("simulation-deck").value = selected;
  const current = available.find(deck => deck.key === $("simulation-deck").value);
  const opponents = available.filter(deck => deck.key !== current?.key && deck.game === current?.game && deck.format === current?.format);
  $("simulation-opponent").innerHTML = opponents.length ? opponents.map(option).join("") : '<option value="">Sin rival del mismo formato</option>';
  if (opponents.some(deck => deck.key === previousOpponent)) $("simulation-opponent").value = previousOpponent;
  $("simulation-opponent-field").hidden = simulationMode !== "duel";
  $("simulation-opponent").required = simulationMode === "duel";
  $("simulation-resources-field").hidden = current?.game !== "gun";
  $("simulation-run").disabled = simulationBusy || !current || simulationMode === "duel" && !opponents.length;
  const chosen = [current, ...(simulationMode === "duel" ? [opponents.find(deck => deck.key === $("simulation-opponent").value)] : [])].filter(Boolean);
  $("simulation-validation").innerHTML = chosen.map(deck => `<div>${esc(deck.name)} ${validationBadge(state.validations?.[deck.key])}</div>`).join("");
}

function resetSimulation() {
  simulationResult = null;
  $("simulation-result").hidden = true;
  $("simulation-error").textContent = "";
}

function setSimulationMode(mode) {
  simulationMode = mode;
  document.querySelectorAll("[data-simulation-mode]").forEach(button => button.classList.toggle("active", button.dataset.simulationMode === mode));
  resetSimulation();
  renderSimulationChoices();
}

const simValue = value => value == null ? "—" : fmt.format(value);

function renderSimulationResult(report) {
  const results = report.results, magic = report.game === "mtg";
  $("simulation-result").hidden = false;
  $("simulation-summary").textContent = `${fmt.format(report.games)} ${report.mode === "compare" ? "partidas por variante" : "partidas"} · Hasta ${report.turn_limit} turnos · Semilla ${report.seed} · Modelo ${report.model}`;
  const outcomes = report.outcomes;
  $("simulation-outcomes").hidden = !outcomes;
  if (outcomes) {
    const categories = [[results[0].name, outcomes.first_deck], [results[1].name, outcomes.second_deck], ["Sin vencedor al límite", outcomes.unfinished]];
    $("simulation-outcomes").innerHTML = `<h3>Desenlace en el modelo de combate</h3><div class="simulation-outcomes">${categories.map(([name, count]) => `<div><strong>${esc(name)}</strong><div><progress max="${report.games}" value="${count}" aria-label="${esc(name)}"></progress><span>${fmt.format(count)} · ${fmt.format(100 * count / report.games)} %</span></div></div>`).join("")}</div>`;
  }
  $("simulation-cards").innerHTML = results.map(result => {
    const metrics = [["Manos iniciales favorables", `${simValue(result.opening_keep_pct)} %`], ["Desarrollo hasta turno 3", `${simValue(result.play_by_turn_3_pct)} %`], ["Primer desarrollo (turno medio)", simValue(result.average_first_play)], ["Permanentes / cartas jugadas", simValue(result.average_played)], ["Ataque acumulado medio", simValue(result.average_attack)], [magic ? "Tierras perdidas (descensos)" : "Recursos virtuales", simValue(magic ? result.average_missed_lands : result.virtual_resources)]];
    if (magic && result.profile.commander) metrics.push(["Comandante lanzado", `${simValue(result.commander_pct)} %`]);
    metrics.push(["Efectos activados por partida",simValue(result.effects_per_game)],["Cartas robadas por efectos",simValue(result.effect_draws_per_game)],
      ["Partidas con efectos",`${simValue(result.effect_games_pct)} %`],[report.mode === "duel" ? "Victorias del modelo" : "Derrota del rival de práctica",`${simValue(result.finish_pct)} %`], ["Turno medio de finalización",simValue(result.average_finish_turn)]);
    if (result.combo) metrics.push(["Combo ensamblado",`${simValue(result.combo.assembled_pct)} %`],["Combo activado",`${simValue(result.combo.activated_pct)} %`]);
    return `<article class="simulation-card"><div class="validation-heading"><h3>${esc(result.name)}</h3>${validationBadge(result.validation)}</div><p class="muted">${result.profile.main} cartas principales · ${result.supported_effect_copies} copias con efectos o habilidades reconocidas · ${result.unsupported_copies} copias con cobertura incompleta · ${result.unidentified} sin ficha</p><dl>${metrics.map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join("")}</dl>${result.virtual_resources ? `<p class="validation-warnings">Se asumieron ${result.virtual_resources} recursos virtuales.</p>` : ""}${result.limited_games ? `<p class="validation-warnings">${result.limited_games} partidas alcanzaron el límite de disparos del modelo.</p>` : ""}${result.validation.errors.length ? `<details><summary>Infracciones de construcción</summary><ul class="validation-errors">${result.validation.errors.map(error => `<li>${esc(error)}</li>`).join("")}</ul></details>` : ""}</article>`;
  }).join("");
  $("simulation-effects").innerHTML = results.map(result => {
    const combo = result.combo ? `<div class="simulation-card"><h3>Combo detectado</h3><strong>${esc(result.combo.cards.join(" + "))}</strong><p>${result.combo.scenario_verified ? "Interacción confirmada en un escenario controlado con ambas cartas en mesa." : "Interacción pendiente de verificación."} El porcentaje de activación se calcula exclusivamente con las partidas barajadas.</p><details><summary>Ver secuencia de prueba</summary><ol class="builder-notes">${result.combo.scenario_events.map(event=>`<li>${esc(event)}</li>`).join("")}</ol><p>Vida final del rival de prueba: ${result.combo.scenario_final_life}</p></details></div>` : "";
    const stack = result.stack || {};
    const stackMetrics = [["Hechizos puestos en pila",stack.spells],["Habilidades disparadas",stack.triggers],["Habilidades activadas",stack.activated],
      ["Respuestas",stack.responses],["Hechizos contrarrestados",stack.countered],["Hechizos propios contrarrestados",stack.spells_countered],
      ["Habilidades contrarrestadas",stack.abilities_countered],["Habilidades propias contrarrestadas",stack.own_abilities_countered],
      ["Objetivos que dejaron de ser válidos",stack.invalid_targets],["Profundidad máxima",stack.max_depth]];
    const stackPanel = magic && result.stack ? `<div class="simulation-card"><h3>Pila de Magic</h3><dl>${stackMetrics.map(([label,count])=>`<div><dt>${esc(label)}</dt><dd>${fmt.format(count || 0)}</dd></div>`).join("")}</dl><p class="muted">Totales de las partidas simuladas. La secuencia de la partida de ejemplo muestra el orden de entrada y resolución.</p></div>` : "";
    const interactions = (result.interactions || []).map(interaction=>`<div class="simulation-card"><h3>${interaction.scenario_verified ? "Interacción verificada" : "Interacción detectada"}</h3><strong>${esc(interaction.cards.join(" + "))}</strong><dl><div><dt>Activaciones</dt><dd>${fmt.format(interaction.activations)}</dd></div><div><dt>Partidas con activación</dt><dd>${fmt.format(interaction.activated_pct)} %</dd></div></dl><details><summary>Secuencia controlada</summary><ol class="builder-notes">${interaction.scenario_events.map(event=>`<li>${esc(event)}</li>`).join("")}</ol></details></div>`).join("");
    return `<section class="simulation-effects-panel"><h3>Habilidades y efectos · ${esc(result.name)}</h3>${stackPanel}${combo}${interactions}<div class="simulation-card"><h3>Efectos más ejecutados</h3>${result.effect_counts.length ? `<dl>${result.effect_counts.slice(0,12).map(row=>`<div><dt>${esc(row.effect)}</dt><dd>${fmt.format(row.activations)}</dd></div>`).join("")}</dl>` : '<p class="muted">No se activaron efectos modelados en estas partidas.</p>'}<details><summary>Cobertura del texto de las cartas (${result.coverage.length})</summary><div class="simulation-coverage">${result.coverage.map(card=>`<article><strong>${esc(card.name)} · ×${card.copies}</strong>${card.effects.length || card.keywords.length ? `<p class="muted">${esc([...card.effects,...card.keywords].join(" · "))}</p>` : ""}${card.unmodeled.length ? `<p class="validation-warnings">Pendiente de modelar: ${esc(card.unmodeled.join(" · "))}</p>` : ""}</article>`).join("")}</div></details></div></section>`;
  }).join("");
  const maxPower = Math.max(1, ...results.flatMap(result => result.turns.map(row => row.power || 0)));
  $("simulation-curve").innerHTML = `<section class="simulation-chart"><h3>Potencia media en mesa por turno</h3><p class="muted">${magic ? "Fuerza de criaturas" : "AP de unidades y pilotos"} al terminar cada turno propio.</p><div class="simulation-legend">${results.map((r, i) => `<span class="simulation-series-${i}">${esc(r.name)}</span>`).join("")}</div>${Array.from({length: report.turn_limit}, (_, i) => `<div class="simulation-chart-row"><span>T${i + 1}</span><div>${results.map((r, series) => `<div class="simulation-series-${series}"><progress max="${maxPower}" value="${r.turns[i].power || 0}" aria-label="${esc(r.name)} turno ${i + 1}"></progress><small>${simValue(r.turns[i].power)}</small></div>`).join("")}</div></div>`).join("")}</section><div class="table-wrap"><table><thead><tr><th>Deck</th><th>Turno</th><th>Muestras</th><th>Recursos</th><th>Gastados</th><th>Jugadas</th><th>Cartas en mano</th><th>${magic ? "Criaturas" : "Unidades"}</th><th>${magic ? "Ataque" : "Vínculos"}</th><th>${magic ? "Vida" : "Escudos"}</th></tr></thead><tbody>${results.flatMap(r => r.turns.map(row => `<tr><td>${esc(r.name)}</td><td>${row.turn}</td><td>${fmt.format(row.samples)}</td><td>${simValue(row.resources)}</td><td>${simValue(row.spent)}</td><td>${simValue(row.played)}</td><td>${simValue(row.hand)}</td><td>${simValue(row.board)}</td><td>${simValue(magic ? row.attack : row.linked)}</td><td>${simValue(row.defense)}</td></tr>`)).join("")}</tbody></table></div>`;
  const comparisons = report.changes.length ? `<details><summary>${report.changes.length} propuestas locales simuladas</summary><ul class="builder-notes">${report.changes.map(c => `<li>${c.remove ? `−${c.remove.quantity} ${esc(c.remove.name)}` : "—"} → ${c.add ? `+${c.add.quantity} ${esc(c.add.name)}` : "—"}</li>`).join("")}</ul></details>` : "";
  $("simulation-details").innerHTML = `${comparisons}${results.map(r => `<details><summary>Ver partida de ejemplo · ${esc(r.name)}</summary><p>Mano inicial (${r.example.first ? "primero" : "segundo"}, ${r.example.mulligans} mulligan): ${esc(r.example.opening.join(" · "))}</p><ol class="builder-notes">${r.example.trace.map(row => `<li><strong>Turno ${row.turn}</strong> · ${row.resources} recursos · ${row.hand} cartas en mano${row.events.length ? `<ul>${row.events.map(event => `<li>${esc(event)}</li>`).join("")}</ul>` : " · Sin jugadas modeladas"}</li>`).join("")}</ol></details>`).join("")}`;
  $("simulation-notes").innerHTML = `<h3>Alcance del modelo</h3><ul class="builder-notes">${report.notes.map(note => `<li>${esc(note)}</li>`).join("")}</ul>`;
}

document.querySelectorAll("[data-simulation-mode]").forEach(button => button.addEventListener("click", () => setSimulationMode(button.dataset.simulationMode)));
$("simulation-deck").addEventListener("change", () => {resetSimulation(); renderSimulationChoices();});
$("simulation-opponent").addEventListener("change", () => {resetSimulation(); renderSimulationChoices();});
$("simulate-selected-deck").addEventListener("click", () => {
  setSimulationMode("solo"); $("simulation-deck").value = selectedDeck; renderSimulationChoices(); setPage("simulator");
});
$("simulation-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (simulationBusy) return;
  resetSimulation(); simulationBusy = true;
  const inputs = {deck_key: $("simulation-deck").value, opponent_key: $("simulation-opponent").value,
    mode: simulationMode, games: Number($("simulation-games").value), turns: Number($("simulation-turns").value),
    seed: Number($("simulation-seed").value), position: $("simulation-position").value,
    mulligan: $("simulation-mulligan").checked, virtual_resources: $("simulation-resources").checked};
  const controls = document.querySelectorAll("#simulation-form select, #simulation-form input, [data-simulation-mode]");
  controls.forEach(control => control.disabled = true); $("simulation-run").disabled = true;
  $("simulation-progress").textContent = "Barajando y simulando partidas…";
  try {
    simulationResult = await postJson("/api/simulator/run", inputs);
    renderSimulationResult(simulationResult);
  } catch (error) { $("simulation-error").textContent = error.message; }
  finally { simulationBusy = false; controls.forEach(control => control.disabled = false); $("simulation-progress").textContent = ""; renderSimulationChoices(); }
});
$("simulation-export").addEventListener("click", () => {
  if (!simulationResult) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(simulationResult, null, 2)], {type: "application/json"}));
  const a = document.createElement("a"); a.href = url; a.download = `simulacion-${simulationResult.seed}.json`; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
});

const formats = {
  mtg:[["mtg_commander","Commander"],["mtg_standard","Standard"],["mtg_modern","Modern"],
    ["mtg_pioneer","Pioneer"],["mtg_pauper","Pauper"],["mtg_casual","Casual"]],
  gun:[["gun_standard","Standard"],["gun_bo3","Best of Three"],["gun_casual","Casual"]]
};

function updateFormats(value = "") {
  const options = formats[$("list-game").value];
  $("list-format").innerHTML = options.map(([key,label])=>`<option value="${key}">${label}</option>`).join("");
  if (options.some(([key])=>key===value)) $("list-format").value=value;
}

function openList(kind, list = null) {
  listKind = kind;
  editingList = list;
  $("list-form").reset();
  $("list-error").textContent = "";
  $("list-dialog-title").textContent = list ? "Editar " + (kind==="Deck" ? "deck" : "carpeta") :
    (kind==="Deck" ? "Nuevo deck" : "Nueva carpeta");
  $("list-name").value = list?.name || "";
  $("list-game").value = list?.game || (activeGame === "gun" ? "gun" : "mtg");
  $("list-game").disabled = Boolean(list);
  $("format-field").hidden = kind !== "Deck";
  updateFormats(list?.format);
  $("list-dialog").showModal();
}

$("list-game").addEventListener("change",()=>updateFormats());
$("close-list").addEventListener("click",()=>$("list-dialog").close());
$("new-folder").addEventListener("click",()=>openList("Folder"));
$("new-deck").addEventListener("click",()=>openList("Deck"));
$("edit-folder").addEventListener("click",()=>openList("Folder",state.lists.find(item=>item.key===selectedFolder)));
$("edit-deck").addEventListener("click",()=>openList("Deck",state.lists.find(item=>item.key===selectedDeck)));
$("list-form").addEventListener("submit",async event=>{
  event.preventDefault();
  $("save-list").disabled=true; $("list-error").textContent="";
  try {
    const result=await postJson("/api/lists",{id:editingList?.id??null,kind:listKind,
      name:$("list-name").value,game:$("list-game").value,format:$("list-format").value});
    if(listKind==="Deck") selectedDeck=result.key;
    else selectedFolder=result.key;
    $("list-dialog").close();
    await reload();
    setPage(listKind==="Deck"?"decks":"folders");
    notice(editingList?"Lista actualizada.":"Lista creada. Ya puedes añadir cartas.");
  } catch(error) { $("list-error").textContent=error.message; }
  finally { $("save-list").disabled=false; }
});

function openMove(context) {
  moveContext=context;
  $("move-form").reset();
  $("move-error").textContent="";
  $("move-search").disabled=Boolean(context.row);
  $("move-source").disabled=Boolean(context.row);
  $("move-target").disabled=Boolean(context.target);
  refreshMoveSources();
  $("move-dialog").showModal();
}

function refreshMoveSources() {
  const search=$("move-search").value.trim().toLowerCase();
  const target=state.lists.find(item=>item.key===moveContext.target);
  const previous=$("move-source").value;
  const rows=moveContext.row ? [moveContext.row] : state.rows.filter(row=>
    target && row.game===target.game && row.location_key!==target.key && row.status!=="deck" &&
    [row.card_name,row.collector_number,row.location].some(value=>String(value??"").toLowerCase().includes(search)));
  $("move-source").innerHTML=rows.length ? rows.map(row=>
    `<option value="${esc(row.stock_key)}">${esc(row.card_name)} · ${esc(row.collector_number)} · ${esc(row.finish)} · ${esc(row.location)} · ×${row.quantity}</option>`).join("")
    : '<option value="">No hay cartas disponibles</option>';
  if(rows.some(row=>row.stock_key===previous)) $("move-source").value=previous;
  refreshMoveTargets();
}

function refreshMoveTargets() {
  const row=state.rows.find(item=>item.stock_key===$("move-source").value);
  const previous=$("move-target").value;
  const targets=row ? state.lists.filter(item=>item.game===row.game &&
    (item.key!==row.location_key || item.kind==="Deck") &&
    (!moveContext.target || item.key===moveContext.target)) : [];
  $("move-target").innerHTML=targets.length ? targets.map(item=>
    `<option value="${esc(item.key)}">${item.kind==="Deck"?"Deck":"Carpeta"} · ${esc(item.name)}</option>`).join("")
    : '<option value="">No hay destinos disponibles</option>';
  if(targets.some(item=>item.key===previous)) $("move-target").value=previous;
  if(moveContext.target) $("move-target").value=moveContext.target;
  $("move-preview").innerHTML=row ? `${image(row,"thumb")}<div><strong>${esc(row.card_name)}</strong><span>${esc(row.set_code)} · ${esc(row.finish)} · ${esc(row.condition)}</span></div>` : "";
  $("move-quantity").max=row?.quantity||0;
  $("move-quantity").value=1;
  $("move-availability").textContent=row ? `${row.quantity} copias disponibles en esta ubicación.` :
    "Busca y selecciona una carta del mismo juego.";
  refreshMoveBoard();
}

function refreshMoveBoard() {
  const target=state.lists.find(item=>item.key===$("move-target").value);
  const row=state.rows.find(item=>item.stock_key===$("move-source").value);
  const isDeck=target?.kind==="Deck";
  $("move-board-field").hidden=!isDeck;
  const boards=target?.boards || [];
  $("move-board").innerHTML=boards.map(board=>`<option>${board}</option>`).join("");
  $("save-move").disabled=!row||!target;
}

$("add-deck-cards").addEventListener("click",()=>openMove({target:selectedDeck}));
$("optimize-selected-deck").addEventListener("click",()=>{
  setPage("builder");setBuilderMode("improve");
  if([...$("optimizer-deck").options].some(option=>option.value===selectedDeck)) $("optimizer-deck").value=selectedDeck;
  optimizerReport=null;renderOptimizer();
});
$("add-folder-cards").addEventListener("click",()=>openMove({target:selectedFolder}));
$("move-search").addEventListener("input",refreshMoveSources);
$("move-source").addEventListener("change",refreshMoveTargets);
$("move-target").addEventListener("change",refreshMoveBoard);
$("close-move").addEventListener("click",()=>$("move-dialog").close());
$("move-form").addEventListener("submit",async event=>{
  event.preventDefault();
  $("save-move").disabled=true; $("move-error").textContent="";
  try {
    const result=await postJson("/api/move",{stock_key:$("move-source").value,
      target:$("move-target").value,quantity:Number($("move-quantity").value),board:$("move-board").value});
    $("move-dialog").close(); await reload();
    notice(`${result.quantity} copias movidas a ${result.destination}.`);
  } catch(error) { $("move-error").textContent=error.message; }
  finally { $("save-move").disabled=false; }
});

async function resolveConflict(id) {
  try {
    await postJson("/api/resolve",{id}); await reload();
    notice("Asignación pendiente actualizada.");
  } catch(error) { notice(error.message,true); }
}

const operationName = kind => kind === "sale" ? "Venta" : "Intercambio";
const isPendingOperation = operation => !operation.voided_at && operation.reconciled_import_id == null;
const operationMoney = (minor, currency) => new Intl.NumberFormat("es-CL", {
  style:"currency", currency, currencyDisplay:"code", maximumFractionDigits:currency === "CLP" ? 0 : 2
}).format(minor / 100);
const operationStatus = operation => operation.voided_at ? "Anulada" : isPendingOperation(operation) ? "Pendiente de conciliación" : "Conciliada";
let draft = {outgoing:[],incoming:[]};

function renderCommerce() {
  const operations = state.operations;
  const active = operations.filter(operation=>!operation.voided_at);
  const cash = new Map();
  active.forEach(operation=>cash.set(operation.currency,(cash.get(operation.currency)||0)+operation.cash_minor));
  $("commerce-metrics").innerHTML = [
    metric("Ventas", "$", active.filter(operation=>operation.kind==="sale").length, "Operaciones registradas"),
    metric("Intercambios", "⇄", active.filter(operation=>operation.kind==="trade").length, "Cartas entregadas y recibidas"),
    metric("Pendientes de conciliación", "↻", active.filter(isPendingOperation).length, "Ajustes locales de stock"),
    `<article class="metric"><div class="metric-label">Flujo de dinero neto</div><div class="commerce-balances">${cash.size ? [...cash].map(([currency,value])=>`<strong>${esc(operationMoney(value,currency))}</strong>`).join("") : '<strong>—</strong>'}</div><div class="metric-note">Por moneda registrada</div></article>`
  ].join("");
  const filter = $("commerce-filter").value;
  const selected = operations.filter(operation=>filter==="all" || operation.kind===filter || (filter==="pending" && isPendingOperation(operation)));
  $("commerce-history").innerHTML = selected.length ? selected.map(operation=>{
    const outgoing = operation.lines.filter(line=>line.direction==="out"), incoming = operation.lines.filter(line=>line.direction==="in");
    const lines = (rows,title) => rows.length ? `<div><h4>${title}</h4>${rows.map(line=>`<div class="operation-line"><span><strong>${esc(line.card_name)} · ×${line.quantity}</strong><small>${gameName(line.game)} · ${esc(line.set_code)} ${esc(line.collector_number)} · ${esc(line.finish)} · ${esc(line.condition)} · ${esc(line.location_name)}</small></span><span>${line.unit_value_minor == null ? "—" : esc(operationMoney(line.unit_value_minor*line.quantity,operation.currency))}</span></div>`).join("")}</div>` : "";
    return `<details class="operation-record"><summary><span><strong>#${operation.id} · ${operationName(operation.kind)}</strong><small>${esc(dateLabel(operation.created_at))}${operation.party ? ` · ${esc(operation.party)}` : ""}</small></span><span>${sum(outgoing)} entregadas${incoming.length ? ` · ${sum(incoming)} recibidas` : ""}</span><strong>${esc(operationMoney(operation.cash_minor,operation.currency))}</strong><span class="badge ${operation.voided_at ? "validation-invalid" : isPendingOperation(operation) ? "warning" : "available"}">${operationStatus(operation)}</span></summary><div class="operation-detail">${lines(outgoing,"Entregadas")}${lines(incoming,"Recibidas")}${operation.note ? `<p>${esc(operation.note)}</p>` : ""}${isPendingOperation(operation) ? `<button class="button secondary" data-void-operation="${operation.id}">Anular operación</button>` : ""}</div></details>`;
  }).join("") : '<div class="empty">Todavía no hay operaciones registradas con este filtro.</div>';
}

function searchMatches(row, query) {
  return [row.card_name,row.set_code,row.collector_number,row.location,gameName(row.game)].some(value=>String(value??"").toLowerCase().includes(query));
}

function refreshOutgoing(preselected="") {
  const search = $("out-search").value.trim().toLowerCase();
  const previous = preselected || $("out-card").value;
  const rows = state.rows.filter(row=>row.status!=="deck" && searchMatches(row, search));
  // Keep the selected exact print visible even when the list is capped.
  const visible = rows.slice(0,120);
  const selected = rows.find(row=>row.stock_key===previous);
  if (selected && !visible.includes(selected)) visible.unshift(selected);
  $("out-card").innerHTML = visible.length ? visible.map(row=>`<option value="${esc(row.stock_key)}">${esc(row.card_name)} · ${esc(row.collector_number)} · ${esc(row.set_code)} · ${esc(row.finish)} · ${esc(row.language)} · ${esc(row.condition)} · ${esc(row.location)} · ×${row.quantity} · ${esc(referencePrice([row]))}</option>`).join("") : '<option value="">Sin cartas disponibles</option>';
  if (selected) $("out-card").value = previous;
  refreshOutgoingQuantity();
}

function refreshOutgoingQuantity() {
  const key = $("out-card").value;
  const row = state.rows.find(item=>item.stock_key===key);
  const added = sum(draft.outgoing.filter(item=>item.stock_key===key));
  const available = (row?.quantity||0) - added;
  $("out-qty").max = available;
  $("out-qty").value = 1;
  $("add-out").disabled = available <= 0;
  $("out-reference").textContent = row ? `Referencia ${priceSourceName(row.price_source)} por copia · ${row.collector_number} · ${referencePrice([row])}` : "";
}

function refreshIncoming() {
  const search = $("in-search").value.trim().toLowerCase(), previous = $("in-card").value;
  const groups = groupRows(state.rows.filter(row=>searchMatches(row,search))).slice(0,120);
  $("in-card").innerHTML = groups.length ? groups.map(({row,members})=>`<option value="${row.printing_id}">${esc(row.card_name)} · ${esc(row.collector_number)} · ${esc(row.set_code)} · ${esc(row.finish)} · ${esc(row.language)} · ${esc(referencePrice(members))}</option>`).join("") : '<option value="">Sin coincidencias. Registra una impresión nueva.</option>';
  if (groups.some(({row})=>String(row.printing_id)===previous)) $("in-card").value = previous;
  refreshReceiptFolders();
}

function refreshReceiptFolders() {
  const manual = $("in-mode").value === "new";
  const game = manual ? $("in-game").value : state.rows.find(row=>String(row.printing_id)===$("in-card").value)?.game;
  const previous = $("in-destination").value;
  const folders = state.lists.filter(item=>item.kind==="Folder" && !item.local && item.game===game);
  $("in-destination").innerHTML = '<option value="">Intercambios recibidos (carpeta local)</option>' + folders.map(item=>`<option value="${esc(item.key)}">${esc(item.name)}</option>`).join("");
  if (folders.some(item=>item.key===previous)) $("in-destination").value = previous;
  $("in-new").hidden = !manual;
  $("in-existing").hidden = manual;
}

function draftAmount(value) { return value === "" ? null : Math.round(Number(value)*100); }

function renderDraft() {
  const kind = $("operation-kind").value, currency = $("operation-currency").value;
  $("operation-title").textContent = `Registrar ${operationName(kind).toLowerCase()}`;
  $("save-operation").textContent = `Registrar ${operationName(kind).toLowerCase()}`;
  $("incoming-side").hidden = $("cash-field").hidden = kind !== "trade";
  $("operation-kind").querySelector('option[value="sale"]').disabled = draft.incoming.length > 0;
  $("operation-currency").disabled = draft.outgoing.length + draft.incoming.length > 0;
  $("out-value-label").firstChild.textContent = kind === "sale" ? "Precio por copia" : "Valor por copia (opcional)";
  ["out-value","in-value","cash-adjustment"].forEach(id=>$(id).step=currency==="CLP"?"1":"0.01");
  const lineHtml = (items, direction) => items.length ? items.map((item,index)=>`<article class="operation-line"><span><strong>${esc(item.label)} · ×${item.quantity}</strong><small>${item.unit_value === "" ? "Sin valoración" : esc(operationMoney(draftAmount(item.unit_value)*item.quantity,currency))}</small></span><button class="move-button" type="button" data-remove-line="${direction}:${index}" aria-label="Quitar ${esc(item.label)}">Quitar</button></article>`).join("") : '<p class="muted">Añade las cartas de esta parte de la operación.</p>';
  $("out-lines").innerHTML = lineHtml(draft.outgoing,"outgoing");
  $("in-lines").innerHTML = lineHtml(draft.incoming,"incoming");
  const cash = kind === "sale" ? draft.outgoing.reduce((total,item)=>total+(draftAmount(item.unit_value)||0)*item.quantity,0) : (draftAmount($("cash-adjustment").value)||0);
  $("operation-summary").innerHTML = `<span>${sum(draft.outgoing)} entregadas${kind==="trade"?` · ${sum(draft.incoming)} recibidas`:""}</span><strong>${esc(operationMoney(cash,currency))}</strong>`;
  $("save-operation").disabled = !draft.outgoing.length || (kind==="trade" && !draft.incoming.length);
  refreshOutgoingQuantity();
}

function openCommerce(kind, row=null) {
  draft = {request_id:crypto.randomUUID(),outgoing:[],incoming:[]};
  $("commerce-form").reset();
  $("operation-kind").querySelector('option[value="sale"]').disabled = false;
  $("operation-kind").value = kind;
  $("operation-currency").value = state.imports[0]?.currency || "CLP";
  $("operation-error").textContent = "";
  $("out-search").value = row?.card_name || "";
  refreshOutgoing(row?.stock_key || "");
  refreshIncoming(); renderDraft();
  $("commerce-dialog").showModal();
}

function addDraftLine(direction) {
  const outgoing = direction === "outgoing", qtyField = $(outgoing?"out-qty":"in-qty"), valueField=$(outgoing?"out-value":"in-value");
  const qty = Number(qtyField.value), value = valueField.value;
  const currency = $("operation-currency").value;
  if (!Number.isInteger(qty) || qty<=0 || !qtyField.checkValidity()) throw new Error("Introduce una cantidad válida de copias.");
  if (value !== "" && (!valueField.checkValidity() || Number(value)<0 || (currency === "CLP" && !Number.isInteger(Number(value))))) throw new Error("Introduce un importe válido para la moneda.");
  if (outgoing) {
    if ($("operation-kind").value==="sale" && !(Number(value)>0)) throw new Error("Introduce el precio de venta por copia.");
    const row = state.rows.find(item=>item.stock_key===$("out-card").value);
    if (!row || row.quantity < qty+sum(draft.outgoing.filter(item=>item.stock_key===row.stock_key))) throw new Error("No hay suficientes copias.");
    draft.outgoing.push({stock_key:row.stock_key, quantity:qty, unit_value:value, label:`${row.card_name} · ${row.collector_number} · ${row.set_code} · ${row.finish} · ${row.language} · ${row.condition} · ${row.location}`});
  } else {
    let item;
    if ($("in-mode").value === "existing") {
      const row = state.rows.find(row=>String(row.printing_id)===$("in-card").value);
      if (!row) throw new Error("Selecciona una impresión o registra una nueva.");
      item = {printing_id:row.printing_id,label:`${row.card_name} · ${row.set_code} ${row.collector_number}`};
    } else {
      item = {game:$("in-game").value,card_name:$("in-name").value.trim(),set_code:$("in-set").value.trim(),collector_number:$("in-number").value.trim(),set_name:$("in-set-name").value.trim(),finish:$("in-finish").value.trim(),language:$("in-language").value.trim(),rarity:$("in-rarity").value.trim()};
      if (![item.card_name,item.set_code,item.collector_number,item.finish,item.language].every(Boolean)) throw new Error("Completa el nombre, código, número, acabado e idioma.");
      item.label=`${item.card_name} · ${item.set_code} ${item.collector_number}`;
    }
    const condition = $("in-condition").value.trim();
    if (!condition) throw new Error("Introduce la condición de la carta recibida.");
    draft.incoming.push({...item,quantity:qty,unit_value:value,condition,destination:$("in-destination").value});
  }
  valueField.value="";
  $("operation-error").textContent="";
  renderDraft();
}

$("commerce-filter").addEventListener("change",renderCommerce);
$("new-sale").addEventListener("click",()=>openCommerce("sale"));
$("new-trade").addEventListener("click",()=>openCommerce("trade"));
$("close-commerce").addEventListener("click",()=>$("commerce-dialog").close());
$("operation-kind").addEventListener("change",renderDraft);
$("operation-currency").addEventListener("change",renderDraft);
$("cash-adjustment").addEventListener("input",renderDraft);
$("out-search").addEventListener("input",()=>refreshOutgoing());
$("out-card").addEventListener("change",refreshOutgoingQuantity);
$("in-search").addEventListener("input",refreshIncoming);
["in-card","in-mode","in-game"].forEach(id=>$(id).addEventListener("change",refreshReceiptFolders));
[["add-out","outgoing"],["add-in","incoming"]].forEach(([id,direction])=>$(id).addEventListener("click",()=>{
  try { addDraftLine(direction); } catch(error) { $("operation-error").textContent=error.message; }
}));
$("commerce-dialog").addEventListener("click",event=>{
  const remove=event.target.closest("[data-remove-line]");
  if(remove) { const [direction,index]=remove.dataset.removeLine.split(":"); draft[direction].splice(Number(index),1); renderDraft(); }
});
$("commerce-form").addEventListener("submit",async event=>{
  event.preventDefault();
  $("save-operation").disabled=true; $("operation-error").textContent="";
  try {
    await postJson("/api/commerce",{...draft,kind:$("operation-kind").value,currency:$("operation-currency").value,
      party:$("operation-party").value,note:$("operation-note").value,cash_adjustment:$("cash-adjustment").value});
    $("commerce-dialog").close(); await reload(); setPage("commerce");
    notice("Operación registrada y stock actualizado.");
  } catch(error) { $("operation-error").textContent=error.message; }
  finally { $("save-operation").disabled=false; }
});
$("commerce-history").addEventListener("click",async event=>{
  const button=event.target.closest("[data-void-operation]");
  if(!button || !confirm("¿Anular esta operación y revertir el ajuste de inventario?")) return;
  button.disabled=true;
  try { await postJson("/api/commerce/void",{id:Number(button.dataset.voidOperation)}); await reload(); notice("Operación anulada. Stock actualizado."); }
  catch(error) { notice(error.message,true); button.disabled=false; }
});

function cardDetail(row) {
  const fields = [["Edición",row.set_name],["Código",row.collector_number],["Acabado",row.finish],
    ["Rareza",row.rarity],["Idioma",row.language],["Condición",row.condition],["Copias",row.quantity],
    ["Ubicación",row.location],["Precio unitario",row.review_required ? "Revisión pendiente" :
      money(row.market_price_minor) + (row.market_price_minor != null ? " " + (row.currency || "(moneda sin confirmar)") : "")],
    ["Fuente del precio",`${priceSourceName(row.price_source)} · ${dateLabel(row.price_updated_at)}`],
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
    <div class="group-actions"><button class="button primary" data-move="${state.rows.indexOf(row)}">↔ Mover copias</button>${commerceButton(row)}<button class="button secondary" data-price="${row.printing_id}">Actualizar precio</button></div>
    </div></div>`;
  if (!$("card-dialog").open) $("card-dialog").showModal();
}

function groupDetail(indices) {
  const members = indices.split(",").map(index=>state.rows[Number(index)]).filter(Boolean);
  if (!members.length) return;
  const group = groupRows(members)[0], row = group.row;
  $("card-detail").innerHTML = `<div class="detail-layout"><div>${image(row,"detail-image",true)}</div>
    <div class="detail-right"><span class="card-subtitle">${dot(row.game)} ${gameName(row.game)}</span><h2>${esc(row.card_name)}</h2>
    <p><strong>${esc(row.collector_number)}</strong> · ${esc(row.set_code)} · ${esc(row.finish)} · ${esc(row.language)}</p>
    <p>${counted(group.quantity,"copia","copias")} · ${counted(group.locations,"ubicación","ubicaciones")}</p><button class="button secondary" data-price="${row.printing_id}">Actualizar precio</button>
    <h3>Copias de esta impresión</h3><div class="group-copies">${members.map(item=>`<article class="group-copy">
      <div><strong>${esc(item.set_code)} ${esc(item.collector_number)} · ×${fmt.format(item.quantity)}</strong>
      <small>${esc(item.finish)} · ${esc(item.language)} · ${esc(item.condition)}</small>
      <small>${esc(item.location)}${item.board ? ` · ${esc(item.board)}` : ""}</small>
      <small>${groupPrice({row:item,members:[item]})}</small></div>
      <div class="group-actions"><button class="move-button" data-card="${state.rows.indexOf(item)}">Ficha</button>
      <button class="move-button" data-move="${state.rows.indexOf(item)}">Mover</button>${commerceButton(item)}</div></article>`).join("")}</div></div></div>`;
  if (!$("card-dialog").open) $("card-dialog").showModal();
}

document.addEventListener("click", event => {
  const price = event.target.closest("[data-price]");
  if (price) { event.stopPropagation(); openPriceEditor(Number(price.dataset.price)); return; }
  const trade = event.target.closest("[data-commerce]");
  if (trade) {
    if ($("card-dialog").open) $("card-dialog").close();
    openCommerce("sale", state.rows[Number(trade.dataset.commerce)]);
    return;
  }
  const move = event.target.closest("[data-move]");
  if (move) {
    event.stopPropagation();
    if ($("card-dialog").open) $("card-dialog").close();
    openMove({row:state.rows[Number(move.dataset.move)]});
    return;
  }
  const card = event.target.closest("[data-card]");
  if (card) { cardDetail(state.rows[Number(card.dataset.card)]); return; }
  const group = event.target.closest("[data-group]");
  if (group) { groupDetail(group.dataset.group); return; }
  const deck = event.target.closest("[data-deck]");
  if (deck) { selectedDeck = decks()[Number(deck.dataset.deck)].key; renderDecks(); }
  const folder = event.target.closest("[data-folder]");
  if (folder) { selectedFolder = folders()[Number(folder.dataset.folder)].key; renderFolders(); }
  const resolve = event.target.closest("[data-resolve]");
  if (resolve) resolveConflict(Number(resolve.dataset.resolve));
  const nav = event.target.closest("[data-page]");
  if (nav) setPage(nav.dataset.page);
  const game = event.target.closest("[data-game]");
  if (game) setGame(game.dataset.game);
});
document.addEventListener("keydown", event => {
  if ((event.key === "Enter" || event.key === " ") && event.target.matches("tr[data-card], tr[data-group]")) {
    event.preventDefault();
    if (event.target.dataset.group) groupDetail(event.target.dataset.group);
    else cardDetail(state.rows[Number(event.target.dataset.card)]);
  }
});
["search","status-filter","location-filter","set-filter","sort-filter"].forEach(id => $(id).addEventListener(id === "search" ? "input" : "change",()=>{
  collectionPage=0; renderCollection();
}));
$("previous-page").addEventListener("click",()=>{ collectionPage=Math.max(0,collectionPage-1); renderCollection(); });
$("next-page").addEventListener("click",()=>{ collectionPage++; renderCollection(); });
["table","grid"].forEach(mode => $(mode+"-view").addEventListener("click",() => {
  view=mode;
  ["table","grid"].forEach(item => $(item+"-view").classList.toggle("selected",item===view));
  renderCollection();
}));
$("close-card").addEventListener("click",()=> $("card-dialog").close());
$("card-dialog").addEventListener("click",event=> { if(event.target === $("card-dialog")) $("card-dialog").close(); });
function updateImportSource() {
  const source = $("import-source").value;
  const binder = source === "manabox" && $("manabox-mode").value === "binder";
  const merge = source === "manabox" ? $("manabox-strategy").value : "";
  $("manabox-strategy-field").hidden = source !== "manabox";
  $("manabox-mode-field").hidden = source !== "manabox";
  $("binder-name-field").hidden = !binder;
  $("binder-name").required = binder;
  $("binder-name").disabled = !binder;
  if (binder && !$("binder-name").value && $("csv-file").files[0]) $("binder-name").value = $("csv-file").files[0].name.replace(/\.csv$/i, "");
  const scope = source === "sorted" ? $("import-game").value : "mtg";
  $("import-game-field").hidden = source !== "sorted";
  $("import-game").disabled = source !== "sorted";
  const scopeText = {
    sorted: scope ? `Actualiza únicamente ${gameName(scope)} desde Sorted. Las cartas del otro juego se conservan.` : "Selecciona una exportación completa de Sorted con todas tus carpetas y decks.",
    manabox: "Importa toda tu colección física de Magic desde ManaBox. Las listas de seguimiento se omiten; los decks registrados sin formato se conservan como carpetas. Gundam se conserva.",
    dragon_shield: "Importa el CSV completo de Magic de Dragon Shield, con sus carpetas e impresiones. Gundam se conserva."
  };
  $("import-scope").textContent = merge === "all" ? "Añade todas las copias del CSV a la colección actual. Si coincide un nombre de carpeta, se crea una carpeta adicional. Las existencias y operaciones anteriores se conservan." : merge === "missing" ? "Añade las cantidades que superen las existencias por impresión de Magic. Conserva las carpetas, valoraciones y operaciones anteriores." : binder ? "Actualiza solo la carpeta indicada de Magic. Conserva las demás carpetas y las operaciones comerciales pendientes." : scopeText[source];
  $("import-confirm-text").textContent = merge === "all" ? "Confirmo que las cartas de este CSV son copias físicas adicionales a mi colección actual." : merge === "missing" ? "Confirmo que deseo añadir solo las cantidades faltantes del CSV." : binder ? "Confirmo que el CSV contiene todas las cartas físicas de esta carpeta." : scope ? `Confirmo que la exportación incluye toda mi colección de ${gameName(scope)}.` : "Confirmo que es una exportación de toda la colección.";
  $("submit-import").textContent = merge ? "Añadir a la colección" : "Importar instantánea";
  $("full-confirm").checked = false;
  $("allow-missing-lists").checked = false;
  $("allow-missing-lists").disabled = binder || Boolean(merge);
  $("currency").disabled = source === "manabox";
  $("currency").value = source === "manabox" ? "" : (state.imports.find(item=>(item.source || "sorted") === source && (item.game_scope || "") === scope)?.currency || "");
  const pending = state.operations.filter(isPendingOperation);
  $("commerce-reconcile").hidden = pending.length === 0;
  $("reconcile-confirm").required = pending.length > 0;
  $("reconcile-confirm").checked = false;
  $("reconcile-items").innerHTML = pending.map(operation=>{
    const outsideScope = scope && operation.lines.some(line=>line.game !== scope);
    return `<label class="check"><input type="checkbox" data-reconcile-id="${operation.id}" ${binder || merge || outsideScope ? "disabled" : ""}> #${operation.id} · ${operation.kind === "sale" ? "Venta" : "Intercambio"} · ${esc(dateLabel(operation.created_at))}${operation.party ? ` · ${esc(operation.party)}` : ""}${binder || merge ? " · Se conserva pendiente" : outsideScope ? " · Se conserva pendiente (incluye otro juego)" : ""}</label>`;
  }).join("");
}
$("import-source").addEventListener("change",updateImportSource);
$("import-game").addEventListener("change",updateImportSource);
$("manabox-mode").addEventListener("change",updateImportSource);
$("manabox-strategy").addEventListener("change",updateImportSource);
$("csv-file").addEventListener("change",()=>{
  if ($("import-source").value === "manabox" && $("manabox-mode").value === "binder" && !$("binder-name").value) $("binder-name").value = $("csv-file").files[0]?.name.replace(/\.csv$/i, "") || "";
});
$("import-button").addEventListener("click",()=>{
  $("import-form").reset();
  $("import-source").value = state.imports[0]?.source || "sorted";
  $("import-game").value = state.imports[0]?.game_scope || "";
  $("manabox-mode").value = state.imports[0]?.folder_scope ? "binder" : "collection";
  updateImportSource();
  $("import-error").textContent = ""; $("import-dialog").showModal();
});
$("close-import").addEventListener("click",()=> $("import-dialog").close());
$("import-form").addEventListener("submit",async event=>{
  event.preventDefault();
  const file = $("csv-file").files[0];
  if (!file || !$("full-confirm").checked) return;
  $("submit-import").disabled = true; $("import-error").textContent = "";
  try {
    const reconcile = [...document.querySelectorAll("[data-reconcile-id]:checked")].map(item=>Number(item.dataset.reconcileId));
    const headers = {"X-TCG-Token":state.token,
      "X-Filename":encodeURIComponent(file.name),"X-Full-Snapshot":"yes","X-Currency":$("currency").value,
      "X-Import-Source":$("import-source").value,"X-Allow-Missing-Lists":$("allow-missing-lists").checked?"yes":"no",
      "X-Import-Game":$("import-source").value === "sorted" ? $("import-game").value : "mtg",
      "Content-Type":"application/octet-stream"};
    if ($("import-source").value === "manabox" && $("manabox-mode").value === "binder") headers["X-Import-Binder"] = encodeURIComponent($("binder-name").value);
    if ($("import-source").value === "manabox" && $("manabox-strategy").value) headers["X-Import-Merge"] = $("manabox-strategy").value;
    if (!$("commerce-reconcile").hidden) headers["X-Commerce-Reconcile"] = JSON.stringify(reconcile);
    const result = await api("/api/import",{method:"POST",headers,body:file});
    $("import-dialog").close();
    await reload();
    notice(result.status === "unchanged" ? "Esta instantánea ya estaba importada." : result.merge_mode ?
      `Colección ampliada: ${result.imported_quantity} cartas añadidas · ${result.skipped_quantity} ya existentes · ${result.quantity} en total.${result.warnings.length ? " Revisa las advertencias en Actividad." : ""}` :
      `Importación completada: ${result.imported_quantity ?? result.quantity} cartas${result.scope ? ` de ${gameName(result.scope)} · ${result.quantity} en total` : ""}.${result.warnings.length ? " Revisa las advertencias en Actividad." : ""}`);
  } catch(error) { $("import-error").textContent=error.message; }
  finally { $("submit-import").disabled=false; }
});
async function pollSync() {
  clearTimeout(pollTimer);
  try {
    await reload();
    const job=state.job;
    if (job.status === "running") { if (job.kind === "prices") notice(job.message || "Consultando precios de mercado…"); pollTimer=setTimeout(pollSync,1300); return; }
    if (job.status === "complete") {
      const result=job.result;
      if (job.kind === "prices") {
        notice(`Precios: ${result.updated} valoraciones registradas · ${result.unchanged} sin cambios · ${result.manual} manuales conservadas · ${result.unavailable} sin precio verificable · ${result.errors} errores. Consulta Actividad para el detalle.`,Boolean(result.unavailable || result.errors));
      } else notice(`Catálogo actualizado: ${result.matched}/${result.total} coincidencias · ${result.unmatched} pendientes · ${result.errors} errores.`,
        Boolean(result.unmatched || result.errors));
    } else if (job.status === "error") notice(job.message,true);
  } catch(error) { notice(error.message,true); $("sync-button").disabled=false; $("price-sync-button").disabled=false; }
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
