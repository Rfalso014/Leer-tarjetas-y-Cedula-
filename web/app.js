"use strict";

/* ============================================================
   Registro de clientes — app del móvil
   Flujo: 1) foto del documento (cédula o pasaporte) → revisar datos
          2) foto de la tarjeta SIM → revisar datos
          3) guardar: el PC crea el PDF con todo
   ============================================================ */

const $ = (s) => document.querySelector(s);

const estado = {
  clave: localStorage.getItem("clave") || "",
  dentro: false,         // ya entró (con clave, o sin ella si el PC no la pide)
  sinClave: false,       // el PC no pide clave
  esEstePC: false,
  tipo: "cedula",        // documento del cliente: cedula | pasaporte
  paso: "documento",     // qué se está fotografiando: documento | sim
  lado: "frente",        // frente | reverso | pagina | sim
  ficha: "",             // registro en curso en el servidor
  doc: null,             // { ultimo, combinado, imagenes: {lado: miniatura}, valores }
  sim: null,             // { ultimo, imagen, valores }
  historial: [],
};

const ETIQUETAS = {
  numero_cedula: "Número de cédula", numero_documento: "Número de documento", nombres: "Nombres",
  apellidos: "Apellidos", nombre_completo: "Nombre completo", nacionalidad: "Nacionalidad",
  fecha_nacimiento: "Fecha de nacimiento", lugar_nacimiento: "Lugar de nacimiento", sexo: "Sexo",
  estado_civil: "Estado civil", ocupacion: "Ocupación", sangre: "Tipo de sangre",
  fecha_vencimiento: "Fecha de vencimiento", fecha_expedicion: "Fecha de expedición",
  pais_emisor: "País emisor", autoridad: "Autoridad",
  iccid: "ICCID (número de la SIM)", pin: "PIN", puk: "PUK",
};

const CAMPOS_POR_TIPO = {
  cedula_nueva: ["numero_cedula", "nombres", "apellidos", "nacionalidad", "fecha_nacimiento", "lugar_nacimiento",
    "sexo", "estado_civil", "ocupacion", "sangre", "fecha_vencimiento"],
  cedula_antigua: ["numero_cedula", "nombre_completo", "nombres", "apellidos", "nacionalidad", "fecha_nacimiento",
    "lugar_nacimiento", "sexo", "estado_civil", "ocupacion", "sangre", "fecha_vencimiento"],
  cedula_reverso: ["numero_cedula", "numero_documento", "nombres", "apellidos", "fecha_nacimiento", "sexo",
    "nacionalidad", "fecha_vencimiento"],
  pasaporte: ["numero_documento", "apellidos", "nombres", "nacionalidad", "fecha_nacimiento", "lugar_nacimiento",
    "sexo", "fecha_expedicion", "fecha_vencimiento", "pais_emisor", "autoridad", "numero_cedula"],
  desconocido: ["numero_documento", "nombres", "apellidos", "fecha_nacimiento"],
};
const CAMPOS_SIM = ["iccid", "pin", "puk"];

const NOMBRE_LADO = { frente: "frente", reverso: "reverso", pagina: "página de datos", sim: "SIM" };
const TITULO_TIPO = { cedula: "Cédula", pasaporte: "Pasaporte" };

/* ---------------- utilidades ---------------- */

const VISTAS_RAIZ = new Set(["v-inicio", "v-entrar"]);

/** Enseña una vista. dir: "entra" (avanzar) o "vuelve" (retroceder), para la animación. */
function mostrar(id, { apilar = true, dir = "entra" } = {}) {
  document.querySelectorAll(".vista").forEach((v) => {
    const ver = v.id === id;
    if (ver && v.hidden) {
      v.classList.remove("entra", "vuelve");
      void v.offsetWidth;
      if (!v.classList.contains("camara")) v.classList.add(dir);
    }
    v.hidden = !ver;
  });
  window.scrollTo(0, 0);
  if (apilar && !VISTAS_RAIZ.has(id)) history.pushState({ v: id }, "");
}

let temporizadorToast = 0;
function toast(texto, ms = 3200) {
  const t = $("#toast");
  t.textContent = texto;
  t.classList.add("ver");
  clearTimeout(temporizadorToast);
  temporizadorToast = setTimeout(() => t.classList.remove("ver"), ms);
}

async function api(ruta, opciones = {}) {
  let r;
  try {
    r = await fetch(ruta, { ...opciones, headers: { ...(opciones.headers || {}), "X-Clave": estado.clave } });
  } catch {
    // (casi siempre es que el PC de la oficina está apagado o en reposo: los datos siguen en pantalla)
    throw new Error("No hay conexión con el PC de la oficina (puede estar apagado o en reposo). "
      + "No se ha enviado nada: vuelve a intentarlo en un momento.");
  }
  if (r.headers.get("content-type") === "application/pdf" && r.ok) return r.blob();
  let datos = null;
  try { datos = await r.json(); } catch { /* sin cuerpo */ }
  if (r.status === 401 && ruta !== "/api/entrar") { salir(); throw new Error("La clave de acceso ya no es válida."); }
  if (!r.ok) throw new Error((datos && datos.error) || `Error ${r.status}`);
  return datos;
}

const apiJSON = (ruta, cuerpo) => api(ruta, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cuerpo || {}),
});

function escapar(t) {
  return String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function aISO(texto) {
  const m = String(texto).trim().match(/^(\d{1,2})[\/\-.](\d{1,2})[\/\-.](\d{4})$/);
  if (!m) return String(texto).trim();
  return `${m[3]}-${m[2].padStart(2, "0")}-${m[1].padStart(2, "0")}`;
}

/* ---- fechas escritas a mano: siempre DD/MM/AAAA ---- */

const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
  "octubre", "noviembre", "diciembre"];

// Lo que se escribe se queda solo en números y se le ponen las barras solas: 08112001 → 08/11/2001
function mascaraFecha(texto) {
  const d = String(texto).replace(/\D/g, "").slice(0, 8);
  if (d.length <= 2) return d;
  if (d.length <= 4) return `${d.slice(0, 2)}/${d.slice(2)}`;
  return `${d.slice(0, 2)}/${d.slice(2, 4)}/${d.slice(4)}`;
}

// { ok, texto }: «8 de noviembre de 2001», o por qué no vale
function explicarFecha(valor) {
  const v = String(valor).trim();
  if (!v) return { ok: true, texto: "" };
  const m = v.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
  if (!m) return { ok: false, texto: "Escribe día, mes y año: DD/MM/AAAA (por ejemplo 08/11/2001)." };
  const [dia, mes, anio] = [+m[1], +m[2], +m[3]];
  if (mes < 1 || mes > 12) return { ok: false, texto: `El mes ${m[2]} no existe: el mes va en medio y es del 01 al 12.` };
  const f = new Date(anio, mes - 1, dia);
  if (dia < 1 || f.getDate() !== dia) return { ok: false, texto: `${MESES[mes - 1][0].toUpperCase() + MESES[mes - 1].slice(1)} no tiene día ${m[1]}.` };
  if (anio < 1900 || anio > 2100) return { ok: false, texto: `Revisa el año: ${anio}.` };
  return { ok: true, texto: `${dia} de ${MESES[mes - 1]} de ${anio}` };
}

function pintarFecha(input) {
  const div = input.closest(".campo");
  let linea = div.querySelector(".fecha-texto");
  if (!linea) {
    linea = document.createElement("div");
    linea.className = "fecha-texto";
    input.after(linea);
  }
  const { ok, texto } = explicarFecha(input.value);
  linea.textContent = texto;
  linea.hidden = !texto;
  linea.classList.toggle("mal", !ok);
  div.classList.toggle("fecha-mal", !ok);
  return ok;
}

function luhn(n) {
  let s = 0;
  for (let i = 0; i < n.length; i++) {
    let d = +n[n.length - 1 - i];
    if (i % 2) { d *= 2; if (d > 9) d -= 9; }
    s += d;
  }
  return s % 10 === 0;
}

function vibrar(patron) { try { navigator.vibrate && navigator.vibrate(patron); } catch { /* no hay */ } }

let audio = null;
function pitido() {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    const o = audio.createOscillator(), g = audio.createGain();
    o.frequency.value = 1320; o.type = "sine";
    g.gain.setValueAtTime(0.0001, audio.currentTime);
    g.gain.exponentialRampToValueAtTime(0.18, audio.currentTime + 0.01);
    g.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + 0.12);
    o.connect(g).connect(audio.destination);
    o.start(); o.stop(audio.currentTime + 0.13);
  } catch { /* sin sonido */ }
}

/* ---------------- entrar ---------------- */

async function entrar(clave) {
  estado.clave = clave;
  try {
    await api("/api/entrar", { method: "POST" });
    localStorage.setItem("clave", clave);
    estado.dentro = true;
    irInicio();
    guiaPrimeraVez();
  } catch (e) {
    localStorage.removeItem("clave");
    mostrar("v-entrar", { apilar: false });
    const err = $("#entrar-error");
    err.textContent = /401|incorrecta/.test(e.message) ? "Clave incorrecta." : e.message;
    err.hidden = false;
  }
}

function salir() {
  localStorage.removeItem("clave");
  estado.clave = "";
  estado.dentro = false;
  cerrarCamara();
  $("#clave").value = "";
  mostrar("v-entrar", { apilar: false });
}

$("#f-entrar").addEventListener("submit", (ev) => {
  ev.preventDefault();
  $("#entrar-error").hidden = true;
  entrar($("#clave").value.trim());
});

/* ---------------- inicio ---------------- */

function reiniciar() {
  estado.ficha = ""; estado.doc = null; estado.sim = null; estado.paso = "documento";
  borrarRastro();
}

// Al enviar o descartar no queda nada del cliente en el teléfono: ni datos, ni fotos, ni la vista previa.
function borrarRastro() {
  for (const sel of ["#f-datos", "#res-imagenes", "#res-mensajes", "#res-lados", "#res-estado", "#previa-datos", "#previa-pdf"]) {
    $(sel).innerHTML = "";
  }
  const img = $("#proc-img");
  if (img.getAttribute("src")) { URL.revokeObjectURL(img.src); img.removeAttribute("src"); }
  estado.envio = null; estado.historial = [];
}

async function irInicio(dir = "vuelve") {
  cerrarCamara();
  mostrar("v-inicio", { apilar: false, dir });
  try {
    const cfg = await api("/api/config");
    estado.esEstePC = cfg.es_este_pc;
    estado.hayDestino = !!cfg.carpeta;
    // sin dirección de envío: en el PC se ofrece ponerla; en el teléfono solo se avisa (se pone en el PC)
    $("#aviso-carpeta").hidden = !!cfg.carpeta;
    $("#aviso-carpeta-texto").textContent = cfg.es_este_pc
      ? "Todavía no hay dirección de envío: dónde llegan los registros que se envían desde los teléfonos."
      : "Todavía no se pueden enviar registros: falta poner la dirección de envío en el PC.";
    $("#b-ir-ajustes").hidden = !cfg.es_este_pc;
    $("#carpeta").value = cfg.carpeta || "";
  } catch (e) { toast(e.message); }
  // los registros enviados solo se ven en el PC; el teléfono no guarda ni muestra nada de clientes anteriores
  $("#bloque-historial").hidden = !estado.esEstePC;
  if (estado.esEstePC) cargarHistorial(); else $("#historial").innerHTML = "";
}

