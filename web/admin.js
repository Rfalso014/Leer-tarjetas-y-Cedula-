// Panel del administrador. Todo lo que viene del servidor se pinta con textContent (nunca como HTML).
"use strict";

const $ = (id) => document.getElementById(id);
const API = "/api/admin";
const PASO = 100;                      // filas que se pintan de cada vez
let registros = [];
let elegido = null;
let tipoFiltro = "";
let limite = PASO;
let esEstePc = false;

// ------------------------------------------------------------------ utilidades

function el(tag, props = {}, ...hijos) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k === "text") n.textContent = v;
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const h of hijos) if (h != null && h !== false) n.append(h);
  return n;
}

function ico(nombre) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("class", "i");
  s.setAttribute("aria-hidden", "true");
  const u = document.createElementNS("http://www.w3.org/2000/svg", "use");
  u.setAttribute("href", `#i-${nombre}`);
  s.append(u);
  return s;
}

class SinSesion extends Error {}

async function api(ruta, datos, como = "json") {
  let r;
  try {
    r = await fetch(API + ruta, datos === undefined ? { credentials: "same-origin" } : {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(datos),
    });
  } catch {
    throw new Error("No hay conexión con el servidor. ¿Está encendido el PC?");
  }
  if (r.status === 401 && ruta !== "/entrar") { mostrarAcceso(); throw new SinSesion(); }
  if (!r.ok) {
    let msg = `Error ${r.status}`;
    try { msg = (await r.json()).error || msg; } catch { /* sin cuerpo */ }
    throw new Error(msg);
  }
  return como === "blob" ? r.blob() : r.json();
}

let tAviso;
function aviso(texto, tipo = "ok") {
  const a = $("aviso");
  a.replaceChildren(ico(tipo === "ok" ? "check" : "alerta"), texto);
  a.hidden = false;
  clearTimeout(tAviso);
  tAviso = setTimeout(() => { a.hidden = true; }, 4000);
}

function fallo(e) { if (!(e instanceof SinSesion)) aviso(e.message, "mal"); }

function mensaje(id, texto, tipo) {
  const m = $(id);
  m.className = `msg ${tipo}`;
  m.replaceChildren(...(texto ? [ico(tipo === "ok" ? "check" : tipo === "info" ? "reloj" : "alerta"), el("span", { text: texto })] : []));
  m.hidden = !texto;
}

async function ocupado(boton, fn) {           // el botón muestra que trabaja y no se pulsa dos veces
  if (boton.getAttribute("aria-busy") === "true") return;
  boton.setAttribute("aria-busy", "true");
  boton.disabled = true;
  try { return await fn(); } finally { boton.removeAttribute("aria-busy"); boton.disabled = false; }
}

function confirmar({ titulo, texto, boton, peligro = true }) {
  const d = $("dlg");
  $("dlg-t").textContent = titulo;
  $("dlg-p").textContent = texto;
  $("dlg-si").textContent = boton;
  $("dlg-si").className = `btn ${peligro ? "peligro lleno" : "primario"}`;
  $("dlg-ico").className = `ico ${peligro ? "" : "normal"}`;
  d.returnValue = "no";
  d.showModal();
  $("dlg-si").focus();
  return new Promise((ok) => d.addEventListener("close", () => ok(d.returnValue === "si"), { once: true }));
}

// fechas: «21/12/2026 14:03:37» → Date
function fechaDe(txt) {
  const m = /^(\d\d)\/(\d\d)\/(\d{4})(?: (\d\d):(\d\d))?/.exec(txt || "");
  return m ? new Date(+m[3], +m[2] - 1, +m[1], +(m[4] || 0), +(m[5] || 0)) : null;
}
const DIA = 864e5;
function hoy0() { const d = new Date(); d.setHours(0, 0, 0, 0); return d; }
const fDia = new Intl.DateTimeFormat("es", { day: "numeric", month: "short" });
const fDiaAnio = new Intl.DateTimeFormat("es", { day: "numeric", month: "short", year: "numeric" });
const fHora = new Intl.DateTimeFormat("es", { hour: "2-digit", minute: "2-digit" });
const fLargo = new Intl.DateTimeFormat("es", { weekday: "long", day: "numeric", month: "long" });
const fNum = new Intl.NumberFormat("es");

function diaTxt(d) {
  if (!d) return "–";
  const h = hoy0();
  if (d >= h) return "Hoy";
  if (d >= new Date(h - DIA)) return "Ayer";
  return (d.getFullYear() === h.getFullYear() ? fDia : fDiaAnio).format(d);
}

// «MARÍA DE LOS ÁNGELES» → «María de los Ángeles» (solo en pantalla: el PDF y el Excel quedan como se leyeron)
const MENORES = new Set(["de", "del", "la", "las", "los", "y", "e", "da", "do", "dos", "van", "von"]);
function bonito(t) {
  if (!t || t !== t.toUpperCase()) return t || "";
  return t.toLowerCase().split(/(\s+|-)/).map((p, i) => (i && MENORES.has(p)) ? p : p.charAt(0).toUpperCase() + p.slice(1)).join("");
}

function iniciales(nombre) {
  const p = nombre.split(/\s+/).filter(Boolean);
  return p.length ? (p[0][0] + (p.length > 1 ? p[p.length - 1][0] : "")).toUpperCase() : "?";
}
function colorDe(t) { let h = 0; for (const c of t) h = (h * 31 + c.codePointAt(0)) >>> 0; return `av${h % 6}`; }
function avatar(r, grande = false) {
  if (!r.nombre) return el("span", { class: `avatar av-sim ${grande ? "g" : ""}`, "aria-hidden": "true" }, ico(r.tipo === "SIM" ? "sim" : "pdf"));
  return el("span", { class: `avatar ${colorDe(r.nombre)} ${grande ? "g" : ""}`, "aria-hidden": "true", text: iniciales(r.nombre) });
}
const ICO_TIPO = (t) => t.startsWith("Pasaporte") ? "pasaporte" : t === "SIM" ? "sim" : "logo";

