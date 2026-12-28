"""Panel del administrador (/admin): ver, buscar y filtrar los registros, la actividad y lo aprendido, y los ajustes.

Entra solo quien sabe la contraseña del administrador (guardada cifrada en config.json). Por defecto solo desde
este PC y la red de la oficina; desde internet, solo si se activa en Ajustes. La sesión va en una cookie que el
navegador no deja leer a la página y caduca a los 30 minutos sin uso."""

from __future__ import annotations

import base64
import csv
import json
import re
import secrets
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse

import almacen
import basedatos
import paises
import red

router = APIRouter(prefix="/api/admin")
INICIO = time.time()
SESION_MIN = 30
_sesiones: dict[str, float] = {}           # token → caduca
_fallos: dict[str, list[float]] = {}
COOKIE = "admin_sesion"


# ------------------------------------------------------------------ acceso

def _desde_permitido(request: Request) -> None:
    if red.origen(request) == "internet" and not almacen.leer_config().get("admin_internet"):
        raise HTTPException(403, "El panel del administrador solo se abre desde la oficina. "
                                 "Se puede permitir desde internet en Ajustes.")


def _sesion(request: Request) -> None:
    _desde_permitido(request)
    token = request.cookies.get(COOKIE, "")
    ahora = time.time()
    for t in [t for t, c in _sesiones.items() if c < ahora]:
        _sesiones.pop(t, None)
    if not token or token not in _sesiones:
        raise HTTPException(401, "La sesión ha caducado: vuelve a entrar.")
    _sesiones[token] = ahora + SESION_MIN * 60          # cada uso la alarga


def _poner_cookie(request: Request, respuesta: Response, token: str) -> None:
    segura = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    respuesta.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=segura, path="/api/admin",
                         max_age=12 * 3600)


@router.post("/entrar")
async def entrar(request: Request, respuesta: Response) -> dict[str, Any]:
    _desde_permitido(request)
    ip, ahora = red.ip(request), time.time()
    fallos = [t for t in _fallos.get(ip, []) if ahora - t < 300]
    _fallos[ip] = fallos
    if len(fallos) >= 5:
        espera = int(300 - (ahora - fallos[0])) // 60 + 1
        raise HTTPException(429, f"Demasiados intentos. Espera {espera} min y vuelve a probar.")
    datos = await request.json()
    if not almacen.contrasena_ok(str(datos.get("contrasena", ""))):
        fallos.append(ahora)
        quedan = 5 - len(fallos)
        raise HTTPException(401, "Contraseña incorrecta." + (f" Te quedan {quedan} intentos." if quedan else
                                                             " Espera 5 minutos para volver a probar."))
    _fallos.pop(ip, None)
    token = secrets.token_urlsafe(32)
    _sesiones[token] = ahora + SESION_MIN * 60
    _poner_cookie(request, respuesta, token)
    return {"ok": True}


@router.post("/salir")
def salir(request: Request, respuesta: Response) -> dict[str, Any]:
    _sesiones.pop(request.cookies.get(COOKIE, ""), None)
    respuesta.delete_cookie(COOKIE, path="/api/admin")
    return {"ok": True}


@router.get("/sesion")
def sesion(request: Request) -> dict[str, Any]:
    _sesion(request)
    return {"ok": True, "es_este_pc": red.es_este_pc(request)}


# ------------------------------------------------------------------ registros

def _filas() -> list[dict[str, str]]:
    ruta = almacen.REGISTRO / "registro.csv"
    if not ruta.exists():
        return []
    with open(ruta, newline="", encoding="utf-8-sig") as f:
        filas = list(csv.DictReader(f))
    claves = {t: k for k, t in almacen.COLUMNAS}
    return [{claves.get(k, k): (v or "") for k, v in fila.items() if k} for fila in filas]


def _pais_de(f: dict[str, str]) -> str:
    if f.get("pais_emisor"):
        return f["pais_emisor"]
    if f.get("tipo", "").startswith("Cédula"):
        return "República Dominicana"
    cod = paises.codigo_de_texto(f.get("nacionalidad", ""))
    return paises.pais(cod) or "" if cod else ""


def _bonito(t: str) -> str:
    """«HAITÍ» → «Haití» (los países se guardan como vienen en el documento)."""
    return " ".join(p if p in ("de", "del", "y") else p.capitalize() for p in t.lower().split()) if t.isupper() else t