const ICONO_PDF = '<svg viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></svg>';

async function cargarHistorial() {
  const ul = $("#historial");
  try {
    const filas = await api("/api/registros");
    estado.historial = filas;
    if (!filas.length) { ul.innerHTML = '<li class="vacio">Todavía no se ha enviado nada.</li>'; return; }
    ul.innerHTML = filas.map((f, i) => {
      const nombre = f.nombre_completo || [f.nombres, f.apellidos].filter(Boolean).join(" ") || "(sin nombre)";
      const num = f.numero_cedula || f.numero_documento || "";
      return `<li ${f.pdf ? `data-pdf="${i}"` : ""}><span class="ico">${ICONO_PDF}</span><div><b>${escapar(nombre)}</b>` +
        `<small>${escapar(num || f.tipo)} · ${escapar(f.fecha_registro)}</small></div></li>`;
    }).join("");
  } catch { ul.innerHTML = '<li class="vacio">No se pudo cargar el historial.</li>'; }
}

$("#historial").addEventListener("click", (ev) => {
  const li = ev.target.closest("li[data-pdf]");
  if (li) abrirPdf(estado.historial[+li.dataset.pdf].pdf);
});

document.querySelectorAll(".opcion").forEach((b) => b.addEventListener("click", () => {
  reiniciar();
  estado.tipo = b.dataset.tipo;
  estado.lado = estado.tipo === "pasaporte" ? "pagina" : "frente";
  abrirCamara();
}));

$("#archivo").addEventListener("change", (ev) => {
  const f = ev.target.files && ev.target.files[0];
  ev.target.value = "";
  if (f) { cerrarCamara(); enviar(f, null); }
});

$("#b-ajustes").addEventListener("click", irAjustes);
$("#b-ir-ajustes").addEventListener("click", irAjustes);

/* ---------------- cámara ---------------- */

const video = $("#video");
const marco = $("#marco");
const POR_DISPARAR = 6;          // cuadros seguidos en posición perfecta antes de la foto automática (~0,8 s)
const cam = {
  stream: null, track: null, captura: null, timer: 0, ocupado: false, linterna: false,
  buenos: 0, malos: 0, ok: false, maxNitidez: 0, previo: null, sinDocDesde: 0,
  detector: null, detectando: false, ultimaDeteccion: 0, iccid: "", iccidVisto: 0,
};
const lienzo = document.createElement("canvas");
const ctx = lienzo.getContext("2d", { willReadFrequently: true });
const lienzoFino = document.createElement("canvas");
const ctxFino = lienzoFino.getContext("2d", { willReadFrequently: true });
// Nitidez «fina»: detalle (segunda derivada) en la dirección más pobre, con el documento a 1000 px de ancho.
// Medido con fotos reales y simuladas: la foto borrosa que no se pudo leer daba 16; una nítida, más de 120.
const FINA_OK = 70;        // a partir de aquí se da por enfocada
const FINA_MINIMA = 45;    // si el teléfono no da más de sí, se acepta tras esperar
const FINA_RECHAZO = 35;   // por debajo, la foto no se envía: no se podría leer

function esPasaporte() { return estado.paso === "documento" && estado.tipo === "pasaporte"; }
// las líneas <<< tienen que ocupar al menos esta parte del ancho del marco: más pequeñas, con un
// teléfono de poca resolución, las letras salen de pocos píxeles y no se leen bien
const MRZ_ANCHO_MIN = 0.66;

function proporcion() {
  if (estado.paso === "sim") return 0.75;              // el carné de la SIM, en vertical
  return estado.tipo === "pasaporte" ? 125 / 88 : 85.6 / 54;
}

function colocarMarco() {
  const r = proporcion();
  const W = window.innerWidth, H = window.innerHeight;
  let w, h;
  if (H >= W) { w = Math.min(W * (r < 1 ? 0.72 : 0.9), H * (r < 1 ? 0.42 : 0.5) * r); h = w / r; }
  else { h = H * 0.62; w = h * r; if (w > W * 0.72) { w = W * 0.72; h = w / r; } }
  // Que el documento no ocupe demasiado de la imagen: si hay que acercar mucho el teléfono (menos de
  // ~15 cm) la cámara no puede enfocar y la foto sale borrosa aunque se vea bien en pantalla.
  const vw = video.videoWidth, vh = video.videoHeight;
  if (vw && vh) {
    const anchoVideo = Math.max(W, H * vw / vh);      // el vídeo se ve con object-fit: cover
    // con vídeo de poca resolución y sin foto a resolución completa (iPhone) hay que acercar algo más
    const pocaRes = Math.min(vw, vh) < 1500 && !("ImageCapture" in window);
    const parte = estado.paso === "sim" ? 0.55 : estado.tipo === "pasaporte" ? 0.78 : pocaRes ? 0.72 : 0.62;
    if (w > anchoVideo * parte) { w = anchoVideo * parte; h = w / r; }
  }
  marco.style.width = `${Math.round(w)}px`;
  marco.style.height = `${Math.round(h)}px`;
  marco.style.top = r < 1 && H >= W ? "43%" : "";
  // dónde va la MRZ (pasaporte: 2 líneas abajo; reverso de la cédula: 3 líneas abajo)
  let z = marco.querySelector(".zona-mrz");
  const conMRZ = estado.paso === "documento" && (estado.tipo === "pasaporte" || estado.lado === "reverso");
  if (conMRZ && !z) { z = document.createElement("div"); z.className = "zona-mrz"; marco.appendChild(z); }
  if (z) { z.hidden = !conMRZ; z.style.height = estado.tipo === "pasaporte" ? "20%" : "34%"; }
}
window.addEventListener("resize", () => { if (!$("#v-camara").hidden) colocarMarco(); });
video.addEventListener("resize", () => { if (!$("#v-camara").hidden) colocarMarco(); });

function consejo() {
  if (estado.paso === "sim") return "Pon el carné de la SIM dentro del marco: que se lean el PIN, el PUK y el número.";
  if (estado.tipo === "pasaporte") return "Abre el pasaporte en la página de la foto y ponla dentro del marco.";
  if (estado.lado === "reverso") return "Dale la vuelta a la cédula. Que se vean enteras las líneas de abajo.";
  return "Pon la cédula sobre una superficie oscura y lisa, dentro del marco.";
}

async function prepararDetector() {
  if (cam.detector !== null || !("BarcodeDetector" in window)) return;
  try {
    const soportados = await window.BarcodeDetector.getSupportedFormats();
    const quiero = ["code_128", "code_39", "code_93", "codabar", "ean_13", "itf", "qr_code", "data_matrix", "pdf417"];
    const formatos = soportados.filter((f) => quiero.includes(f));
    cam.detector = formatos.length ? new window.BarcodeDetector({ formats: formatos }) : false;
  } catch { cam.detector = false; }
}

async function abrirCamara() {
  mostrar("v-camara");
  const esSim = estado.paso === "sim";
  $("#cam-paso").textContent = esSim ? "Paso 2 de 2" : "Paso 1 de 2";
  $("#cam-titulo").textContent = esSim ? "Tarjeta SIM" : `${TITULO_TIPO[estado.tipo]} · ${NOMBRE_LADO[estado.lado]}`;
  $("#cam-consejo").textContent = consejo();
  $("#c-codigo").hidden = !esSim;
  colocarMarco();
  ponerMensaje("Iniciando cámara…", "");
  $("#auto").checked = localStorage.getItem("auto") !== "no";
  Object.assign(cam, { ocupado: false, buenos: 0, malos: 0, ok: false, maxFina: 0, previo: null, encuadreAntes: false,
    encuadreDesde: 0, ultimoEnfoque: 0, borrosas: 0, sinDocDesde: performance.now(), iccid: "", iccidVisto: 0,
    mrz: null, vueltas: 0 });
  pintarEstadoCamara(null);
  if (esSim) prepararDetector();
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    ponerMensaje(location.protocol === "https:" || location.hostname === "localhost"
      ? "Este navegador no deja usar la cámara. Usa el botón de la galería."
      : "La cámara solo funciona con https://. Usa el botón de la galería.", "mal");
    return;
  }
  try {
    cam.stream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: { facingMode: { ideal: "environment" }, width: { ideal: 3840 }, height: { ideal: 2160 } },
    });
  } catch (e) {
    ponerMensaje(e && e.name === "NotAllowedError"
      ? "No hay permiso para la cámara. Actívalo en los ajustes del navegador."
      : "No se pudo abrir la cámara. Usa el botón de la galería.", "mal");
    return;
  }
  if ($("#v-camara").hidden) { cerrarCamara(); return; }   // la persona ya se fue
  video.srcObject = cam.stream;
  try { await video.play(); } catch { /* autoplay */ }
  cam.track = cam.stream.getVideoTracks()[0];
  const caps = (cam.track.getCapabilities && cam.track.getCapabilities()) || {};
  $("#b-linterna").hidden = !caps.torch;
  cam.caps = caps;
  if (caps.focusMode && caps.focusMode.includes("continuous")) {
    cam.track.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(() => {});
  }
  cam.captura = null;
  if ("ImageCapture" in window) { try { cam.captura = new ImageCapture(cam.track); } catch { cam.captura = null; } }
  colocarMarco();   // ya se sabe el tamaño del vídeo
  bucle();
}

function cerrarCamara() {
  clearTimeout(cam.timer);
  if (cam.stream) cam.stream.getTracks().forEach((t) => t.stop());
  cam.stream = null; cam.track = null; cam.captura = null; cam.linterna = false;
  video.srcObject = null;
}

function ponerMensaje(texto, clase) {
  const m = $("#cam-mensaje");
  if (m.textContent !== texto) m.textContent = texto;
  m.className = "cam-mensaje " + (clase || "");
}

function chip(id, ok) {
  const c = $(id);
  c.classList.toggle("ok", ok === true);
  c.classList.toggle("mal", ok === false);
}

/** El marco, en píxeles del vídeo (el vídeo se ve con object-fit: cover). */
function regionVideo() {
  const vw = video.videoWidth, vh = video.videoHeight;
  if (!vw || !vh) return null;
  const rv = video.getBoundingClientRect();
  const rm = marco.getBoundingClientRect();
  const s = Math.max(rv.width / vw, rv.height / vh);
  const ox = rv.left + (rv.width - vw * s) / 2;
  const oy = rv.top + (rv.height - vh * s) / 2;
  return { x: (rm.left - ox) / s, y: (rm.top - oy) / s, w: rm.width / s, h: rm.height / s, vw, vh };
}

/** Nitidez de la zona de texto del documento, a resolución real (no la del análisis rápido, que a 240 px
 *  no distingue una foto enfocada de una desenfocada). `fuente`: el vídeo o una foto; `r`: el marco en ella. */