function vacio(icono, titulo, texto, accion, clase = "") {
  return el("div", { class: `vacio ${clase}` }, el("div", { class: "ico" }, ico(icono)), el("b", { text: titulo }),
    texto ? el("p", { text: texto }) : null, accion || null);
}

function kpi({ icono, titulo, valor, nota, color = "", sube = false, onclick, etiqueta }) {
  const cuerpo = [el("div", { class: "ico" }, ico(icono)),
    el("div", {}, el("small", { text: titulo }), el("b", { class: /^[\d.,\s%]+$/.test(String(valor)) ? "num" : "palabra", text: String(valor) }), nota ? el("em", { class: sube ? "sube" : "", text: nota }) : null)];
  return onclick ? el("button", { type: "button", class: `kpi ${color}`, onclick, "aria-label": etiqueta }, ...cuerpo)
    : el("div", { class: `kpi ${color}` }, ...cuerpo);
}

function kpisCargando(caja, n) {
  caja.replaceChildren(...Array.from({ length: n }, () => el("div", { class: "kpi", "aria-hidden": "true" },
    el("span", { class: "esq", style: "width: 40px; height: 40px; border-radius: 11px" }),
    el("div", { style: "flex: 1; display: grid; gap: 8px; padding-top: 4px" }, el("span", { class: "esq", style: "width: 60%" }), el("span", { class: "esq", style: "width: 40%; height: 20px" })))));
}

for (const f of document.querySelectorAll(".fecha-hoy")) f.textContent = fLargo.format(new Date());

// ------------------------------------------------------------------ modo claro / oscuro (se recuerda en este navegador)

function pintarTema() {
  const oscuro = document.documentElement.dataset.tema === "oscuro";
  for (const b of document.querySelectorAll(".tema")) b.setAttribute("aria-pressed", String(oscuro));
  document.querySelector('meta[name="theme-color"]').content = oscuro ? "#141d23" : "#46606e";
}
for (const b of document.querySelectorAll(".tema")) b.addEventListener("click", () => {
  const nuevo = document.documentElement.dataset.tema === "oscuro" ? "claro" : "oscuro";
  document.documentElement.dataset.tema = nuevo;
  try { localStorage.setItem("admin-tema", nuevo); } catch { /* sin almacenamiento: dura hasta recargar */ }
  pintarTema();
});
pintarTema();

// ------------------------------------------------------------------ entrar / salir

function mostrarAcceso() {
  $("dlg").open && $("dlg").close();
  $("ficha").open && $("ficha").close();
  $("v-panel").hidden = true;
  $("v-acceso").hidden = false;
  $("contrasena").value = "";
  $("contrasena").focus();
}

$("ver-clave").addEventListener("click", () => {
  const i = $("contrasena"), ver = i.type === "password";
  i.type = ver ? "text" : "password";
  $("ver-clave").setAttribute("aria-pressed", String(ver));
  $("ver-clave").setAttribute("aria-label", ver ? "Ocultar la contraseña" : "Mostrar la contraseña");
  i.focus();
});

$("f-entrar").addEventListener("submit", (ev) => {
  ev.preventDefault();
  if (!$("contrasena").value) {
    $("error-entrar").textContent = "Escribe la contraseña.";
    $("error-entrar").hidden = false;
    return $("contrasena").focus();
  }
  ocupado($("b-entrar"), async () => {
    try {
      await api("/entrar", { contrasena: $("contrasena").value });
      $("error-entrar").hidden = true;
      $("caja-clave").classList.remove("mal");
      $("contrasena").value = "";
      await abrirPanel();
    } catch (e) {
      $("error-entrar").textContent = e.message;
      $("error-entrar").hidden = false;
      $("caja-clave").classList.add("mal");
      $("contrasena").select();
    }
  });
});

$("b-salir").addEventListener("click", async () => {
  try { await api("/salir", {}); } catch { /* da igual: la sesión caduca sola */ }
  registros = [];
  history.replaceState(null, "", location.pathname);
  mostrarAcceso();
});

async function abrirPanel() {
  const s = await api("/sesion");
  esEstePc = s.es_este_pc;
  $("v-acceso").hidden = true;
  $("v-panel").hidden = false;
  irA(false);
  cargarEstado();
}

// ------------------------------------------------------------------ secciones

const SECCIONES = { registros: () => cargarRegistros(), actividad: () => cargarActividad(), ajustes: () => cargarAjustes() };