@router.get("/registros")
def registros(request: Request) -> list[dict[str, Any]]:
    _sesion(request)
    salida = []
    for i, f in enumerate(_filas()):
        nombre = f.get("nombre_completo") or " ".join(x for x in (f.get("nombres"), f.get("apellidos")) if x)
        estado = "Dudoso" if f.get("dudosos") else "Corregido" if f.get("corregidos") else "Bien leído"
        salida.append({
            "id": i, "fecha": f.get("fecha_registro", ""), "tipo": f.get("tipo", ""), "nombre": nombre,
            "documento": f.get("numero_documento") or f.get("numero_cedula") or "",
            "cedula": f.get("numero_cedula", ""), "pais": _bonito(_pais_de(f)), "estado": estado,
            "origen": f.get("origen", ""), "corregidos": f.get("corregidos", ""), "dudosos": f.get("dudosos", ""),
            "nacimiento": f.get("fecha_nacimiento", ""), "vencimiento": f.get("fecha_vencimiento", ""),
            "sexo": f.get("sexo", ""), "nacionalidad": f.get("nacionalidad", ""), "iccid": f.get("iccid", ""),
            "pdf": Path(f["pdf"]).name if f.get("pdf") else "", "hay_pdf": _pdf_de_fila(f) is not None,
        })
    def cuando(r: dict[str, Any]) -> str:     # «21/12/2026 14:03:37» → «2026-12-21 14:03:37» para ordenar
        m = re.match(r"(\d\d)/(\d\d)/(\d{4})(.*)", r["fecha"])
        return f"{m[3]}-{m[2]}-{m[1]}{m[4]}" if m else ""
    return sorted(salida, key=lambda r: (cuando(r), r["id"]), reverse=True)     # lo más reciente primero


def _pdf_de_fila(f: dict[str, str]) -> Path | None:
    """El PDF de una fila: el de la carpeta de envíos si sigue ahí; si no (el bot se lo llevó), la copia del panel."""
    if not f.get("pdf") or Path(f["pdf"]).suffix.lower() != ".pdf":
        return None
    for p in (Path(f["pdf"]), almacen.copia_pdf(f.get("fecha_registro", ""), f["pdf"])):
        if p.is_file():
            return p
    return None


def _pdf_de(datos: dict[str, Any]) -> Path:
    """El PDF de un registro, por su número de fila (nunca una ruta que mande el navegador)."""
    try:
        f = _filas()[int(datos.get("id"))]
    except (TypeError, ValueError, IndexError) as e:
        raise HTTPException(404, "Ese registro no existe.") from e
    p = _pdf_de_fila(f)
    if p is None:
        raise HTTPException(404, "Ya no hay PDF de este registro: el bot se lo llevó antes de que el panel guardara copias.")
    return p


@router.post("/pdf")
async def ver_pdf(request: Request) -> FileResponse:
    _sesion(request)
    p = _pdf_de(await request.json())
    return FileResponse(p, media_type="application/pdf", headers={"Content-Disposition": "inline"})


@router.post("/descargar")
async def descargar_pdf(request: Request) -> FileResponse:
    """El PDF completo (documento y SIM) como descarga, con el nombre con que se envió."""
    _sesion(request)
    datos = await request.json()
    p = _pdf_de(datos)
    nombre = Path(_filas()[int(datos["id"])]["pdf"]).name
    return FileResponse(p, media_type="application/pdf", filename=nombre)


@router.post("/vista")
async def vista(request: Request) -> dict[str, Any]:
    """Las páginas del PDF en imagen (documento, SIM…), para verlas en la ficha."""
    _sesion(request)
    p = _pdf_de(await request.json())
    import pymupdf  # noqa: PLC0415
    with pymupdf.open(p) as doc:
        imagenes = ["data:image/jpeg;base64," + base64.b64encode(pag.get_pixmap(dpi=90).tobytes("jpeg", jpg_quality=82)).decode()
                    for pag in list(doc)[:8]]
        paginas = len(doc)
    return {"imagen": imagenes[0], "imagenes": imagenes, "paginas": paginas}


@router.post("/mostrar")
async def mostrar(request: Request) -> dict[str, Any]:
    """Abre la carpeta con el PDF seleccionado (solo tiene sentido en este PC)."""
    _sesion(request)
    if not red.es_este_pc(request):
        raise HTTPException(403, "Esto solo se puede hacer en el PC donde llegan los envíos.")
    p = _pdf_de(await request.json())
    subprocess.Popen(["explorer", f"/select,{p}"])  # noqa: S603,S607
    return {"ok": True}