function nitidezFina(fuente, r, entera = false) {
  const esSim = estado.paso === "sim";
  // `entera`: r ya es la zona a medir (las líneas <<< del pasaporte)
  const zx = entera ? 0 : esSim ? 0.1 : 0.3, zy = entera ? 0 : esSim ? 0.1 : 0.15;
  const zw = entera ? 1 : esSim ? 0.8 : 0.65, zh = entera ? 1 : esSim ? 0.8 : 0.75;
  const f = Math.min(1000 / r.w, 2);
  const W = Math.max(16, Math.round(r.w * zw * f)), H = Math.max(16, Math.round(r.h * zh * f));
  lienzoFino.width = W; lienzoFino.height = H;
  ctxFino.imageSmoothingEnabled = true;
  ctxFino.imageSmoothingQuality = "high";
  try { ctxFino.drawImage(fuente, r.x + r.w * zx, r.y + r.h * zy, r.w * zw, r.h * zh, 0, 0, W, H); } catch { return 0; }
  const d = ctxFino.getImageData(0, 0, W, H).data;
  const g = new Float32Array(W * H);
  for (let i = 0, p = 0; i < W * H; i++, p += 4) g[i] = 0.299 * d[p] + 0.587 * d[p + 1] + 0.114 * d[p + 2];
  // segunda derivada en 4 direcciones (horizontal, vertical y las dos diagonales): una foto movida pierde
  // el detalle en la dirección del movimiento, así que cuenta la dirección más pobre
  const s1 = [0, 0, 0, 0], s2 = [0, 0, 0, 0];
  let n = 0;
  for (let y = 1; y < H - 1; y++) {
    for (let x = 1, i = y * W + 1; x < W - 1; x++, i++) {
      const c2 = 2 * g[i];
      const v0 = g[i - 1] - c2 + g[i + 1], v1 = g[i - W] - c2 + g[i + W];
      const v2 = (g[i - W - 1] - c2 + g[i + W + 1]) * 0.7071, v3 = (g[i - W + 1] - c2 + g[i + W - 1]) * 0.7071;
      s1[0] += v0; s2[0] += v0 * v0; s1[1] += v1; s2[1] += v1 * v1;
      s1[2] += v2; s2[2] += v2 * v2; s1[3] += v3; s2[3] += v3 * v3;
      n++;
    }
  }
  if (!n) return { fina: 0, reparto: 1 };
  const varianzas = s1.map((s, k) => s2[k] / n - (s / n) ** 2);
  const menor = Math.min(...varianzas), mayor = Math.max(...varianzas);
  return { fina: 4 * menor, reparto: mayor > 0 ? menor / mayor : 1 };
}
// reparto = detalle en la dirección más pobre / en la más rica. Fotos reales nítidas: 0,5-0,8; movidas: < 0,3
const REPARTO_MOVIDA = 0.3;

/** Puntuación para comparar cuadros: una foto movida vale mucho menos aunque tenga detalle en otra dirección. */
/** ¿Movida? Poco detalle en una dirección… salvo que incluso esa dirección tenga mucho detalle: entonces el
 *  desequilibrio viene del dibujo (las franjas de una pantalla, un fondo rayado), no del pulso. */
function esMovida(m, umbral = REPARTO_MOVIDA) { return m.reparto < umbral && m.fina < FINA_OK * 3; }
function calidadCuadro(m) { return esMovida(m) ? m.fina * m.reparto : m.fina; }

/* ---------------- las 2 líneas <<< del pasaporte, en vivo ----------------
 * Con el pasaporte abierto los bordes no sirven (el de arriba es el pliegue, a menudo se sujeta con la
 * mano y el holograma hace reflejos). Lo que importa para leerlo son las 2 líneas de abajo: son los dos
 * renglones de texto más anchos de la página y van seguidos. Se buscan en la mitad de abajo del marco
 * (y un poco por fuera, para saber si se salen). Sirve con cualquier resolución: se mide a 480 px. */
const lienzoMRZ = document.createElement("canvas");
const ctxMRZ = lienzoMRZ.getContext("2d", { willReadFrequently: true });

function buscarMRZ(fuente, r, anchoFuente, altoFuente) {
  // zona: de 0,35 del alto del marco hasta bastante por debajo (si el pasaporte se ve más grande que el
  // marco, sus líneas quedan debajo: hay que verlas para decir «aléjate» y no confundirlas con otro
  // renglón), y un 12 % más ancha por cada lado
  const sx0 = Math.max(0, r.x - r.w * 0.12), sx1 = Math.min(anchoFuente, r.x + r.w * 1.12);
  const sy0 = Math.max(0, r.y + r.h * 0.35), sy1 = Math.min(altoFuente, r.y + r.h * 1.4);
  if (sx1 - sx0 < 50 || sy1 - sy0 < 20) return null;
  const W = 480, H = Math.max(40, Math.round(W * (sy1 - sy0) / (sx1 - sx0)));
  lienzoMRZ.width = W; lienzoMRZ.height = H;
  try { ctxMRZ.drawImage(fuente, sx0, sy0, sx1 - sx0, sy1 - sy0, 0, 0, W, H); } catch { return null; }
  const d = ctxMRZ.getImageData(0, 0, W, H).data;
  const g = new Float32Array(W * H);
  for (let i = 0, p = 0; i < W * H; i++, p += 4) g[i] = 0.299 * d[p] + 0.587 * d[p + 1] + 0.114 * d[p + 2];
  // bordes verticales de las letras (salto de luz de izquierda a derecha)
  const dx = new Float32Array(W * H);
  const hist = new Uint32Array(256);
  for (let y = 0; y < H; y++) {
    for (let x = 0, i = y * W; x < W - 1; x++, i++) {
      const v = Math.abs(g[i + 1] - g[i]);
      dx[i] = v; hist[Math.min(255, v | 0)]++;
    }
  }
  let acum = 0, p98 = 255;
  for (let v = 0; v < 256; v++) { acum += hist[v]; if (acum >= 0.98 * W * H) { p98 = v; break; } }
  const T = Math.max(12, 0.35 * p98);
  const NB = 32, ancho = W / NB;
  // solo interesan los píxeles con salto de luz: se apuntan una vez y se reparten con cada inclinación
  let n = 0;
  for (let i = 0; i < W * H; i++) if (dx[i] > T) n++;
  const ex = new Uint16Array(n), ey = new Uint16Array(n);
  for (let i = 0, j = 0; i < W * H; i++) if (dx[i] > T) { ex[j] = i % W; ey[j] = (i / W) | 0; j++; }
  const marcoX0 = (r.x - sx0) / (sx1 - sx0) * W, marcoX1 = (r.x + r.w - sx0) / (sx1 - sx0) * W;
  const anchoMarco = marcoX1 - marcoX0;
  // el teléfono casi nunca está recto: se prueba la línea inclinada hasta ±9°, de grado en grado (con
  // 1° de error las 2 líneas ya se juntan), empezando por la inclinación de la vez anterior: la mano
  // cambia poco de un cuadro al siguiente
  let mejor = { encontrada: false }, mejorNota = -1;
  const probar = (grados) => {
    const m = mrzConInclinacion(ex, ey, W, H, NB, ancho, anchoMarco, Math.tan(grados * Math.PI / 180));
    if (m.encontrada && m.nota > mejorNota) { mejor = m; mejorNota = m.nota; mejor.grados = grados; }
  };
  const antes = Math.max(-9, Math.min(9, Math.round(cam.mrzGrados || 0)));
  const grados = [];
  for (let g = -9; g <= 9; g++) grados.push(g);
  grados.sort((a, b) => Math.abs(a - antes) - Math.abs(b - antes));
  for (const g of grados) {
    probar(g);
    if (mejorNota >= 0.85) break;                  // renglones enteros: no hace falta probar más
  }
  if (mejor.encontrada) {
    const g0 = mejor.grados;
    probar(g0 - 0.5); probar(g0 + 0.5);
    cam.mrzGrados = mejor.grados;
  }
  if (!mejor.encontrada) return mejor;
  const { x0, x1, y0, y1, margen } = mejor;
  // la primera casilla junto al borde puede quedar sin letras bastantes: hasta una casilla cuenta como «tocar»
  const borde = ancho * 1.2;
  const zy0 = Math.max(0, y0 - margen), zy1 = Math.min(H, y1 + margen);
  // límite de abajo: el marco y un 10 % (el servidor recorta el marco con un 12 % de margen)
  const limite = (r.y + r.h * 1.1 - sy0) / (sy1 - sy0) * H;
  return {
    encontrada: true,
    // ¿se sale por un lado (o por abajo) de lo que ve la cámara, o queda por debajo del marco?
    cortada: x0 <= borde || x1 >= W - borde || y1 >= H - 2,
    debajo: y1 > limite,
    ancho: (x1 - x0) / anchoMarco,                       // 1 = tan ancha como el marco
    izq: (x0 - marcoX0) / anchoMarco, der: (marcoX1 - x1) / anchoMarco,
    // la zona de la MRZ en la fuente, para medir allí la nitidez
    zona: {
      x: sx0 + x0 / W * (sx1 - sx0), w: (x1 - x0) / W * (sx1 - sx0),
      y: sy0 + zy0 / H * (sy1 - sy0), h: (zy1 - zy0) / H * (sy1 - sy0),
    },
  };
}