function irA(enfocar = true) {
  const v = location.hash.slice(1) in SECCIONES ? location.hash.slice(1) : "registros";
  for (const s of Object.keys(SECCIONES)) $(`s-${s}`).hidden = s !== v;
  for (const a of document.querySelectorAll(".nav a")) {
    if (a.dataset.v === v) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  document.title = `${$(`s-${v}`).querySelector("h1").textContent} · Panel del administrador`;
  if (enfocar) $(`s-${v}`).focus({ preventScroll: true });
  window.scrollTo(0, 0);
  SECCIONES[v]();
}
window.addEventListener("hashchange", () => { if (!$("v-panel").hidden) irA(); });

// ------------------------------------------------------------------ registros

async function cargarRegistros() {
  $("kpis-reg").replaceChildren(el("div", { class: "heroe cargando", "aria-hidden": "true" }), el("div", { class: "melocoton cargando", "aria-hidden": "true" }));
  $("tabla-caja").setAttribute("aria-busy", "true");
  $("vacio").hidden = true;
  $("mas").hidden = true;
  $("filas").replaceChildren(...Array.from({ length: 6 }, () => el("tr", { "aria-hidden": "true" },
    el("td", {}, el("div", { class: "cliente" }, el("span", { class: "esq", style: "width: 36px; height: 36px; border-radius: 50%" }),
      el("div", { style: "flex: 1; display: grid; gap: 6px" }, el("span", { class: "esq", style: "width: 70%" }), el("span", { class: "esq", style: "width: 40%" })))),
    ...[60, 50, 60, 40].map((w) => el("td", {}, el("span", { class: "esq", style: `width: ${w}%` }))))));
  try {
    registros = (await api("/registros")).map((r) => ({ ...r, cuando: fechaDe(r.fecha), vista: bonito(r.nombre) }));
  } catch (e) {
    if (e instanceof SinSesion) return;
    $("kpis-reg").replaceChildren();
    $("filas").replaceChildren();
    $("tabla-caja").removeAttribute("aria-busy");
    $("vacio").replaceChildren(vacio("alerta", "No se pudieron cargar los registros", e.message,
      el("button", { class: "btn", type: "button", onclick: () => cargarRegistros() }, ico("refrescar"), "Reintentar"), "mal"));
    $("vacio").hidden = false;
    return;
  }
  $("tabla-caja").removeAttribute("aria-busy");
  pintarKpis();
  const sel = $("f-pais"), actual = sel.value;
  const paises = [...new Set(registros.map((r) => r.pais).filter(Boolean))].sort((a, b) => a.localeCompare(b, "es"));
  sel.replaceChildren(el("option", { value: "", text: "Todos" }), ...paises.map((p) => el("option", { value: p, text: p })));
  sel.value = paises.includes(actual) ? actual : "";
  pintarTabla();
  if (elegido != null) ver(elegido, false);
}

function pintarKpis() {
  const h = hoy0(), ayer = new Date(h - DIA), hace7 = new Date(h - 6 * DIA);
  const desde = (d0, d1 = Infinity) => registros.filter((r) => r.cuando && r.cuando >= d0 && r.cuando < d1);
  const nHoy = desde(h).length, nAyer = desde(ayer, h).length;
  const semana = desde(hace7);
  const pas = semana.filter((r) => r.tipo.startsWith("Pasaporte")).length;
  const dud = registros.filter((r) => r.estado === "Dudoso").length;
  const dif = nHoy - nAyer;
  const total = registros.length, pct = total ? Math.round(100 * dud / total) : 0;

  // envíos de cada uno de los últimos 7 días, para las barras
  const fCorto = new Intl.DateTimeFormat("es", { weekday: "short" }), fLargoDia = new Intl.DateTimeFormat("es", { weekday: "long", day: "numeric" });
  const dias = Array.from({ length: 7 }, (_, i) => { const d0 = new Date(+h - (6 - i) * DIA); return { d0, n: desde(d0, new Date(+d0 + DIA)).length }; });
  const max = Math.max(1, ...dias.map((d) => d.n));
  const barras = el("div", { class: "barras", role: "img", "aria-label": `Envíos por día: ${dias.map((d) => `${fLargoDia.format(d.d0)}, ${d.n}`).join("; ")}` },
    ...dias.map((d, i) => el("div", { class: `dia ${i === 6 ? "hoy" : ""} ${d.n ? "" : "cero"}`, "aria-hidden": "true" },
      el("span", { class: "num", text: fNum.format(d.n) }),
      el("div", { class: "riel" }, el("div", { style: `height: ${d.n ? Math.max(6, Math.round(100 * d.n / max)) : 0}%` })),
      el("small", { text: i === 6 ? "hoy" : fCorto.format(d.d0).replace(".", "") }))));

  const tend = dif > 0 ? ["sube", "sube", `${fNum.format(dif)} más que ayer`] : dif < 0 ? ["baja", "baja", `${fNum.format(-dif)} menos que ayer`] : ["igual", "igual", "Igual que ayer"];
  const heroe = el("div", { class: "heroe" },
    el("div", { class: "heroe-izq" },
      el("p", { class: "heroe-tit", text: "Envíos de hoy" }),
      el("div", { class: "heroe-cifra" }, el("b", { class: "heroe-num num", text: fNum.format(nHoy) }), el("span", { text: nHoy === 1 ? "envío" : "envíos" })),
      el("span", { class: `tendencia ${tend[0]}` }, ico(tend[1]), tend[2]),
      el("ul", { class: "heroe-datos" },
        el("li", {}, el("span", { class: "ico" }, ico("reloj")), el("div", {}, el("small", { text: "Media diaria (7 días)" }),
          el("b", { class: "num", text: fNum.format(Math.round(semana.length / 7 * 10) / 10) }))),
        el("li", {}, el("span", { class: "ico" }, ico("pasaporte")), el("div", {}, el("small", { text: "Pasaportes (7 días)" }),
          el("b", { class: "num", text: semana.length ? `${fNum.format(pas)} · ${Math.round(100 * pas / semana.length)} %` : "0" }))))),
    el("div", { class: "heroe-graf" },
      el("div", { class: "graf-cab" }, el("p", { text: "Últimos 7 días" }), el("b", { class: "num", text: `${fNum.format(semana.length)} ${semana.length === 1 ? "envío" : "envíos"}` })),
      barras));

  // medidor de media luna con el porcentaje dentro: qué parte de todos los registros tiene datos dudosos
  const medidor = el("div", { class: "medidor", "aria-hidden": "true" });
  medidor.innerHTML = `<svg viewBox="0 0 140 84"><path class="pista-m" d="M14 74a56 56 0 0 1 112 0" pathLength="100"/>`
    + (pct ? `<path class="lleno-m" d="M14 74a56 56 0 0 1 112 0" pathLength="100" stroke-dasharray="${pct} 100"/>` : "")
    + `<text x="70" y="66" text-anchor="middle">${pct}%</text></svg>`;
  medidor.append(el("small", { text: "del total" }));
  const melocoton = el("div", { class: "melocoton" },
    el("p", { class: "mel-tit", text: "Con datos dudosos" }),
    el("div", { class: "mel-fila" },
      el("div", {}, el("b", { class: "mel-num num", text: fNum.format(dud) }), el("span", { class: "mel-de", text: `de ${fNum.format(total)} ${total === 1 ? "registro" : "registros"}` })),
      medidor),
    el("p", { class: "mel-txt", text: dud ? "Tienen algún dato que el lector no vio claro y nadie corrigió." : "Todo lo enviado se leyó bien o ya se corrigió a mano." }),
    dud ? el("button", { type: "button", class: "mel-btn", onclick: () => { limpiarFiltros(false); $("f-estado").value = "Dudoso"; aplicar(); $("tabla-caja").scrollIntoView({ behavior: "smooth", block: "nearest" }); } },
      el("span", { class: "mel-ico" }, ico("alerta")), el("span", { text: dud === 1 ? "Revisar el registro dudoso" : `Revisar los ${fNum.format(dud)} dudosos` }), el("span", { class: "mel-ir" }, ico("flecha"))) : null);
  $("kpis-reg").replaceChildren(heroe, melocoton);
}
function sinAcentos(t) { return (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }

function hayFiltros() {
  return Boolean($("q").value.trim() || tipoFiltro || $("f-pais").value || $("f-estado").value || $("f-fecha").value !== "todo");
}

function filtrados() {
  const q = sinAcentos($("q").value.trim());
  const pais = $("f-pais").value, estado = $("f-estado").value, fecha = $("f-fecha").value;
  const h = hoy0();
  const desde = fecha === "hoy" ? h : fecha === "todo" ? null : new Date(h - (+fecha - 1) * DIA);
  return registros.filter((r) => {
    if (tipoFiltro && !r.tipo.startsWith(tipoFiltro)) return false;
    if (pais && r.pais !== pais) return false;
    if (estado && r.estado !== estado) return false;
    if (desde && (!r.cuando || r.cuando < desde)) return false;
    if (q && !sinAcentos(`${r.nombre} ${r.documento} ${r.cedula} ${r.iccid}`).includes(q)) return false;
    return true;
  });
}

const CHIP = { "Bien leído": "bien", Corregido: "corr", Dudoso: "dud" };

function fila(r) {
  const tr = el("tr", { tabindex: "0", "aria-selected": String(elegido === r.id), "data-id": r.id, onclick: () => ver(r.id),
    onkeydown: (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); ver(r.id); }
      else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        (e.key === "ArrowDown" ? tr.nextElementSibling : tr.previousElementSibling)?.focus();
      }
    } },
  el("td", {}, el("div", { class: "cliente" }, avatar(r), el("div", {},
    el("b", { text: r.vista || (r.tipo === "SIM" ? "SIM sin cliente" : "Sin nombre") }),
    el("small", { text: [r.tipo, r.origen && `desde ${r.origen}`].filter(Boolean).join(" · ") })))),
  el("td", { class: "num", text: r.documento || r.iccid || "–" }),
  el("td", { text: r.pais || "–" }),
  el("td", {}, el("span", { class: `chip ${CHIP[r.estado] || ""}`, text: r.estado })),
  el("td", { class: "cuando" }, el("b", { text: diaTxt(r.cuando) }), el("small", { class: "num", text: r.cuando ? fHora.format(r.cuando) : "" })));
  return tr;
}