@router.get("/excel")
def excel(request: Request) -> FileResponse:
    _sesion(request)
    p, c = almacen.REGISTRO / "registro.xlsx", almacen.REGISTRO / "registro.csv"
    if c.is_file() and (not p.is_file() or c.stat().st_mtime > p.stat().st_mtime):
        try:                                   # el Excel se quedó atrás (estaba abierto al guardar): se rehace
            almacen._excel(c, p)  # noqa: SLF001
        except OSError:
            pass
    if not p.is_file():
        raise HTTPException(404, "Todavía no hay registros.")
    return FileResponse(p, filename=f"registro_{time.strftime('%Y-%m-%d')}.xlsx",
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.get("/clientes")
def clientes(request: Request) -> Response:
    """Excel con los clientes que tienen nombre, número y SIM bien leídos (hecho al momento, siempre al día)."""
    _sesion(request)
    return Response(almacen.excel_clientes(almacen.REGISTRO),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="clientes_{time.strftime("%Y-%m-%d")}.xlsx"',
                             "Cache-Control": "no-store"})


# ------------------------------------------------------------------ actividad

_LINEA = re.compile(r"^(\d{4}-\d\d-\d\d) (\d\d:\d\d):\d\d\s+(\w+)\s+(\d{3})\s+[\d.]+ s\s+(este PC|internet|red local)\s*(.*)$")
TIPOS_TXT = {"pasaporte": "Pasaporte", "cedula_nueva": "Cédula nueva", "cedula_antigua": "Cédula antigua",
             "cedula_reverso": "Cédula (reverso)", "sim": "SIM", "desconocido": "Otro"}


def _motivo(m: str) -> str | None:
    t = m.lower()
    if t.startswith("faltan:"):
        return "No se pudo leer algún dato"
    if t.startswith("dudosos:") or "bordes" in t or t.startswith("si puedes") or "resolución justa" in t \
            or re.fullmatch(r"[A-Z]{3}", m):
        return None
    if "resolución" in t:
        return "Poca resolución (lejos del documento)"
    if "reflejo" in t or "brillo" in t:
        return "Reflejo de luz"
    if "movid" in t or "nítid" in t or "borros" in t:
        return "Foto movida o borrosa"
    if "vencid" in t:
        return "Documento vencido"
    if "mrz" in t or "<<<" in t:
        return "Las líneas <<< no cuadran"
    return m[:60]