/** Busca el par de renglones de la MRZ suponiendo que están inclinados `pendiente` (dy/dx). */
function mrzConInclinacion(ex, ey, W, H, NB, ancho, anchoMarco, pendiente) {
  // renglón «inclinado» k: los píxeles con y - pendiente·x ≈ k
  const desvio = Math.round(pendiente * W);
  const base = Math.max(0, desvio);                 // para que el índice no sea negativo
  const R = H + Math.abs(desvio);
  const cuenta = new Uint16Array(R * NB);
  for (let j = 0; j < ex.length; j++) {
    const x = ex[j];
    const k = Math.round(ey[j] - pendiente * x) + base;
    if (k >= 0 && k < R) cuenta[k * NB + Math.min(NB - 1, (x / ancho) | 0)]++;
  }
  const filas = [];
  for (let y = 0; y < R; y++) {
    // tramos de casillas con letras (letras: varios saltos de luz por casilla; el borde de la hoja o
    // una raya suelta dan solo uno)
    const tramos = [];
    let ini = -1;
    for (let b = 0; b <= NB; b++) {
      const c = y * NB + b;
      // ¿la casilla cae dentro de la imagen? (el renglón inclinado puede salirse por arriba o por abajo)
      const yc = y - base + pendiente * (b + 0.5) * ancho;
      const lleno = b < NB && yc >= 0 && yc <= H - 1 && cuenta[c] / ancho > 0.12;
      if (lleno && ini < 0) ini = b;
      if (!lleno && ini >= 0) { tramos.push([ini, b - 1]); ini = -1; }
    }
    // se juntan los tramos separados por una sola casilla vacía (un espacio), pero solo si el de después
    // tiene al menos 2 casillas: el borde de la hoja junto al final de la línea no la alarga
    let mejorIni = -1, mejorFin = -1;
    for (let k = 0; k < tramos.length; k++) {
      let [a, b] = tramos[k];
      while (k + 1 < tramos.length && tramos[k + 1][0] - b === 2 && b - a >= 1 && tramos[k + 1][1] - tramos[k + 1][0] >= 1) b = tramos[++k][1];
      if (b - a > mejorFin - mejorIni) { mejorIni = a; mejorFin = b; }
    }
    const x0 = mejorIni * ancho, x1 = (mejorFin + 1) * ancho;
    filas.push(mejorIni >= 0 && x1 - x0 >= 0.45 * anchoMarco ? [x0, x1] : null);
  }
  // franjas de renglones seguidos (se perdona un renglón suelto)
  const franjas = [];
  let act = null, sueltos = 0;
  for (let y = 0; y <= R; y++) {
    const f = y < R ? filas[y] : null;
    if (f) {
      if (!act) act = { y0: y, y1: y, x0: f[0], x1: f[1], n: 0, xs0: [], xs1: [] };
      act.y1 = y; act.n++; act.xs0.push(f[0]); act.xs1.push(f[1]); sueltos = 0;
    } else if (act && (++sueltos > 1 || y === R)) {
      if (act.n >= 2) franjas.push(act);
      act = null; sueltos = 0;
    }
  }
  const mediana = (v) => { const s = [...v].sort((a, b) => a - b); return s[s.length >> 1]; };
  for (const f of franjas) { f.x0 = mediana(f.xs0); f.x1 = mediana(f.xs1); f.cy = (f.y0 + f.y1) / 2; f.alto = f.y1 - f.y0 + 1; }
  // la MRZ: el par de franjas más bajo, seguidas y del mismo ancho
  let par = null;
  for (let k = franjas.length - 1; k > 0 && !par; k--) {
    const a = franjas[k - 1], b = franjas[k];
    const alto = Math.max(a.alto, b.alto);
    // las dos líneas de la MRZ tienen la misma letra (una etiqueta y su dato, no)
    const igualLetra = Math.min(a.alto, b.alto) >= 0.6 * alto;
    // y entre las dos, un hueco de verdad (si no, son las dos mitades de un mismo renglón)
    const hueco = b.y0 - a.y1 - 1 >= Math.max(2, 0.4 * Math.min(a.alto, b.alto));
    const separadas = igualLetra && hueco && b.cy - a.cy >= 1.2 * alto && b.cy - a.cy <= 3.5 * alto;
    const igualAncho = Math.abs((a.x1 - a.x0) - (b.x1 - b.x0)) <= 0.12 * anchoMarco
      && Math.abs(a.x0 - b.x0) <= 0.1 * anchoMarco;
    if (separadas && igualAncho) par = [a, b];
  }
  if (!par) return { encontrada: false };
  const [a, b] = par;
  const x0 = Math.min(a.x0, b.x0), x1 = Math.max(a.x1, b.x1);
  // nota: lo llenas que salen las franjas (la inclinación buena da renglones enteros y gruesos)
  const nota = (a.n + b.n) / (a.alto + b.alto) * Math.min(1, (x1 - x0) / anchoMarco);
  // de vuelta a coordenadas de la imagen: el renglón inclinado k pasa por y = k - base + pendiente·x
  const bajo = Math.min(pendiente * x0, pendiente * x1), alto = Math.max(pendiente * x0, pendiente * x1);
  return { encontrada: true, nota, x0, x1, y0: a.y0 - base + bajo, y1: b.y1 - base + alto, margen: a.alto };
}

/** Pide al teléfono que vuelva a enfocar (donde el navegador lo permite). */
function reenfocar() {
  if (!cam.track || !cam.caps || !cam.caps.focusMode) return;
  cam.ultimoEnfoque = performance.now();
  const modos = cam.caps.focusMode;
  const avanzado = { pointsOfInterest: [{ x: 0.5, y: 0.45 }] };
  if (modos.includes("single-shot")) {
    cam.track.applyConstraints({ advanced: [{ ...avanzado, focusMode: "single-shot" }] })
      .catch(() => cam.track && cam.track.applyConstraints({ advanced: [{ focusMode: "single-shot" }] }))
      .then(() => setTimeout(() => cam.track && modos.includes("continuous")
        && cam.track.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(() => {}), 1200))
      .catch(() => {});
  }
}

/** Mide lo que hay dentro del marco: luz, reflejos, nitidez, dónde están los bordes y si se mueve. */
function analizar() {
  const r = regionVideo();
  if (!r) return null;
  const W = 240, H = Math.max(40, Math.round(W * r.h / r.w));
  lienzo.width = W; lienzo.height = H;
  ctx.drawImage(video, r.x, r.y, r.w, r.h, 0, 0, W, H);
  const d = ctx.getImageData(0, 0, W, H).data;
  const g = new Float32Array(W * H);
  const BX = 4, BY = 3;
  const quemados = new Float32Array(BX * BY);
  let suma = 0;
  for (let i = 0, p = 0; i < W * H; i++, p += 4) {
    const R = d[p], G = d[p + 1], B = d[p + 2];
    const y = 0.299 * R + 0.587 * G + 0.114 * B;
    g[i] = y; suma += y;
    if (R >= 250 && G >= 250 && B >= 250) {
      const bx = Math.min(BX - 1, Math.floor((i % W) / (W / BX)));
      const by = Math.min(BY - 1, Math.floor(Math.floor(i / W) / (H / BY)));
      quemados[by * BX + bx]++;
    }
  }
  const brillo = suma / (W * H);
  const porBloque = (W * H) / (BX * BY);
  let reflejo = 0;
  for (const q of quemados) reflejo = Math.max(reflejo, q / porBloque);

  // nitidez: varianza del laplaciano en el interior del marco
  const mx = Math.round(W * 0.1), my = Math.round(H * 0.12);
  let n = 0, s1 = 0, s2 = 0;
  for (let y = my; y < H - my; y++) {
    for (let x = mx; x < W - mx; x++) {
      const i = y * W + x;
      const l = 4 * g[i] - g[i - 1] - g[i + 1] - g[i - W] - g[i + W];
      s1 += l; s2 += l * l; n++;
    }
  }
  const nitidez = n ? s2 / n - (s1 / n) ** 2 : 0;

  // bordes del documento: un salto fuerte de luz, de lado a lado. «En su sitio» si está pegado al borde
  // del marco; «dentro» si está más hacia el centro (el documento se ve pequeño: hay que acercarse).
  const filaH = (y, x0, x1) => { let s = 0; for (let x = x0; x < x1; x++) s += Math.abs(g[(y + 1) * W + x] - g[y * W + x]); return s / (x1 - x0); };
  const colV = (x, y0, y1) => { let s = 0; for (let y = y0; y < y1; y++) s += Math.abs(g[y * W + x + 1] - g[y * W + x]); return s / (y1 - y0); };
  const xa = Math.round(W * 0.2), xb = Math.round(W * 0.8), ya = Math.round(H * 0.2), yb = Math.round(H * 0.8);
  const maximo = (desde, hasta, f) => { let m = 0; for (let k = desde; k < hasta; k++) m = Math.max(m, f(k)); return m; };
  const bandaY = Math.round(H * 0.2), bandaX = Math.round(W * 0.14), rangoY = Math.round(H * 0.42), rangoX = Math.round(W * 0.4);
  const bordes = {
    arriba: [maximo(0, bandaY, (y) => filaH(y, xa, xb)), maximo(bandaY, rangoY, (y) => filaH(y, xa, xb))],
    abajo: [maximo(H - 1 - bandaY, H - 1, (y) => filaH(y, xa, xb)), maximo(H - 1 - rangoY, H - 1 - bandaY, (y) => filaH(y, xa, xb))],
    izquierda: [maximo(0, bandaX, (x) => colV(x, ya, yb)), maximo(bandaX, rangoX, (x) => colV(x, ya, yb))],
    derecha: [maximo(W - 1 - bandaX, W - 1, (x) => colV(x, ya, yb)), maximo(W - 1 - rangoX, W - 1 - bandaX, (x) => colV(x, ya, yb))],
  };
  let base = 0, nb = 0;
  for (let y = ya; y < yb; y += 3) { base += filaH(y, xa, xb); nb++; }
  base = nb ? base / nb : 0;
  const umbral = Math.max(10, base * 1.7);
  const lados = {}, dentro = {};
  for (const [k, [enBanda, masAdentro]] of Object.entries(bordes)) {
    lados[k] = enBanda > umbral;
    dentro[k] = !lados[k] && masAdentro > umbral * 1.15;
  }

  // movimiento: diferencia con el cuadro anterior (submuestreado)
  const muestra = new Float32Array(Math.ceil(W * H / 16));
  for (let i = 0, k = 0; i < W * H; i += 16, k++) muestra[k] = g[i];
  let movimiento = 0;
  if (cam.previo && cam.previo.length === muestra.length) {
    let dif = 0;
    for (let k = 0; k < muestra.length; k++) dif += Math.abs(muestra[k] - cam.previo[k]);
    movimiento = dif / muestra.length;
  }
  cam.previo = muestra;
  // la medida fina cuesta más: solo cuando el documento está más o menos en su sitio
  // pasaporte: las 2 líneas <<< (cada dos cuadros: es lo que más cuesta medir)
  let mrz = null, mrzOK = false;
  if (esPasaporte()) {
    cam.vueltas = (cam.vueltas || 0) + 1;
    if (cam.vueltas % 2 || !cam.mrz) cam.mrz = buscarMRZ(video, r, video.videoWidth, video.videoHeight);
    mrz = cam.mrz;
    // un poco de holgura por los lados: el servidor recorta el marco con un 12 % de margen
    mrzOK = !!(mrz && mrz.encontrada && !mrz.cortada && !mrz.debajo && mrz.ancho >= MRZ_ANCHO_MIN && mrz.ancho <= 1.08
      && mrz.izq >= -0.05 && mrz.der >= -0.05);
  }
  // (el pasaporte se puede encuadrar sin las líneas <<<: la nitidez se mide siempre)
  const enSitio = estado.paso === "sim" || esPasaporte() || mrzOK || Object.values(lados).filter(Boolean).length >= 3;
  // con el pasaporte, la nitidez se mide justo en las líneas <<< (es lo que hay que leer)
  const m = !enSitio ? { fina: 0, reparto: 1 } : mrzOK ? nitidezFina(video, mrz.zona, true) : nitidezFina(video, r);
  return { brillo, reflejo, nitidez, fina: m.fina, reparto: m.reparto, lados, dentro, movimiento, r, mrz, mrzOK };
}

function detectarCodigo() {
  if (estado.paso !== "sim" || !cam.detector || cam.detectando) return;
  const ahora = performance.now();
  if (ahora - cam.ultimaDeteccion < 350) return;
  cam.detectando = true; cam.ultimaDeteccion = ahora;
  cam.detector.detect(video).then((codigos) => {
    for (const c of codigos) {
      const digitos = String(c.rawValue || "").replace(/\D/g, "");
      if (/^89\d{17,18}$/.test(digitos) && luhn(digitos)) {
        if (!cam.iccid) vibrar(20);
        cam.iccid = digitos; cam.iccidVisto = performance.now();
      }
    }
  }).catch(() => {}).finally(() => { cam.detectando = false; });
}

function bucle() {
  clearTimeout(cam.timer);
  if ($("#v-camara").hidden || !cam.stream) return;
  if (!document.hidden && !cam.ocupado && video.readyState >= 2) {
    detectarCodigo();
    const a = analizar();
    if (a) evaluar(a);
  }
  cam.timer = setTimeout(bucle, 130);
}