function pintarTabla() {
  const lista = filtrados();
  const total = registros.length;
  $("cuenta").textContent = hayFiltros() ? `${fNum.format(lista.length)} de ${fNum.format(total)} registros` : `${fNum.format(total)} registros`;
  $("b-limpiar").hidden = !hayFiltros();
  $("filas").replaceChildren(...lista.slice(0, limite).map(fila));
  const quedan = lista.length - limite;
  $("mas").hidden = quedan <= 0;
  $("b-mas").textContent = `Ver ${Math.min(PASO, quedan)} más (quedan ${fNum.format(quedan)})`;
  $("vacio").hidden = lista.length > 0;
  if (!lista.length) {
    $("vacio").replaceChildren(total
      ? vacio("buscar", $("q").value.trim() ? `Nada coincide con «${$("q").value.trim()}»` : "Ningún registro con esos filtros",
        "Prueba con otra búsqueda o quita los filtros.", el("button", { class: "btn", type: "button", onclick: () => limpiarFiltros() }, "Quitar filtros"))
      : vacio("envio", "Todavía no ha llegado ningún envío", "Cuando un representante pulse «Enviar» en su teléfono, aparecerá aquí."));
  }
}

function aplicar() { limite = PASO; pintarTabla(); }

function limpiarFiltros(pintar = true) {
  $("q").value = "";
  $("f-pais").value = ""; $("f-estado").value = ""; $("f-fecha").value = "todo";
  ponerTipo("");
  if (pintar) { aplicar(); $("q").focus(); }
}