def _tailscale() -> dict[str, Any]:
    exe = Path(r"C:\Program Files\Tailscale\tailscale.exe")
    if not exe.is_file():
        return {"estado": "no instalado", "enlace": ""}
    try:
        r = subprocess.run([str(exe), "status", "--json"], capture_output=True, timeout=4, check=False)
        d = json.loads(r.stdout.decode("utf-8", errors="ignore") or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {"estado": "sin respuesta", "enlace": ""}
    dns = ((d.get("Self") or {}).get("DNSName") or "").rstrip(".")
    return {"estado": "conectado" if d.get("BackendState") == "Running" else "desconectado",
            "enlace": f"https://{dns}/" if dns else ""}


_ts_cache: tuple[float, dict[str, Any]] = (0.0, {})


def tailscale() -> dict[str, Any]:
    global _ts_cache
    if time.time() - _ts_cache[0] > 30:
        _ts_cache = (time.time(), _tailscale())
    return _ts_cache[1]


def _nombre_doc(clave: str) -> str:
    tipo, _, pais = clave.partition("|")
    if tipo == "pasaporte":
        return f"Pasaporte · {(paises.pais(pais) or pais).title() if pais else '?'}"
    return TIPOS_TXT.get(tipo, tipo)


@router.get("/actividad")
def actividad(request: Request) -> dict[str, Any]:
    _sesion(request)
    hoy = time.strftime("%Y-%m-%d")
    hace7 = time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
    lineas = []
    ruta = almacen.REGISTRO / "actividad.log"
    if ruta.exists():
        with open(ruta, encoding="utf-8", errors="ignore") as f:
            lineas = f.readlines()[-5000:]
    fotos_hoy = repetir_hoy = envios_hoy = repetidas7 = 0
    motivos: Counter[str] = Counter()
    ultimas = []
    for l in lineas:
        m = _LINEA.match(l.strip())
        if not m:
            continue
        dia, hora, que, codigo, origen, extra = m.groups()
        partes = [p.strip() for p in extra.split(" · ")] if extra else []
        if que == "guardar" and codigo == "200" and dia == hoy:
            envios_hoy += 1
        if que != "escanear":
            continue
        tipo, nivel = (partes + ["", ""])[:2]
        resto = [p for p in partes[2:] if not p.startswith(("foto ", "lectura "))]
        pais = next((p for p in resto if re.fullmatch(r"[A-Z]{3}", p)), "")
        mots = [x for x in (_motivo(p) for p in resto) if x]
        if dia == hoy:
            fotos_hoy += 1
            repetir_hoy += nivel == "repetir"
        if dia >= hace7 and nivel == "repetir":
            repetidas7 += 1
            motivos.update(set(mots))
        doc = TIPOS_TXT.get(tipo, tipo or "?") + (f" · {(paises.pais(pais) or pais).title()}" if pais else "")
        ultimas.append({"dia": dia, "hora": hora, "origen": origen, "documento": doc,
                        "nivel": nivel if codigo == "200" else "error", "motivo": ", ".join(mots)})
    est = _leer_json(almacen.REGISTRO / "aprendizaje" / "estadisticas.json")
    pos = _leer_json(almacen.REGISTRO / "aprendizaje" / "posiciones.json")
    aprendido = []
    for clave, e in sorted(est.items(), key=lambda kv: -kv[1].get("envios", 0)):
        campos = e.get("campos") or {}
        bien = sum(c.get("bien", 0) for c in campos.values())
        todo = sum(c.get("bien", 0) + c.get("corregido", 0) + c.get("faltaba", 0) for c in campos.values())
        peor = max(campos.items(), key=lambda kv: kv[1].get("corregido", 0) + kv[1].get("faltaba", 0), default=None)
        aprendidos = sum(1 for v in (pos.get(clave) or {}).values() if len(v) >= 2)
        aprendido.append({"documento": _nombre_doc(clave), "envios": e.get("envios", 0),
                          "bien": round(100 * bien / todo) if todo else None,
                          "mas_corregido": peor[0] if peor and peor[1].get("corregido", 0) + peor[1].get("faltaba", 0) else "",
                          "datos_aprendidos": aprendidos})
    return {
        "servidor_desde": time.strftime("%d/%m %H:%M", time.localtime(INICIO)),
        "tailscale": tailscale(),
        "fotos_hoy": fotos_hoy, "repetir_hoy": repetir_hoy, "envios_hoy": envios_hoy,
        "ultima": ultimas[-1] if ultimas else None,
        "repetidas_7_dias": repetidas7,
        "motivos": [{"motivo": k, "veces": v} for k, v in motivos.most_common(6)],
        "ultimas": list(reversed(ultimas[-15:])),
        "aprendido": aprendido,
    }


def _leer_json(p: Path) -> dict[str, Any]:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------ ajustes

@router.get("/ajustes")
def ver_ajustes(request: Request) -> dict[str, Any]:
    _sesion(request)
    cfg = almacen.leer_config()
    return {
        "carpeta": cfg.get("carpeta", ""), "nombre_pdf": cfg.get("nombre_pdf"), "subcarpetas": cfg.get("subcarpetas"),
        "horas_fotos": cfg.get("horas_fotos"), "pedir_clave": bool(cfg.get("pedir_clave")), "clave": cfg.get("clave"),
        "admin_internet": bool(cfg.get("admin_internet")), "enlace": tailscale().get("enlace", ""),
        "es_este_pc": red.es_este_pc(request), "postgres": _postgres(),
        "opciones": {"nombre_pdf": almacen.NOMBRES_PDF, "subcarpetas": almacen.SUBCARPETAS},
    }


def _postgres() -> dict[str, Any]:
    pg = basedatos.configurado()
    if not pg:
        return {"configurado": False}
    return {"configurado": True, "donde": f"{pg.get('usuario', 'escaner')}@{pg.get('host', '127.0.0.1')}:{pg.get('puerto', 5432)}/{pg.get('base', 'escaner')}",
            **basedatos.estado}


@router.post("/postgres")
def postgres(request: Request) -> dict[str, Any]:
    _sesion(request)
    basedatos.sincronizar()
    return _postgres()


@router.post("/ajustes")
async def cambiar_ajustes(request: Request) -> dict[str, Any]:
    _sesion(request)
    datos = await request.json()
    cfg = almacen.leer_config()
    if "carpeta" in datos:
        try:
            almacen.poner_carpeta(str(datos["carpeta"]))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        cfg = almacen.leer_config()
    if datos.get("nombre_pdf") in almacen.NOMBRES_PDF:
        cfg["nombre_pdf"] = datos["nombre_pdf"]
    if datos.get("subcarpetas") in almacen.SUBCARPETAS:
        cfg["subcarpetas"] = datos["subcarpetas"]
    if "horas_fotos" in datos:
        try:
            horas = float(datos["horas_fotos"])
        except (TypeError, ValueError) as e:
            raise HTTPException(400, "Horas no válidas.") from e
        cfg["horas_fotos"] = min(max(horas, 0.5), 24)
    if "pedir_clave" in datos:
        cfg["pedir_clave"] = bool(datos["pedir_clave"])
    if "admin_internet" in datos:
        cfg["admin_internet"] = bool(datos["admin_internet"])
    almacen.guardar_config(cfg)
    return ver_ajustes(request)


@router.post("/probar_carpeta")
async def probar_carpeta(request: Request) -> dict[str, Any]:
    _sesion(request)
    ruta = str((await request.json()).get("carpeta", "")).strip().strip('"')
    p = Path(ruta)
    if not ruta or not p.is_absolute():
        raise HTTPException(400, "Escribe la dirección completa, por ejemplo D:\\Registros o \\\\SERVIDOR\\Registros")
    try:
        p.mkdir(parents=True, exist_ok=True)
        prueba = p / f".prueba_{secrets.token_hex(4)}"
        prueba.write_text("ok", encoding="utf-8")
        prueba.unlink()
    except OSError as e:
        raise HTTPException(400, f"No se puede escribir ahí: {e.strerror or e}") from e
    return {"ok": True}


def dialogo_carpeta(actual: str) -> str:
    """La ventana de Windows para elegir carpeta, en este PC. Devuelve la elegida ("" si se cancela)."""
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$f = New-Object System.Windows.Forms.Form; $f.TopMost = $true;"
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
        "$d.Description = 'Dirección de envío: carpeta donde llegan los registros enviados desde los teléfonos'; $d.ShowNewFolderButton = $true;"
        f"$d.SelectedPath = '{actual.replace(chr(39), chr(39) * 2)}';"
        "if ($d.ShowDialog($f) -eq 'OK') { [Console]::OutputEncoding = [Text.Encoding]::UTF8; $d.SelectedPath }"
    )
    hecho = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script], capture_output=True,
                           timeout=600, check=False)
    return hecho.stdout.decode("utf-8", errors="ignore").strip()