const NOMBRE_BORDE = { arriba: "de arriba", abajo: "de abajo", izquierda: "izquierdo", derecha: "derecho" };

/** Qué decir con el pasaporte según cómo se ven sus líneas <<<. */
function consejoMRZ(m) {
  if (!m || !m.encontrada) return "Pon la página de la foto del pasaporte dentro del marco, de lado a lado";
  if (m.cortada || m.ancho > 1.08) return "Aleja un poco el teléfono: las líneas <<< no caben";
  if (m.debajo) return m.ancho > 0.85 ? "Aleja un poco el teléfono: las líneas <<< quedan por debajo"
    : "Baja un poco el teléfono: las líneas <<< deben quedar dentro de la franja";
  if (m.izq < -0.05) return "Las líneas <<< se salen por la izquierda: lleva el teléfono un poco a la izquierda";
  if (m.der < -0.05) return "Las líneas <<< se salen por la derecha: lleva el teléfono un poco a la derecha";
  if (m.ancho < MRZ_ANCHO_MIN) return "Acerca un poco el teléfono: las líneas <<< se ven pequeñas";
  return "Ajusta el pasaporte al marco";
}

function evaluar(a) {
  window.__analisis = a;   // para diagnóstico desde la consola
  const esSim = estado.paso === "sim";
  const luzOK = a.brillo >= 55 && a.brillo <= 225;
  // el holograma del pasaporte casi siempre brilla en algún sitio: si las líneas <<< se ven, da igual
  const reflejoOK = a.reflejo < (esPasaporte() ? 0.3 : 0.22) || a.mrzOK;
  const fuera = Object.keys(a.lados).filter((k) => !a.lados[k]);
  const nDentro = Object.values(a.dentro).filter(Boolean).length;
  const codigoOK = esSim && cam.iccid && performance.now() - cam.iccidVisto < 1500;
  // la SIM viene en una bolsa de plástico y no siempre se ven los 4 bordes: basta con 3 o con leer el código.
  // El pasaporte abierto no tiene borde arriba (es el pliegue, con la otra página detrás), a menudo se
  // sujeta con la mano y se sale del marco: lo que cuenta es que se vean enteras las 2 líneas <<<.
  // (los bordes no valen: el pliegue y la otra página engañan y salía verde con las líneas fuera del marco;
  //  si alguna vez no las ve, el botón de disparar sigue funcionando a mano)
  // Sin las líneas <<< también vale: los datos de arriba se leen igual. Entonces cuenta que la página quepa de
  // lado a lado (sus bordes izquierdo y derecho, que son de verdad; el de arriba suele ser el pliegue).
  const pagina = (a.lados.izquierda && a.lados.derecha) || fuera.length <= 1;
  const encuadreOK = esPasaporte() ? a.mrzOK || pagina
    : fuera.length === 0 || (esSim && (fuera.length <= 1 || codigoOK));
  // Nitidez: medida a resolución real. Tiene que pasar un mínimo absoluto (si no, el texto no se lee) y estar
  // cerca de la mejor vista con este encuadre (así se espera al punto de enfoque, no a medio camino).
  const ahora = performance.now();
  if (encuadreOK && !cam.encuadreAntes) { cam.maxFina = a.fina; cam.encuadreDesde = ahora; }
  cam.encuadreAntes = encuadreOK;
  cam.maxFina = Math.max(a.fina, cam.maxFina * 0.98);
  const quieto = a.movimiento < 7 && (!encuadreOK || !esMovida(a));
  const esperando = encuadreOK ? ahora - cam.encuadreDesde : 0;
  // si tras unos segundos el teléfono no da más de sí, se acepta algo menos (el servidor dirá si se lee)
  const minimo = esperando > 4500 ? FINA_MINIMA : FINA_OK;
  const nitidoOK = quieto && a.fina >= minimo && a.fina >= cam.maxFina * 0.7;
  const noEnfoca = encuadreOK && quieto && esperando > 2500 && cam.maxFina < FINA_OK;
  if (encuadreOK && quieto && !nitidoOK && esperando > 1500 && ahora - cam.ultimoEnfoque > 3000) reenfocar();
  chip("#c-luz", luzOK); chip("#c-reflejo", reflejoOK); chip("#c-encuadre", encuadreOK); chip("#c-nitidez", nitidoOK);
  if (esSim) chip("#c-codigo", codigoOK ? true : null);

  if (fuera.length < 4) cam.sinDocDesde = performance.now();
  const perdido = performance.now() - cam.sinDocDesde > 2500;

  let texto;
  if (a.brillo < 55) texto = $("#b-linterna").hidden ? "Hay poca luz: busca un sitio más iluminado" : "Hay poca luz: enciende la linterna";
  else if (a.brillo > 225) texto = "Demasiada luz: aléjate de la luz directa";
  else if (!reflejoOK) texto = "Hay un reflejo: inclina un poco el documento";
  else if (!encuadreOK && esPasaporte()) texto = consejoMRZ(a.mrz);
  else if (!encuadreOK) {
    if (nDentro >= 2) texto = "Acerca más el teléfono: el documento se ve pequeño";
    else if (fuera.length === 4) texto = perdido && a.nitidez > 250 ? "Aleja un poco el teléfono hasta ver los 4 bordes"
      : "Coloca el documento dentro del marco";
    else if (fuera.length === 3) texto = "Coloca el documento dentro del marco, ajustando los bordes";
    else texto = `Ajusta el borde ${fuera.map((k) => NOMBRE_BORDE[k]).join(" y el ")} al marco`;
  }
  else if (!quieto) texto = "Mantén el teléfono quieto…";
  else if (!nitidoOK) texto = noEnfoca ? "No logra enfocar: aleja un poco el teléfono (un palmo) y espera"
    : "Enfocando… no te muevas";

  // un poco de «inercia»: no se pierde el verde por un solo cuadro malo (evita el parpadeo)
  const bienAhora = !texto;
  if (bienAhora) { cam.malos = 0; cam.buenos++; }
  else { cam.malos++; cam.buenos = 0; }
  const antes = cam.ok;
  cam.ok = bienAhora || (cam.ok && cam.malos < 2);
  if (cam.ok && !antes) vibrar(30);          // aviso al llegar a la posición perfecta

  const auto = $("#auto").checked;
  if (cam.ok) ponerMensaje(auto ? "¡Perfecto! No te muevas…" : "¡Perfecto! Toma la foto ahora", "ok");
  else ponerMensaje(texto, "mal");
  pintarEstadoCamara(a, perdido);
  if (bienAhora && auto && cam.buenos >= POR_DISPARAR) capturar();
}

/** Bordes del marco (verde = en su sitio, amarillo = el documento se ve pequeño) y anillo del disparador. */
function pintarEstadoCamara(a, perdido = false) {
  marco.classList.toggle("ok", cam.ok);
  marco.classList.toggle("buscando", !!perdido && !cam.ok);
  for (const k of ["arriba", "abajo", "izquierda", "derecha"]) {
    const b = marco.querySelector(`.borde.${k}`);
    b.classList.toggle("ok", !!(a && a.lados[k]));
    b.classList.toggle("cerca", !!(a && a.dentro[k]));
  }
  // pasaporte: la franja de las líneas <<< se pone verde cuando se ven bien
  const z = marco.querySelector(".zona-mrz");
  if (z) z.classList.toggle("ok", !!(a && a.mrzOK));
  const disp = $("#b-disparar");
  const circulo = disp.querySelector(".anillo circle");
  disp.classList.toggle("listo", cam.ok);
  const cargando = cam.ok && $("#auto").checked;
  disp.classList.toggle("cargando", cargando);
  circulo.style.strokeDashoffset = cargando ? String(245 * (1 - Math.min(1, cam.buenos / POR_DISPARAR))) : "0";
}

function esperarCuadro() {
  return new Promise((ok) => {
    if (video.requestVideoFrameCallback) {
      const t = setTimeout(ok, 120);
      video.requestVideoFrameCallback(() => { clearTimeout(t); ok(); });
    } else setTimeout(ok, 70);
  });
}

/** Ráfaga: varios cuadros seguidos del vídeo y se queda el más nítido (el pulso mueve algo el teléfono). */
async function mejorCuadro(r, cuantos = 6, zona = null) {
  let mejor = null, medida = { fina: -1, reparto: 1 };
  for (let i = 0; i < cuantos && cam.stream; i++) {
    if (i) await esperarCuadro();
    const m = zona ? nitidezFina(video, zona, true) : r ? nitidezFina(video, r) : { fina: 0, reparto: 1 };
    if (!mejor || calidadCuadro(m) > calidadCuadro(medida)) {
      medida = m;
      mejor = mejor || document.createElement("canvas");
      mejor.width = video.videoWidth; mejor.height = video.videoHeight;
      mejor.getContext("2d").drawImage(video, 0, 0);
    }
  }
  return { lienzo: mejor, medida };
}

/** El marco del vídeo, llevado a una foto de otro tamaño o proporción (la foto suele abarcar más que el vídeo). */
function regionEnFoto(r, ancho, alto) {
  let x = r.x / r.vw, y = r.y / r.vh, w = r.w / r.vw, h = r.h / r.vh;
  if (Math.abs(ancho / alto - r.vw / r.vh) > 0.03) {
    if (ancho / alto > r.vw / r.vh) { const v = alto * r.vw / r.vh; x = (ancho - v) / ancho / 2 + x * v / ancho; w = w * v / ancho; }
    else { const v = ancho * r.vh / r.vw; y = (alto - v) / alto / 2 + y * v / alto; h = h * v / alto; }
  }
  return { x: x * ancho, y: y * alto, w: w * ancho, h: h * alto };
}

async function fotoCompleta(r, zona = null) {
  if (!cam.captura) return null;
  try {
    let opciones = {};
    try {
      const pc = await cam.captura.getPhotoCapabilities();
      if (pc && pc.imageWidth && pc.imageWidth.max) opciones = { imageWidth: Math.min(pc.imageWidth.max, 4032) };
    } catch { /* sin capacidades */ }
    const blob = await Promise.race([cam.captura.takePhoto(opciones), new Promise((_, no) => setTimeout(no, 5000))]);
    const bmp = await createImageBitmap(blob);
    const medida = zona ? nitidezFina(bmp, regionEnFoto({ ...zona, vw: r.vw, vh: r.vh }, bmp.width, bmp.height), true)
      : r ? nitidezFina(bmp, regionEnFoto(r, bmp.width, bmp.height)) : { fina: 0, reparto: 1 };
    bmp.close && bmp.close();
    return { blob, medida };
  } catch { return null; }
}