function ponerTipo(t) {
  tipoFiltro = t;
  for (const x of $("tipos").querySelectorAll(".seg")) x.setAttribute("aria-pressed", String(x.dataset.t === t));
}

$("q").addEventListener("input", aplicar);
$("q").addEventListener("keydown", (e) => { if (e.key === "Escape" && $("q").value) { $("q").value = ""; aplicar(); } });
for (const id of ["f-pais", "f-estado", "f-fecha"]) $(id).addEventListener("change", aplicar);
for (const b of $("tipos").querySelectorAll(".seg")) b.addEventListener("click", () => { ponerTipo(b.dataset.t); aplicar(); });
$("b-limpiar").addEventListener("click", () => limpiarFiltros());
$("b-mas").addEventListener("click", () => { limite += PASO; pintarTabla(); });

function ver(id, enfocar = true) {
  const r = registros.find((x) => x.id === id);
  if (!r) { if ($("ficha").open) $("ficha").close(); return; }
  elegido = id;
  for (const tr of $("filas").children) tr.setAttribute("aria-selected", String(+tr.dataset.id === id));
  const datos = [["Documento", r.documento], ["Cédula", r.documento === r.cedula ? "" : r.cedula], ["País", r.pais],
    ["Nacionalidad", bonito(r.nacionalidad)], ["Nacimiento", r.nacimiento], ["Vencimiento", r.vencimiento], ["Sexo", r.sexo],
    ["SIM (ICCID)", r.iccid], ["Enviado", r.cuando ? `${diaTxt(r.cuando)}, ${fHora.format(r.cuando)}` : r.fecha], ["Desde", r.origen]]
    .filter(([, v]) => v);
  const mini = el("div", { class: "miniatura", "aria-busy": r.hay_pdf ? "true" : null },
    r.hay_pdf ? el("span", { class: "esq", "aria-hidden": "true" }) : vacio("pdf", "No hay PDF de este registro", "El bot se lo llevó antes de que el panel empezara a guardar copias. Desde ahora cada envío queda guardado aquí para descargarlo."));
  const avisos = [];
  if (r.dudosos) avisos.push(el("div", { class: "msg aviso" }, ico("alerta"), el("span", { text: `Datos dudosos sin corregir: ${r.dudosos.replaceAll("_", " ")}` })));
  if (r.corregidos) avisos.push(el("div", { class: "msg info" }, ico("check"), el("span", { text: `Corregido a mano: ${r.corregidos.replaceAll("_", " ")}` })));
  const botones = el("div", { class: "botones" });
  if (r.hay_pdf) {
    const bajar = el("button", { class: "btn primario", type: "button" }, ico("descarga"), "Descargar PDF completo");
    bajar.addEventListener("click", () => descargarPdf(r.id, r.pdf, bajar));
    const abrir = el("button", { class: "btn", type: "button" }, ico("pdf"), "Abrir");
    abrir.addEventListener("click", () => abrirPdf(r.id, abrir));
    botones.append(bajar, abrir);
    if (esEstePc) {
      const carpeta = el("button", { class: "btn", type: "button" }, ico("carpeta"), "Mostrar en la carpeta");
      carpeta.addEventListener("click", () => ocupado(carpeta, () => api("/mostrar", { id: r.id }).catch(fallo)));
      botones.append(carpeta);
    }
  }
  const nombre = r.vista || (r.tipo === "SIM" ? "SIM sin cliente" : "Sin nombre");
  $("detalle").replaceChildren(
    el("div", { class: "detalle-cab" }, avatar(r, true), el("div", {},
      el("span", { class: "ayuda", text: r.tipo }), el("h2", { id: "ficha-t", text: nombre }),
      el("div", { class: "chips" }, el("span", { class: `chip ${CHIP[r.estado] || ""}`, text: r.estado }))),
    el("button", { class: "cerrar", type: "button", "aria-label": "Cerrar la ficha", onclick: cerrarDetalle }, ico("cerrar"))),
    el("div", { class: "ficha-cuerpo" }, mini, el("div", { class: "ficha-datos" }, ...avisos,
      el("dl", { class: "datos" }, ...datos.map(([k, v]) => el("div", {}, el("dt", { text: k }), el("dd", { text: v })))),
      botones,
      r.pdf ? el("span", { class: "ayuda", style: "overflow-wrap: anywhere", text: r.pdf }) : null)));
  const ficha = $("ficha");
  if (!ficha.open) ficha.showModal();               // modal: Esc cierra, el resto de la página queda inerte
  if (enfocar) ficha.querySelector(".cerrar").focus();
  ficha.scrollTop = 0;
  if (r.hay_pdf) {
    api("/vista", { id: r.id }).then((v) => {
      if (elegido !== id) return;
      mini.removeAttribute("aria-busy");
      const imgs = v.imagenes || [v.imagen];
      mini.replaceChildren(el("div", { class: "paginas" }, ...imgs.map((src, i) => el("figure", {},
        el("img", { src, alt: `Página ${i + 1} de ${v.paginas} del PDF de ${nombre}` }),
        el("figcaption", { text: `Página ${i + 1} de ${v.paginas}` })))));
    }).catch((e) => {
      if (e instanceof SinSesion) return;
      mini.removeAttribute("aria-busy");
      mini.replaceChildren(vacio("alerta", "No se pudo mostrar el PDF", e.message));
    });
  }
}

function cerrarDetalle() { $("ficha").close(); }