@router.post("/elegir")
def elegir(request: Request) -> dict[str, Any]:
    _sesion(request)
    if not red.es_este_pc(request):
        raise HTTPException(403, "La ventana para elegir carpeta solo se abre en el PC donde llegan los envíos: "
                                 "desde aquí, escribe la dirección.")
    return {"carpeta": dialogo_carpeta(almacen.leer_config().get("carpeta", ""))}


@router.post("/clave_nueva")
def clave_nueva(request: Request) -> dict[str, Any]:
    _sesion(request)
    cfg = almacen.leer_config()
    cfg["clave"] = f"{secrets.randbelow(10**6):06d}"
    almacen.guardar_config(cfg)
    return {"clave": cfg["clave"]}


@router.post("/contrasena")
async def cambiar_contrasena(request: Request) -> dict[str, Any]:
    _sesion(request)
    datos = await request.json()
    if not almacen.contrasena_ok(str(datos.get("actual", ""))):
        raise HTTPException(400, "La contraseña actual no es correcta.")
    nueva = str(datos.get("nueva", ""))
    if len(nueva) < 8:
        raise HTTPException(400, "La contraseña nueva tiene que tener al menos 8 caracteres.")
    cfg = almacen.leer_config()
    cfg["admin_sal"], cfg["admin_hash"] = almacen.cifrar_contrasena(nueva)
    almacen.guardar_config(cfg)
    actual = request.cookies.get(COOKIE, "")
    for t in [t for t in _sesiones if t != actual]:     # las otras sesiones abiertas se cierran
        _sesiones.pop(t, None)
    return {"ok": True}


@router.post("/olvidar")
def olvidar(request: Request) -> dict[str, Any]:
    _sesion(request)
    shutil.rmtree(almacen.REGISTRO / "aprendizaje", ignore_errors=True)
    return {"ok": True}


@router.get("/qr.png")
def qr(request: Request) -> Response:
    _sesion(request)
    enlace = tailscale().get("enlace", "")
    if not enlace:
        raise HTTPException(404, "No hay enlace de internet.")
    import io  # noqa: PLC0415

    import zxingcpp  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415
    img = Image.fromarray(zxingcpp.create_barcode(enlace, zxingcpp.BarcodeFormat.QRCode).to_image(scale=10, add_quiet_zones=True))
    b = io.BytesIO()
    img.save(b, "PNG")
    return Response(b.getvalue(), media_type="image/png")