async function capturar() {
  if (cam.ocupado || !cam.stream) return;
  cam.ocupado = true;
  const f = $("#flash");
  f.classList.remove("ya"); void f.offsetWidth; f.classList.add("ya");
  vibrar(60);
  pitido();
  ponerMensaje("Tomando la foto… no te muevas", "ok");
  const r = regionVideo();
  const guia = r ? { x: r.x / r.vw, y: r.y / r.vh, w: r.w / r.vw, h: r.h / r.vh, vw: r.vw, vh: r.vh } : null;
  // pasaporte: lo que tiene que salir nítido son las líneas <<< (si se están viendo)
  const zona = esPasaporte() && window.__analisis && window.__analisis.mrzOK && cam.mrz ? cam.mrz.zona : null;
  // 1) la ráfaga del vídeo (es lo que se ha analizado; instantáneo): el pulso mueve algo el teléfono,
  //    así que de 8 cuadros seguidos se queda el más nítido
  const rafaga = await mejorCuadro(r, 8, zona);
  let foto = null, medida = rafaga.medida;
  // 2) si el vídeo es de poca resolución, además una foto a resolución completa; se usa si está igual de nítida
  if (video.videoWidth * video.videoHeight < 3000 * 1700) {
    const completa = await fotoCompleta(r, zona);
    if (completa && calidadCuadro(completa.medida) >= Math.min(FINA_OK, calidadCuadro(rafaga.medida) * 0.8)) {
      foto = completa.blob; medida = completa.medida;
    }
  }
  // 3) nunca se envía una foto que no se podría leer (borrosa o movida): se repite sin salir de la cámara
  if (r && (medida.fina < FINA_RECHAZO || esMovida(medida, 0.25))) {
    cam.borrosas++;
    vibrar([40, 60, 40]);
    const movida = esMovida(medida, 0.25) && medida.fina >= FINA_RECHAZO * 0.5;
    toast(movida
      ? "La foto salió movida y no se podría leer. Sujeta el teléfono con las dos manos y espera a que se ponga verde."
      : cam.borrosas >= 2
        ? "Sigue saliendo borrosa. Aleja el teléfono un palmo y espera al verde. Si no enfoca, usa el botón de la galería."
        : "La foto salió borrosa y no se podría leer. Aleja un poco el teléfono y espera a que se ponga verde.", 4500);
    Object.assign(cam, { buenos: 0, malos: 0, ok: false, maxFina: 0, encuadreAntes: false });
    reenfocar();
    setTimeout(() => { cam.ocupado = false; }, 1200);
    return;
  }
  if (!foto) foto = await new Promise((ok) => rafaga.lienzo.toBlob(ok, "image/jpeg", 0.93));
  const codigos = cam.iccid ? [cam.iccid] : [];
  cerrarCamara();
  enviar(foto, guia, codigos);
}

$("#b-disparar").addEventListener("click", capturar);
$("#b-cerrar-cam").addEventListener("click", () => history.back());
$("#b-galeria").addEventListener("click", () => $("#archivo").click());
$("#auto").addEventListener("change", (ev) => localStorage.setItem("auto", ev.target.checked ? "si" : "no"));
$("#b-linterna").addEventListener("click", async () => {
  if (!cam.track) return;
  cam.linterna = !cam.linterna;
  try { await cam.track.applyConstraints({ advanced: [{ torch: cam.linterna }] }); } catch { toast("No se pudo encender la linterna"); }
});
video.addEventListener("click", () => {
  // tocar para volver a enfocar (donde el navegador lo permite)
  reenfocar();
});

/* ---------------- enviar y leer ---------------- */

async function reducir(blob, maximo = 3200) {
  try {
    const bmp = await createImageBitmap(blob);
    const lado = Math.max(bmp.width, bmp.height);
    if (lado <= maximo && blob.size < 6e6) { bmp.close && bmp.close(); return blob; }
    const f = Math.min(1, maximo / lado);
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * f); c.height = Math.round(bmp.height * f);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    bmp.close && bmp.close();
    return await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.92));
  } catch { return blob; }
}

async function enviar(blob, guia, codigos = []) {
  const esSim = estado.paso === "sim";
  mostrar("v-procesando", { apilar: false });
  $("#proc-titulo").textContent = esSim ? "Leyendo la tarjeta SIM…" : "Leyendo el documento…";
  $(".cargando").classList.toggle("vertical", esSim);
  const img = $("#proc-img");
  if (img.src) URL.revokeObjectURL(img.src);
  img.src = URL.createObjectURL(blob);
  const textos = esSim ? ["Buscando el número de la SIM…", "Leyendo el PIN y el PUK…", "Comprobando los datos…"]
    : ["Buscando el documento…", "Leyendo el texto varias veces…", "Comprobando los datos…"];
  let k = 0;
  $("#proc-texto").textContent = textos[0];
  const giro = setInterval(() => { k = Math.min(k + 1, textos.length - 1); $("#proc-texto").textContent = textos[k]; }, 1800);
  try {
    const fd = new FormData();
    fd.append("foto", await reducir(blob), "foto.jpg");
    fd.append("tipo", esSim ? "sim" : estado.tipo);
    fd.append("lado", esSim ? "sim" : estado.lado);
    fd.append("ficha", estado.ficha || "");
    if (guia) fd.append("guia", JSON.stringify(guia));
    if (codigos.length) fd.append("codigos", JSON.stringify(codigos));
    const res = await api("/api/escanear", { method: "POST", body: fd });
    estado.ficha = res.ficha;
    if (res.lado === "sim") {
      estado.sim = { ultimo: res, imagen: res.imagen, valores: null };
      mostrarSim();
    } else {
      estado.lado = res.lado;
      estado.doc = estado.doc || { imagenes: {}, valores: null };
      estado.doc.ultimo = res;
      estado.doc.combinado = res.combinado;
      estado.doc.imagenes[res.lado] = res.imagen;
      estado.doc.valores = null;
      mostrarDoc();
    }
  } catch (e) {
    toast(e.message, 5000);
    if (esSim && estado.sim) mostrarSim();
    else if (estado.doc) mostrarDoc({ dir: "vuelve" });
    else irInicio();
  } finally {
    clearInterval(giro);
  }
}

/* ---------------- resultado (documento y SIM) ---------------- */

const ICONOS = {
  buena: '<svg viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>',
  revisar: '<svg viewBox="0 0 24 24"><path d="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>',
  repetir: '<svg viewBox="0 0 24 24"><path d="M1 4v6h6M23 20v-6h-6"/><path d="M20.5 9A9 9 0 0 0 5.6 5.6L1 10m22 4-4.6 4.4A9 9 0 0 1 3.5 15"/></svg>',
};

function pintarPasos(actual) {
  const orden = ["documento", "sim", "pdf"];
  document.querySelectorAll("#res-pasos li").forEach((li) => {
    const i = orden.indexOf(li.dataset.paso), j = orden.indexOf(actual);
    li.classList.toggle("hecho", i < j);
    li.classList.toggle("actual", i === j);
  });
}

function pintarResultado({ r, campos, faltantes, claves, imagenes, valores }) {
  const nivel = r.calidad.nivel;
  const textosNivel = {
    buena: ["Lectura correcta", "Comprueba los datos y sigue."],
    revisar: ["Revisa los datos", "Hay datos marcados en amarillo o que faltan."],
    repetir: ["Conviene repetir la foto", "La foto no permite leer bien todos los datos."],
  };
  $("#res-estado").className = "estado " + nivel;
  $("#res-estado").innerHTML = `${ICONOS[nivel]}<div>${textosNivel[nivel][0]}<small>${textosNivel[nivel][1]}</small></div>`;

  $("#res-imagenes").innerHTML = Object.entries(imagenes)
    .map(([lado, src]) => `<figure class="${lado === "sim" ? "vertical" : ""}"><img src="${src}" alt="Foto: ${escapar(NOMBRE_LADO[lado])}"><figcaption>${escapar(NOMBRE_LADO[lado])}</figcaption></figure>`).join("");

  let html = "";
  if (r.calidad.errores.length) html += `<div class="mensaje error"><b>Problemas con la foto</b><ul>${r.calidad.errores.map((t) => `<li>${escapar(t)}</li>`).join("")}</ul></div>`;
  if (r.calidad.avisos.length) html += `<div class="mensaje aviso"><ul>${r.calidad.avisos.map((t) => `<li>${escapar(t)}</li>`).join("")}</ul></div>`;
  $("#res-mensajes").innerHTML = html;

  const faltan = new Set((faltantes || []).map((f) => f.clave));
  const todas = [...new Set([...claves, ...Object.keys(campos)])];
  $("#f-datos").innerHTML = todas.map((k) => {
    const campo = campos[k] || {};
    const leido = campo.mostrar ?? campo.valor ?? "";
    const valor = valores && k in valores ? valores[k] : leido;
    const tocado = valores && k in valores && valores[k] !== leido;
    let clase = "", nota = "";
    if (!tocado && (faltan.has(k) || (!valor && campo.requerido))) { clase = "falta"; nota = k in OPCIONES ? "No se pudo leer: elígelo de la lista." : "No se pudo leer: escríbelo a mano."; }
    else if (!tocado && campo.dudoso) { clase = "dudoso"; nota = campo.motivo ? `Revisa: ${campo.motivo}` : "Revisa este dato."; }
    else if (k === "sangre" && !valor && claves.includes("sangre") && r.tipo !== "cedula_antigua") {
      nota = "Va al lado de la gota roja (junto al estado civil). Si al lado de la gota no hay letras, la cédula no lo trae.";
    }
    const fecha = k.startsWith("fecha_");
    const numerico = CAMPOS_SIM.includes(k);
    const lista = "";
    const conLista = k in OPCIONES;
    return `<div class="campo ${clase} ${numerico ? "grande" : ""}" data-clave="${k}">
      <label for="c-${k}">${escapar(campo.etiqueta || ETIQUETAS[k] || k)}${clase ? "" : valor ? '<span class="etq-ok">✓</span>' : ""}</label>
      <input id="c-${k}" name="${k}" value="${escapar(fecha && /^[\d\/\-. ]+$/.test(valor) ? mascaraFecha(valor) : valor)}" ${fecha ? 'inputmode="numeric" placeholder="DD/MM/AAAA" maxlength="10" autocomplete="off" data-fecha' : ""} ${numerico ? 'inputmode="numeric" autocomplete="off"' : ""} ${lista ? `list="${lista}"` : ""} ${conLista ? `readonly class="selector" data-lista="${k}" aria-haspopup="listbox"` : ""} autocapitalize="characters" autocorrect="off" spellcheck="false" enterkeyhint="next">
      ${nota ? `<div class="nota">${escapar(nota)}</div>` : ""}
    </div>`;
  }).join("");
  // tipo de sangre y estado civil: se eligen de una lista con buscador
  $("#f-datos").querySelectorAll("input[data-lista]").forEach((i) => {
    i.addEventListener("click", () => abrirLista(i));
    i.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); abrirLista(i); } });
  });
  // al tocar un dato marcado se quita la marca
  // fechas: solo números, las barras se ponen solas y debajo se lee la fecha en palabras
  $("#f-datos").querySelectorAll("input[data-fecha]").forEach((i) => {
    i.addEventListener("input", (ev) => {
      // al borrar justo detrás de una barra, que se borre también el número de antes
      const borrando = ev.inputType && ev.inputType.startsWith("delete");
      const nuevo = borrando ? i.value.replace(/\/$/, "") : mascaraFecha(i.value);
      if (nuevo !== i.value) { i.value = nuevo; i.setSelectionRange(nuevo.length, nuevo.length); }
      pintarFecha(i);
    });
    i.addEventListener("blur", () => { i.value = mascaraFecha(i.value); pintarFecha(i); });
    pintarFecha(i);
  });
  $("#f-datos").querySelectorAll("input").forEach((i) => i.addEventListener("input", () => {
    const div = i.closest(".campo");
    div.classList.remove("dudoso", "falta");
    const nota = div.querySelector(".nota");
    if (nota) nota.remove();
  }));
}