// al cerrarse la ficha (botón, Esc o clic fuera) se desmarca la fila y el foco vuelve a ella
$("ficha").addEventListener("close", () => {
  const id = elegido;
  elegido = null;
  const tr = [...$("filas").children].find((x) => +x.dataset.id === id);
  if (tr) { tr.setAttribute("aria-selected", "false"); tr.focus(); }
});
$("ficha").addEventListener("click", (e) => { if (e.target === $("ficha")) cerrarDetalle(); });   // clic en el fondo oscuro

// descarga el PDF completo (documento y SIM) con el nombre con que se envió; el id va en el cuerpo, nunca en la dirección
function descargarPdf(id, nombreArchivo, boton) {
  return ocupado(boton, async () => {
    try {
      const url = URL.createObjectURL(await api("/descargar", { id }, "blob"));
      const a = el("a", { href: url, download: nombreArchivo || "registro.pdf" });
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      aviso("PDF descargado", "ok");
    } catch (e) {
      fallo(e);
    }
  });
}

function abrirPdf(id, boton) {
  const w = window.open("", "_blank");          // se abre ya; si no, el navegador lo bloquea
  return ocupado(boton, async () => {
    try {
      const url = URL.createObjectURL(await api("/pdf", { id }, "blob"));
      if (w) w.location = url; else location.href = url;
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (e) {
      if (w) w.close();
      fallo(e);
    }
  });
}

// ------------------------------------------------------------------ actividad

async function cargarEstado() {
  try { pintarEstado(await api("/actividad")); } catch (e) { if (!(e instanceof SinSesion)) pintarEstado(null); }
}

function pintarEstado(a) {
  if (!a) {
    $("estado-srv").replaceChildren(el("b", {}, el("span", { class: "punto mal" }), "Sin conexión"), el("span", { text: "No responde el servidor" }));
    return;
  }
  const ts = a.tailscale.estado === "conectado";
  const u = a.ultima;
  const cuando = u ? `${diaTxt(new Date(`${u.dia}T00:00`))} a las ${u.hora}` : "";
  $("estado-srv").replaceChildren(
    el("b", {}, el("span", { class: `punto ${ts ? "" : "mal"}` }), ts ? "Recibiendo envíos" : "Internet desconectado"),
    el("span", { text: u ? `Última foto: ${cuando.charAt(0).toLowerCase()}${cuando.slice(1)}` : "Aún no ha llegado ninguna foto" }));
}

async function cargarActividad() {
  kpisCargando($("act-cifras"), 5);
  let a;
  try { a = await api("/actividad"); } catch (e) {
    if (e instanceof SinSesion) return;
    $("act-cifras").replaceChildren(el("div", { class: "msg mal", style: "grid-column: 1 / -1" }, ico("alerta"),
      el("span", { text: `No se pudo cargar la actividad: ${e.message}` })));
    return;
  }
  pintarEstado(a);
  const ts = a.tailscale.estado === "conectado";
  $("act-cifras").replaceChildren(
    kpi({ icono: "servidor", titulo: "Servidor", valor: "Encendido", color: "verde", nota: `Desde el ${a.servidor_desde}` }),
    kpi({ icono: "globo", titulo: "Envíos desde internet", valor: ts ? "Funcionan" : "No llegan", color: ts ? "verde" : "rojo",
      nota: ts ? "Tailscale conectado" : `Tailscale: ${a.tailscale.estado}` }),
    kpi({ icono: "camara", titulo: "Fotos hoy", valor: fNum.format(a.fotos_hoy) }),
    kpi({ icono: "alerta", titulo: "Repetidas hoy", valor: fNum.format(a.repetir_hoy), color: a.repetir_hoy ? "ambar" : "verde",
      nota: a.fotos_hoy ? `${Math.round(100 * a.repetir_hoy / a.fotos_hoy)} % de las fotos` : "" }),
    kpi({ icono: "envio", titulo: "Envíos hoy", valor: fNum.format(a.envios_hoy), color: "morado" }));

  $("mot-sub").textContent = a.repetidas_7_dias
    ? `${fNum.format(a.repetidas_7_dias)} ${a.repetidas_7_dias === 1 ? "foto repetida" : "fotos repetidas"} en los últimos 7 días`
    : "Últimos 7 días";
  const total = a.motivos.reduce((s, m) => s + m.veces, 0) || 1;
  const max = Math.max(1, ...a.motivos.map((m) => m.veces));
  $("motivos").replaceChildren(...(a.motivos.length ? a.motivos.map((m) => el("li", {},
    el("div", {}, el("span", { text: m.motivo }), el("b", { text: `${m.veces} · ${Math.round(100 * m.veces / total)} %` })),
    el("div", { class: "pista", "aria-hidden": "true" }, el("div", { style: `width: ${Math.round(100 * m.veces / max)}%` }))))
    : [el("li", {}, vacio("check", "Ninguna foto repetida", "Las fotos de los últimos 7 días salieron bien a la primera."))]));

  $("aprendido").replaceChildren(...(a.aprendido.length ? a.aprendido.map((d) => el("tr", {},
    el("td", {}, el("div", { class: "cliente", style: "min-width: 150px" }, el("span", { class: "avatar av0", "aria-hidden": "true" }, ico(d.documento.startsWith("Pasaporte") ? "pasaporte" : d.documento === "SIM" ? "sim" : "logo")), el("b", { text: d.documento }))),
    el("td", { class: "num", text: fNum.format(d.envios) }),
    el("td", {}, d.bien == null ? "–" : el("div", { class: "progreso" },
      el("div", { class: `pista ${d.bien >= 90 ? "verde" : "ambar"}`, "aria-hidden": "true" }, el("div", { style: `width: ${d.bien}%` })),
      el("b", { class: "num", text: `${d.bien} %` }))),
    el("td", { text: d.mas_corregido ? d.mas_corregido.replaceAll("_", " ") : "–" }),
    el("td", {}, el("span", { class: `chip ${d.datos_aprendidos ? "bien" : ""}`,
      text: d.datos_aprendidos ? `${d.datos_aprendidos} aprendidos` : "Aprendiendo" }))))
    : [el("tr", {}, el("td", { colspan: "5" }, vacio("chispa", "Aún no ha aprendido nada", "Aprende de cada envío revisado.")))]));

  const NIVEL = { buena: ["Bien", "bien"], dudosa: ["Revisar", "dud"], repetir: ["Repetir", "mal"], error: ["Error", "mal"] };
  $("ultimas").replaceChildren(...(a.ultimas.length ? a.ultimas.map((f) => {
    const [txt, cls] = NIVEL[f.nivel] || [f.nivel || "–", ""];
    return el("tr", {},
      el("td", { class: "cuando" }, el("b", { text: diaTxt(new Date(`${f.dia}T00:00`)) }), el("small", { class: "num", text: f.hora })),
      el("td", { text: f.origen }), el("td", { text: f.documento }),
      el("td", {}, el("span", { class: `chip ${cls}`, text: txt })), el("td", { text: f.motivo || "–" }));
  }) : [el("tr", {}, el("td", { colspan: "5" }, vacio("camara", "Todavía no ha llegado ninguna foto", "")))]));
}

$("b-recargar-act").addEventListener("click", (e) => ocupado(e.currentTarget, cargarActividad));

// ------------------------------------------------------------------ ajustes

function interruptor(id, valor) { $(id).setAttribute("aria-checked", String(!!valor)); }

function opciones(sel, mapa, valor) {
  sel.replaceChildren(...Object.entries(mapa).map(([k, t]) => el("option", { value: k, text: t })));
  sel.value = valor;
}

function ejemploPdf() {
  const f = "2026-12-21_103015", tipo = "Pasaporte", nom = "MARIA_PEREZ", num = "P1234567";
  const nombre = { numero_nombre: [num, nom], nombre_fecha: [nom, f] }[$("a-nombre").value] || [f, tipo, nom, num];
  const sub = { mes: "2026-12\\", tipo: "Pasaporte\\" }[$("a-sub").value] || "";
  $("ejemplo-pdf").textContent = `${sub}${nombre.join("_")}.pdf`;
}

function pintarAjustes(c) {
  $("a-carpeta").value = c.carpeta;
  opciones($("a-nombre"), c.opciones.nombre_pdf, c.nombre_pdf);
  opciones($("a-sub"), c.opciones.subcarpetas, c.subcarpetas);
  ejemploPdf();
  const h = String(c.horas_fotos);
  if (![...$("a-horas").options].some((o) => o.value === h)) $("a-horas").append(el("option", { value: h, text: `A las ${h} horas` }));
  $("a-horas").value = h;
  interruptor("sw-clave", c.pedir_clave);
  interruptor("sw-internet", c.admin_internet);
  $("fila-clave").hidden = !c.pedir_clave;
  $("clave").textContent = c.clave.replace(/(\d{3})(\d{3})/, "$1 $2");
  $("enlace").textContent = c.enlace || "Sin conexión a internet (Tailscale apagado)";
  $("qr").hidden = !c.enlace;
  if (c.enlace) $("qr").src = `${API}/qr.png`;
  $("b-elegir").hidden = !c.es_este_pc;
  pintarPostgres(c.postgres);
}

function pintarPostgres(pg) {
  const [punto, titulo] = !pg.configurado ? ["gris", "No configurada"] : pg.ok === false ? ["mal", "Sin conexión"]
    : pg.ok ? ["", "Conectada"] : ["gris", "Sin comprobar todavía"];
  $("pg-titulo").replaceChildren(el("span", { class: `punto ${punto}` }), titulo);
  $("pg-estado").textContent = !pg.configurado ? "Los envíos solo se guardan en el Excel."
    : `${pg.donde}. ${pg.mensaje}${pg.registros != null ? ` ${fNum.format(pg.registros)} registros en la base.` : ""}${pg.cuando ? ` (${pg.cuando})` : ""}`;
  $("b-pg").hidden = !pg.configurado;
}

async function cargarAjustes() {
  try { pintarAjustes(await api("/ajustes")); } catch (e) { fallo(e); }
}

async function guardarAjuste(datos, ok) {
  try { pintarAjustes(await api("/ajustes", datos)); if (ok) aviso(ok); } catch (e) { fallo(e); }
}

$("a-nombre").addEventListener("change", ejemploPdf);
$("a-sub").addEventListener("change", ejemploPdf);

$("b-elegir").addEventListener("click", (e) => ocupado(e.currentTarget, async () => {
  mensaje("m-envios", "Se ha abierto una ventana en el PC para elegir la carpeta…", "info");
  try {
    const r = await api("/elegir", {});
    if (r.carpeta) { $("a-carpeta").value = r.carpeta; mensaje("m-envios", "Carpeta elegida. Pulsa «Guardar» para usarla.", "info"); }
    else mensaje("m-envios", "", "");
  } catch (err) { mensaje("m-envios", "", ""); fallo(err); }
}));

$("b-probar").addEventListener("click", (e) => ocupado(e.currentTarget, async () => {
  try {
    await api("/probar_carpeta", { carpeta: $("a-carpeta").value });
    mensaje("m-envios", "Carpeta comprobada: se puede escribir en ella.", "ok");
  } catch (err) { if (!(err instanceof SinSesion)) mensaje("m-envios", err.message, "mal"); }
}));

$("f-envios").addEventListener("submit", (ev) => {
  ev.preventDefault();
  ocupado($("b-guardar-envios"), async () => {
    try {
      pintarAjustes(await api("/ajustes", { carpeta: $("a-carpeta").value, nombre_pdf: $("a-nombre").value, subcarpetas: $("a-sub").value }));
      mensaje("m-envios", "Guardado. Los próximos envíos llegarán aquí.", "ok");
    } catch (err) {
      if (err instanceof SinSesion) return;
      mensaje("m-envios", err.message, "mal");
      $("a-carpeta").focus();
    }
  });
});

$("sw-clave").addEventListener("click", (e) => ocupado(e.currentTarget, () => {
  const on = $("sw-clave").getAttribute("aria-checked") !== "true";
  return guardarAjuste({ pedir_clave: on }, on ? "Ahora los teléfonos pedirán la clave." : "Los teléfonos ya no piden clave.");
}));

$("sw-internet").addEventListener("click", async (e) => {
  const b = e.currentTarget;
  const on = b.getAttribute("aria-checked") !== "true";
  if (on && !await confirmar({ titulo: "¿Abrir el panel a internet?", boton: "Sí, permitirlo",
    texto: "Cualquiera que tenga el enlace podrá intentar entrar. Usa una contraseña larga antes de activarlo." })) return;
  ocupado(b, () => guardarAjuste({ admin_internet: on }, on ? "El panel se puede abrir desde internet." : "El panel solo se abre desde la oficina."));
});

$("a-horas").addEventListener("change", () => guardarAjuste({ horas_fotos: +$("a-horas").value }, "Guardado."));

$("b-clave-nueva").addEventListener("click", async (e) => {
  const b = e.currentTarget;
  if (!await confirmar({ titulo: "¿Generar otra clave?", boton: "Generar otra", peligro: false,
    texto: "Los teléfonos que usan la clave actual tendrán que poner la nueva." })) return;
  ocupado(b, async () => { try { await api("/clave_nueva", {}); await cargarAjustes(); aviso("Clave nueva generada."); } catch (err) { fallo(err); } });
});

$("b-pg").addEventListener("click", (e) => ocupado(e.currentTarget, async () => {
  try { const pg = await api("/postgres", {}); pintarPostgres(pg); aviso(pg.ok ? "Base de datos al día." : pg.mensaje, pg.ok ? "ok" : "mal"); }
  catch (err) { fallo(err); }
}));

$("b-copiar").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("enlace").textContent); aviso("Enlace copiado."); }
  catch { aviso("No se pudo copiar: selecciona el enlace y cópialo a mano.", "mal"); }
});