function mostrarDoc({ dir = "entra" } = {}) {
  estado.paso = "documento";
  const d = estado.doc, r = d.ultimo, c = d.combinado || {};
  const tipo = c.tipo || r.tipo;
  mostrar("v-resultado", { apilar: $("#v-resultado").hidden, dir });
  $("#res-titulo").textContent = (c.tipo_nombre || r.tipo_nombre || "Documento").replace(/ · (frente|reverso)$/, "");
  pintarPasos("documento");
  const campos = Object.fromEntries(Object.entries(c.campos || r.campos || {}).filter(([k]) => !CAMPOS_SIM.includes(k)));
  pintarResultado({ r, campos, faltantes: c.faltantes || r.faltantes, claves: CAMPOS_POR_TIPO[tipo] || [],
    imagenes: d.imagenes, valores: d.valores });

  // ¿escanear el otro lado de la cédula? (opcional)
  const lados = c.lados || [r.lado];
  let botonLado = "";
  if ((tipo === "cedula_nueva" || tipo === "cedula_antigua") && !lados.includes("reverso")) {
    botonLado = '<button class="btn secundario" data-lado="reverso">Añadir también el reverso (opcional)</button>';
  } else if (tipo === "cedula_reverso" && !lados.includes("frente")) {
    botonLado = '<button class="btn secundario" data-lado="frente">Escanear también el frente</button>';
  }
  $("#res-lados").innerHTML = botonLado;
  const bl = $("#res-lados button");
  if (bl) bl.addEventListener("click", () => {
    d.valores = leerFormulario();
    estado.lado = bl.dataset.lado;
    abrirCamara();
  });
  $("#b-ver-doc").hidden = true;
  $("#b-repetir").textContent = "Repetir foto";
  $("#b-siguiente").textContent = estado.sim ? "Seguir a la SIM →" : "Siguiente: la SIM →";
}

function mostrarSim({ dir = "entra" } = {}) {
  estado.paso = "sim";
  const s = estado.sim, r = s.ultimo;
  mostrar("v-resultado", { apilar: $("#v-resultado").hidden, dir });
  $("#res-titulo").textContent = "Tarjeta SIM";
  pintarPasos("sim");
  pintarResultado({ r, campos: r.campos || {}, faltantes: r.faltantes, claves: CAMPOS_SIM,
    imagenes: { sim: s.imagen }, valores: s.valores });
  $("#res-lados").innerHTML = "";
  $("#b-ver-doc").hidden = false;
  $("#b-repetir").textContent = "Repetir foto";
  $("#b-siguiente").textContent = "Revisar y enviar";
}

function leerFormulario() {
  const valores = {};
  $("#f-datos").querySelectorAll("input[name]").forEach((i) => { valores[i.name] = i.value.trim(); });
  return valores;
}

function normalizarValores(valores) {
  const salida = {};
  for (const [k, v0] of Object.entries(valores)) {
    let v = String(v0).trim().toUpperCase();
    if (k.startsWith("fecha_")) v = aISO(v);
    if (CAMPOS_SIM.includes(k)) v = v.replace(/\s+/g, "");
    if (v) salida[k] = v;
  }
  return salida;
}

// una fecha mal escrita no deja seguir: se señala y se pone el cursor en ella
function fechasMal() {
  const mal = [...$("#f-datos").querySelectorAll("input[data-fecha]")].filter((i) => !pintarFecha(i));
  if (!mal.length) return false;
  toast(`Revisa la ${(ETIQUETAS[mal[0].name] || "fecha").toLowerCase()}: se escribe DD/MM/AAAA.`, 4000);
  mal[0].focus();
  mal[0].scrollIntoView({ block: "center", behavior: "smooth" });
  return true;
}

function vaciosObligatorios() {
  return [...$("#f-datos").querySelectorAll(".campo.falta input")].filter((i) => !i.value.trim())
    .map((i) => (ETIQUETAS[i.name] || i.name).toLowerCase());
}

$("#b-repetir").addEventListener("click", () => {
  if (estado.paso === "sim") { estado.sim.valores = leerFormulario(); }
  else { estado.doc.valores = leerFormulario(); estado.lado = estado.doc.ultimo.lado; }
  abrirCamara();
});

$("#b-ver-doc").addEventListener("click", () => {
  estado.sim.valores = leerFormulario();
  mostrarDoc({ dir: "vuelve" });
});

$("#b-volver-res").addEventListener("click", () => history.back());

$("#b-siguiente").addEventListener("click", () => {
  if (estado.paso === "documento") {
    if (fechasMal()) return;
    const vacios = vaciosObligatorios();
    if (vacios.length && !confirm(`Faltan datos del documento: ${vacios.join(", ")}.\n¿Seguir de todos modos?`)) return;
    estado.doc.valores = leerFormulario();
    estado.paso = "sim";
    estado.lado = "sim";
    if (estado.sim) mostrarSim(); else abrirCamara();
  } else {
    irPrevia();
  }
});

/* ---------------- lista con buscador (tipo de sangre, estado civil) ---------------- */

const OPCIONES = {
  sexo: { titulo: "Sexo", lista: [["M", "Masculino · hombre"], ["F", "Femenino · mujer"]] },
  sangre: { titulo: "Tipo de sangre", lista: [
    ["O+", "O positivo"], ["O-", "O negativo"], ["A+", "A positivo"], ["A-", "A negativo"],
    ["B+", "B positivo"], ["B-", "B negativo"], ["AB+", "AB positivo"], ["AB-", "AB negativo"]] },
  estado_civil: { titulo: "Estado civil", lista: [
    ["SOLTERO", ""], ["SOLTERA", ""], ["CASADO", ""], ["CASADA", ""], ["UNIÓN LIBRE", ""],
    ["DIVORCIADO", ""], ["DIVORCIADA", ""], ["VIUDO", ""], ["VIUDA", ""], ["SEPARADO", ""], ["SEPARADA", ""]] },
};

const sinTildes = (s) => String(s).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase().trim();

// países y nacionalidades (la misma tabla que usa el PC): brasileño → brasileña, francés → francesa…
function femenino(g) {
  for (const [fin, cambio] of [["és", "esa"], ["án", "ana"], ["ín", "ina"], ["ón", "ona"], ["ís", "isa"], ["ol", "ola"]]) {
    if (g.endsWith(fin)) return g.slice(0, -fin.length) + cambio;
  }
  return g.endsWith("o") ? g.slice(0, -1) + "a" : g;
}
function cargarPaises(filas) {
  const orden = (a, b) => a[0].localeCompare(b[0], "es");
  const mayus = (s) => s.toLocaleUpperCase("es");
  OPCIONES.pais_emisor = { titulo: "País emisor", libre: true,
    lista: filas.map(([cod, nombre]) => [mayus(nombre), cod]).sort(orden) };
  const vistos = new Map();
  for (const [, nombre, gent] of filas) {
    for (const g of new Set([gent, femenino(gent)])) if (!vistos.has(mayus(g))) vistos.set(mayus(g), nombre);
  }
  OPCIONES.nacionalidad = { titulo: "Nacionalidad", libre: true, lista: [...vistos].sort(orden) };
}
fetch("/paises.json").then((r) => (r.ok ? r.json() : Promise.reject())).then(cargarPaises).catch(() => {});
const hoja = { input: null, abierta: false };

function pintarOpciones() {
  const def = OPCIONES[hoja.input.name];
  const q = sinTildes($("#hoja-buscar").value);
  const actual = sinTildes(hoja.input.value);
  let vistas = def.lista.filter(([v, d]) => !q || sinTildes(v).includes(q) || sinTildes(d).includes(q)
    || sinTildes(v).replace(/[+-]/g, (s) => (s === "+" ? " POSITIVO" : " NEGATIVO")).includes(q));
  // primero las que empiezan por lo escrito («DOM» → DOMINICANA antes que «…DOMINICA»)
  if (q) vistas = [...vistas.filter(([v]) => sinTildes(v).startsWith(q)), ...vistas.filter(([v]) => !sinTildes(v).startsWith(q))];
  // en las listas largas se puede dejar lo escrito tal cual si no está en la lista
  const escrito = $("#hoja-buscar").value.trim().toLocaleUpperCase("es");
  if (def.libre && escrito && !vistas.some(([v]) => sinTildes(v) === q)) vistas.push([escrito, "usar tal cual"]);
  if (!q && hoja.input.value && def.libre && !def.lista.some(([v]) => sinTildes(v) === actual)) vistas.unshift([hoja.input.value, "lo leído"]);
  $("#hoja-lista").innerHTML = vistas.length
    ? vistas.map(([v, d]) => `<li role="option" data-valor="${escapar(v)}" class="${sinTildes(v) === actual ? "elegido" : ""}"
        aria-selected="${sinTildes(v) === actual}"><span>${escapar(v)}${d ? ` <small>${escapar(d)}</small>` : ""}</span></li>`).join("")
    : '<li class="nada">No hay ninguna opción así</li>';
}

function abrirLista(input) {
  hoja.input = input;
  hoja.abierta = true;
  $("#hoja-titulo").textContent = OPCIONES[input.name].titulo;
  $("#hoja-buscar").value = "";
  pintarOpciones();
  $("#hoja").hidden = false;
  history.pushState({ hoja: 1 }, "");
  // en el teléfono el teclado taparía una lista corta: ahí el buscador solo se enfoca si la lista es larga (países)
  if (matchMedia("(pointer: fine)").matches || OPCIONES[input.name].lista.length > 20) $("#hoja-buscar").focus();
  else $("#hoja-lista").scrollTop = 0;
  const elegido = $("#hoja-lista .elegido");
  if (elegido) elegido.scrollIntoView({ block: "center" });
}

// se cierra desde el historial (botón atrás del móvil incluido): popstate llama a ocultarLista
function cerrarLista() { if (hoja.abierta) history.back(); }
function ocultarLista() {
  hoja.abierta = false;
  $("#hoja").hidden = true;
  $("#hoja-buscar").blur();
}

function elegirOpcion(valor) {
  const i = hoja.input;
  i.value = valor;
  i.dispatchEvent(new Event("input", { bubbles: true }));    // quita las marcas de «revisar», como al escribir
  const div = i.closest(".campo");
  const etq = div && div.querySelector("label");
  if (etq && valor && !etq.querySelector(".etq-ok")) etq.insertAdjacentHTML("beforeend", '<span class="etq-ok">✓</span>');
  cerrarLista();
}

$("#hoja-buscar").addEventListener("input", pintarOpciones);
$("#hoja-buscar").addEventListener("keydown", (ev) => {
  if (ev.key !== "Enter") return;
  ev.preventDefault();
  const primero = $("#hoja-lista li[data-valor]");
  if (primero) elegirOpcion(primero.dataset.valor);
});
$("#hoja-lista").addEventListener("click", (ev) => {
  const li = ev.target.closest("li[data-valor]");
  if (li) elegirOpcion(li.dataset.valor);
});
$("#hoja-fondo").addEventListener("click", cerrarLista);
$("#hoja-cancelar").addEventListener("click", cerrarLista);
$("#hoja-quitar").addEventListener("click", () => elegirOpcion(""));

/* ---------------- vista previa y envío ---------------- */

function valoresParaEnviar() {
  const valores = { ...normalizarValores(estado.doc.valores || {}), ...normalizarValores(estado.sim.valores || {}) };
  const tipo = (estado.doc.combinado && estado.doc.combinado.tipo) || "";
  if (tipo !== "cedula_antigua" && (valores.nombres || valores.apellidos)) {
    valores.nombre_completo = [valores.nombres, valores.apellidos].filter(Boolean).join(" ");
  }
  return valores;
}

// la lista de datos tal como se van a enviar (las fechas también en palabras)
function filasPrevia(valores, claves) {
  const filas = claves.filter((k) => k in valores || claves === CAMPOS_SIM).map((k) => {
    let v = String(valores[k] ?? "").trim().toUpperCase();
    let extra = "";
    if (k === "sexo" && (v === "M" || v === "F")) extra = v === "M" ? "Masculino · hombre" : "Femenino · mujer";
    if (k.startsWith("fecha_") && v) {
      v = mascaraFecha(v.replace(/^(\d{4})-(\d{2})-(\d{2})$/, "$3/$2/$1"));
      const f = explicarFecha(v);
      if (f.ok && f.texto) extra = f.texto;
    }
    return `<div class="previa-fila${v ? "" : " vacia"}${v.length > 18 && !v.includes(" ") ? " larga" : ""}"><span>${escapar(ETIQUETAS[k] || k)}</span>
      <b>${v ? escapar(v) : "—"}${extra ? `<small>${escapar(extra)}</small>` : ""}</b></div>`;
  });
  return filas.join("");
}

async function irPrevia() {
  const vacios = vaciosObligatorios();
  if (vacios.length && !confirm(`Faltan datos de la SIM: ${vacios.join(", ")}.\n¿Seguir de todos modos?`)) return;
  estado.sim.valores = leerFormulario();
  const valores = valoresParaEnviar();
  estado.envio = valores;

  const c = estado.doc.combinado || {}, r = estado.doc.ultimo || {};
  const tipo = c.tipo || r.tipo || "desconocido";
  const docVals = estado.doc.valores || {};
  const clavesDoc = [...new Set([...(CAMPOS_POR_TIPO[tipo] || []), ...Object.keys(docVals)])].filter((k) => !CAMPOS_SIM.includes(k));
  const nombreDoc = (c.tipo_nombre || r.tipo_nombre || "Documento").replace(/ · (frente|reverso)$/, "");
  $("#previa-datos").innerHTML =
    `<div class="previa-grupo"><h4>${escapar(nombreDoc)}</h4>${filasPrevia(docVals, clavesDoc)}</div>` +
    `<div class="previa-grupo"><h4>Tarjeta SIM</h4>${filasPrevia(estado.sim.valores || {}, CAMPOS_SIM)}</div>`;
  $("#previa-pdf").innerHTML = '<div class="previa-cargando"><span class="girando"></span>Preparando el documento…</div>';
  $("#b-enviar").disabled = true;
  mostrar("v-previa");
  try {
    const res = await apiJSON("/api/vista_previa", { ficha: estado.ficha, campos: valores });
    if (estado.envio !== valores) return;              // ya se cambió algo mientras tanto
    $("#previa-pdf").innerHTML = res.paginas
      .map((src, i) => `<img src="${src}" alt="Página ${i + 1} del PDF">`).join("");
  } catch (e) {
    $("#previa-pdf").innerHTML = `<div class="mensaje aviso">No se pudo preparar la vista del PDF (${escapar(e.message)}). Aun así se puede enviar.</div>`;
  } finally {
    $("#b-enviar").disabled = false;
  }
}

async function enviarRegistro() {
  const valores = estado.envio;
  if (!valores) return;
  const b = $("#b-enviar");
  b.disabled = true; b.textContent = "Enviando…";
  try {
    const res = await apiJSON("/api/guardar", { ficha: estado.ficha, campos: valores });
    // en el teléfono solo se avisa (y solo en el PC, si el Excel no se pudo poner al día)
    $("#guardado-aviso").hidden = !(res.aviso && estado.esEstePC);
    $("#guardado-aviso").textContent = estado.esEstePC ? res.aviso || "" : "";
    reiniciar();
    vibrar([30, 60, 30]);
    mostrar("v-guardado", { apilar: false });
  } catch (e) {
    toast(e.message, 6000);
    if (estado.esEstePC && /direcci[oó]n de env[ií]o/i.test(e.message)) irAjustes();
  } finally {
    b.disabled = false; b.textContent = "Enviar";
  }
}

$("#b-enviar").addEventListener("click", enviarRegistro);
$("#b-corregir").addEventListener("click", () => history.back());
$("#b-volver-previa").addEventListener("click", () => history.back());

$("#b-descartar").addEventListener("click", async () => {
  if (!confirm("¿Descartar este registro? No se guardará nada.")) return;
  try { await apiJSON("/api/descartar", { ficha: estado.ficha }); } catch { /* da igual */ }
  reiniciar();
  irInicio();
});

/* ---------------- PDF ---------------- */

async function abrirPdf(ruta) {
  if (!ruta) return;
  try {
    const blob = await api("/api/pdf", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ruta }) });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.target = "_blank"; a.rel = "noopener";
    a.download = ruta.split(/[\\/]/).pop();
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (e) { toast(e.message, 5000); }
}

$("#b-otro").addEventListener("click", () => irInicio("entra"));

/* ---------------- ajustes ---------------- */

async function irAjustes() {
  mostrar("v-ajustes");
  $("#carpeta-msg").hidden = true;
  try {
    const cfg = await api("/api/config");
    $("#carpeta").value = cfg.carpeta || "";
    estado.esEstePC = cfg.es_este_pc;
    $("#destino-movil-texto").textContent = cfg.carpeta
      ? "Los registros se envían al PC, a la dirección que se configuró allí."
      : "Aún no hay dirección de envío. Se pone en el PC (Ajustes), no desde el teléfono.";
  } catch (e) { toast(e.message); }
  // la dirección de envío solo se cambia en el PC
  $("#f-carpeta").hidden = !estado.esEstePC;
  $("#b-salir").hidden = estado.sinClave;
  $("#destino-movil").hidden = estado.esEstePC;
}

$("#f-carpeta").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const msg = $("#carpeta-msg");
  try {
    const r = await apiJSON("/api/config", { carpeta: $("#carpeta").value });
    $("#carpeta").value = r.carpeta;
    msg.textContent = "Dirección guardada: los registros enviados llegarán ahí."; msg.hidden = false;
    toast("Dirección de envío guardada");
  } catch (e) { msg.textContent = e.message; msg.hidden = false; }
});

$("#b-elegir").addEventListener("click", async () => {
  const b = $("#b-elegir");
  b.disabled = true; b.textContent = "Elige la carpeta en la ventana…";
  try {
    const r = await apiJSON("/api/config/elegir");
    $("#carpeta").value = r.carpeta || "";
    if (!r.cancelado) toast("Dirección de envío guardada");
  } catch (e) { toast(e.message); }
  b.disabled = false; b.textContent = "Buscar…";
});

$("#b-volver-aj").addEventListener("click", () => history.back());
$("#b-salir").addEventListener("click", salir);

/* ---------------- navegación (botón atrás del móvil) ---------------- */

window.addEventListener("popstate", () => {
  if (hoja.abierta) return ocultarLista();
  if (!estado.dentro) return;
  if (!$("#v-guia").hidden) { localStorage.setItem("guia_vista", "si"); return irInicio("vuelve"); }
  if (!$("#v-camara").hidden) {
    cerrarCamara();
    if (estado.paso === "sim" && estado.sim) return mostrarSim({ dir: "vuelve" });
    if (estado.paso === "sim" && estado.doc) return mostrarDoc({ dir: "vuelve" });
    if (estado.doc) return mostrarDoc({ dir: "vuelve" });
    return irInicio();
  }
  if (!$("#v-previa").hidden) {
    estado.envio = null;
    return mostrar("v-resultado", { apilar: false, dir: "vuelve" });   // el formulario sigue como estaba
  }
  if (!$("#v-resultado").hidden) {
    if (estado.paso === "sim") { estado.sim.valores = leerFormulario(); return mostrarDoc({ dir: "vuelve" }); }
    if (estado.ficha && !confirm("¿Salir de este registro? Se perderán las fotos y los datos.")) {
      history.pushState({ v: "v-resultado" }, "");
      return;
    }
    if (estado.ficha) apiJSON("/api/descartar", { ficha: estado.ficha }).catch(() => {});
    reiniciar();
  }
  irInicio();
});

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !$("#v-camara").hidden && cam.stream) bucle();
});

/* ---------------- guía de bienvenida ---------------- */

const pista = $("#guia-pista");
const diapos = () => pista.querySelectorAll(".diapo");

function guiaActual() { return Math.round(pista.scrollLeft / Math.max(1, pista.clientWidth)); }

function pintarGuia() {
  const i = guiaActual(), n = diapos().length;
  $("#guia-contador").textContent = `${i + 1} de ${n}`;
  $("#guia-puntos").querySelectorAll("i").forEach((p, k) => p.classList.toggle("activo", k === i));
  $("#b-guia-siguiente").textContent = i === n - 1 ? "Empezar" : "Siguiente";
  $("#b-guia-saltar").hidden = i === n - 1;
}

function abrirGuia() {
  mostrar("v-guia");
  pista.scrollTo({ left: 0, behavior: "instant" });
  pintarGuia();
}

function cerrarGuia() {
  localStorage.setItem("guia_vista", "si");
  if (history.state && history.state.v === "v-guia") history.back();   // popstate vuelve al inicio
  else irInicio("vuelve");
}

function guiaPrimeraVez() { if (!localStorage.getItem("guia_vista")) abrirGuia(); }

const suave = () => (matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth");
pista.addEventListener("scroll", pintarGuia, { passive: true });
$("#b-guia-siguiente").addEventListener("click", () => {
  const i = guiaActual();
  if (i >= diapos().length - 1) return cerrarGuia();
  pista.scrollTo({ left: (i + 1) * pista.clientWidth, behavior: suave() });
});
$("#b-guia-saltar").addEventListener("click", cerrarGuia);
$("#b-guia").addEventListener("click", abrirGuia);

/* ---------------- arranque ---------------- */
(function arrancar() {
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.get("clave")) {
    estado.clave = h.get("clave");
    history.replaceState(null, "", location.pathname);
  }
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
  fetch("/api/estado").then((r) => r.json()).catch(() => ({})).then((info) => {
    if (info.pedir_clave === false) {           // el PC no pide clave: se entra directo
      estado.sinClave = true; estado.dentro = true;
      irInicio();
      guiaPrimeraVez();
    } else if (estado.clave) entrar(estado.clave);
    else mostrar("v-entrar", { apilar: false });
  });
})();