$("b-imprimir").addEventListener("click", () => {
  if ($("qr").hidden) return aviso("No hay enlace de internet para el QR.", "mal");
  const w = window.open("", "_blank");
  if (!w) return aviso("El navegador ha bloqueado la ventana.", "mal");
  const d = w.document;
  d.title = "QR de la app";
  const img = d.createElement("img");
  img.style.cssText = "width: 10cm; display: block; margin: 2cm auto 0";
  const p = d.createElement("p");
  p.style.cssText = "text-align: center; font: 16px system-ui";
  p.textContent = $("enlace").textContent;
  img.onload = () => w.print();
  img.src = $("qr").src;
  d.body.append(img, p);
});

$("f-pass").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const nueva = $("p-nueva").value;
  if (!$("p-actual").value) { mensaje("m-pass", "Escribe la contraseña actual.", "mal"); return $("p-actual").focus(); }
  if (nueva.length < 8) { mensaje("m-pass", "La contraseña nueva tiene que tener al menos 8 caracteres.", "mal"); return $("p-nueva").focus(); }
  if (nueva !== $("p-repite").value) { mensaje("m-pass", "Las dos contraseñas nuevas no coinciden.", "mal"); return $("p-repite").focus(); }
  ocupado($("b-pass"), async () => {
    try {
      await api("/contrasena", { actual: $("p-actual").value, nueva });
      $("f-pass").reset();
      mensaje("m-pass", "Contraseña cambiada. Las demás sesiones abiertas se han cerrado.", "ok");
    } catch (err) {
      if (err instanceof SinSesion) return;
      mensaje("m-pass", err.message, "mal");
      $("p-actual").focus();
    }
  });
});

$("b-olvidar").addEventListener("click", async (e) => {
  const b = e.currentTarget;
  if (!await confirmar({ titulo: "¿Olvidar todo lo aprendido?", boton: "Sí, olvidar",
    texto: "El programa vuelve a leer como el primer día. Los registros y los PDF no se tocan. No se puede deshacer." })) return;
  ocupado(b, async () => { try { await api("/olvidar", {}); aviso("Hecho: ha olvidado lo aprendido."); } catch (err) { fallo(err); } });
});

// ------------------------------------------------------------------ arranque

setInterval(() => { if (!$("v-panel").hidden && document.visibilityState === "visible") cargarEstado(); }, 60000);
abrirPanel().catch((e) => {
  if (e instanceof SinSesion) return;
  $("v-acceso").hidden = false;
  if (/oficina/.test(e.message)) {          // desde internet y no permitido
    $("f-entrar").replaceChildren(el("h1", { text: "Panel del administrador" }), el("div", { class: "msg mal" }, ico("alerta"), el("span", { text: e.message })));
  } else mostrarAcceso();
});
