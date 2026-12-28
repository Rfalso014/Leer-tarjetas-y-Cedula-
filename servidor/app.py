"""Servidor del escáner de documentos.

    python servidor\\app.py

- https://<IP del PC>:8443  → para el móvil (la cámara del navegador exige HTTPS)
- http://localhost:8080     → para usarlo desde este mismo PC
Si config.json tiene "pedir_clave": true, todas las llamadas a /api piden la clave de acceso (6 dígitos).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import secrets
import socket
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))

import admin  # noqa: E402
import almacen  # noqa: E402
import basedatos  # noqa: E402
import certificado  # noqa: E402
import imagen  # noqa: E402
import ocr  # noqa: E402
import red  # noqa: E402
from lector import leer_documento  # noqa: E402
from sim import leer_sim  # noqa: E402

WEB = AQUI.parent / "web"
LADOS = {"frente", "reverso", "pagina", "sim"}
TIPOS = {"auto", "cedula", "pasaporte", "sim"}
MAX_FOTO = 25 * 1024 * 1024

app = FastAPI(title="Escáner de documentos", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(admin.router)

# --------------------------------------------------------------- clave de acceso

_fallos: dict[str, list[float]] = defaultdict(list)


_ip = red.ip
_es_este_pc = red.es_este_pc


def _comprobar(request: Request) -> None:
    ip = _ip(request)
    ahora = time.time()
    if not almacen.leer_config().get("pedir_clave"):
        return                                      # sin clave: entra cualquiera que tenga la dirección
    _fallos[ip] = [t for t in _fallos[ip] if ahora - t < 600]
    if len(_fallos[ip]) >= 8:
        raise HTTPException(429, "Demasiados intentos con una clave equivocada. Espera 10 minutos.")
    clave = request.headers.get("x-clave", "")
    if not secrets.compare_digest(clave.encode(), str(almacen.leer_config()["clave"]).encode()):
        _fallos[ip].append(ahora)
        raise HTTPException(401, "Clave de acceso incorrecta.")


_escaneos: dict[str, list[float]] = defaultdict(list)


def _sin_abuso(request: Request) -> None:
    """Sin clave, un tope de fotos por persona: de sobra para trabajar (60 en 10 minutos), pero frena a quien
    encuentre la dirección y quiera cargar el PC."""
    ip, ahora = _ip(request), time.time()
    _escaneos[ip] = [t for t in _escaneos[ip] if ahora - t < 600]
    if len(_escaneos[ip]) >= 60:
        raise HTTPException(429, "Demasiadas fotos seguidas. Espera unos minutos.")
    _escaneos[ip].append(ahora)


_ACTIVIDAD = {"/api/escanear", "/api/guardar", "/api/descartar"}


def _anotar_actividad(request: Request, estado: int, segundos: float) -> None:
    """registro/actividad.log: cuándo llega cada foto o envío, desde dónde, cuánto tarda y cómo acaba.
    Sin datos de las personas: sirve para saber si los envíos llegan y qué es lento."""
    origen = red.origen(request)
    extra = getattr(request.state, "actividad", "")
    linea = (f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {request.url.path[5:]:<9} {estado}  {segundos:5.1f} s  "
             f"{origen:<9} {extra}\n")
    try:
        almacen.REGISTRO.mkdir(exist_ok=True)
        with open(almacen.REGISTRO / "actividad.log", "a", encoding="utf-8") as f:
            f.write(linea)
    except OSError:
        pass


@app.middleware("http")
async def cabeceras(request: Request, call_next):
    t0 = time.time()
    respuesta = await call_next(request)
    if request.method == "POST" and request.url.path in _ACTIVIDAD:
        _anotar_actividad(request, respuesta.status_code, time.time() - t0)
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    respuesta.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/"):
        respuesta.headers["Cache-Control"] = "no-store"
    return respuesta


# --------------------------------------------------------------- API

@app.get("/api/estado")
def estado() -> dict[str, Any]:
    return {"ok": True, "version": 1, "pedir_clave": bool(almacen.leer_config().get("pedir_clave"))}


@app.post("/api/entrar")
def entrar(request: Request) -> dict[str, Any]:
    _comprobar(request)
    cfg = almacen.leer_config()
    return {"ok": True, "carpeta": cfg.get("carpeta", "")}


@app.get("/api/config")
def ver_config(request: Request) -> dict[str, Any]:
    _comprobar(request)
    cfg = almacen.leer_config()
    local = _es_este_pc(request)
    carpeta = cfg.get("carpeta", "")
    # el teléfono solo necesita saber si hay dirección de envío, no cuál es
    return {"carpeta": carpeta if local else ("(en el PC)" if carpeta else ""), "es_este_pc": local}


def _solo_este_pc(request: Request, motivo: str = "La dirección de envío solo se puede cambiar en el PC.") -> None:
    """Lo que solo se hace en el PC: los teléfonos solo escanean y envían; no ven ni guardan registros."""
    if not _es_este_pc(request):
        raise HTTPException(403, motivo)


@app.post("/api/config")
async def cambiar_config(request: Request) -> dict[str, Any]:
    _comprobar(request)
    _solo_este_pc(request)
    datos = await request.json()
    try:
        return {"carpeta": almacen.poner_carpeta(str(datos.get("carpeta", "")))}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/config/elegir")
def elegir_carpeta(request: Request) -> dict[str, Any]:
    """Abre en el PC la ventana de Windows para elegir carpeta."""
    _comprobar(request)
    _solo_este_pc(request)
    actual = almacen.leer_config().get("carpeta", "")
    ruta = admin.dialogo_carpeta(actual)
    if not ruta:
        return {"carpeta": actual, "cancelado": True}
    try:
        return {"carpeta": almacen.poner_carpeta(ruta)}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def _miniatura(img: Image.Image, ancho: int = 1100) -> str:
    img = img.convert("RGB")
    if img.width > ancho:
        img = img.resize((ancho, int(img.height * ancho / img.width)), Image.LANCZOS)
    b = io.BytesIO()
    img.save(b, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


def _motivos(resultado: dict[str, Any]) -> str:
    """Para el registro de actividad: por qué no salió «buena» (sin datos personales: solo avisos y nombres de campo)."""
    cal = resultado.get("calidad") or {}
    if cal.get("nivel") == "buena":
        return ""
    cortos = [re.split(r"[:.(]", m)[0].strip()[:60] for m in (cal.get("errores") or []) + (cal.get("avisos") or [])
              if not m.startswith("Revisa los datos")]
    faltan = [f["clave"] for f in resultado.get("faltantes") or []]
    dudosos = [k for k, c in (resultado.get("campos") or {}).items() if c.get("dudoso")]
    partes = []
    if resultado.get("_clave"):
        partes.append(str(resultado["_clave"]).split("|")[-1])
    if cortos:
        partes.append("; ".join(cortos))
    if faltan:
        partes.append("faltan: " + ", ".join(faltan))
    if dudosos:
        partes.append("dudosos: " + ", ".join(dudosos))
    return (" · " + " · ".join(partes)) if partes else ""


@app.post("/api/escanear")
def escanear(request: Request, foto: UploadFile = File(...), tipo: str = Form("auto"), lado: str = Form("frente"),
             ficha: str = Form(""), guia: str = Form(""), codigos: str = Form("")) -> dict[str, Any]:
    _comprobar(request)
    _sin_abuso(request)
    if tipo not in TIPOS:
        tipo = "auto"
    if lado not in LADOS:
        lado = "frente"
    contenido = foto.file.read(MAX_FOTO + 1)
    if len(contenido) > MAX_FOTO:
        raise HTTPException(413, "La foto es demasiado grande (máximo 25 MB).")
    try:
        guia_d = json.loads(guia) if guia else None
    except ValueError:
        guia_d = None
    try:
        codigos_movil = [str(c) for c in json.loads(codigos)][:5] if codigos else []
    except (ValueError, TypeError):
        codigos_movil = []
    try:
        if tipo == "sim" or lado == "sim":
            tipo, lado = "sim", "sim"
            resultado, recorte = leer_sim(contenido, guia_d, codigos_movil)
        else:
            resultado, recorte = leer_documento(contenido, tipo, guia_d)
    except Exception as e:  # noqa: BLE001 (se le enseña a la persona)
        raise HTTPException(422, f"No se pudo leer la foto: {str(e)[:200]}") from e
    # si se pidió el frente pero es el reverso (o al revés), se corrige solo
    if resultado["tipo"] == "cedula_reverso" and lado == "frente":
        lado = "reverso"
    elif resultado["tipo"] in ("cedula_nueva", "cedula_antigua") and lado == "reverso":
        lado = "frente"
    elif resultado["tipo"] == "pasaporte":
        lado = "pagina"
    elif resultado["tipo"] == "sim":
        lado = "sim"
    # el otro lado del mismo documento va a la misma ficha; si la ficha caducó, se empieza otra
    fid = ficha
    if fid:
        try:
            almacen.lados(fid)
        except KeyError:
            fid = ""
    if not fid:
        fid = almacen.nueva_ficha()
    request.state.actividad = (f"{resultado['tipo']} · {resultado.get('calidad', {}).get('nivel', '')} · "
                               f"foto {len(contenido) // 1024} KB · lectura {resultado.get('segundos', '?')} s"
                               + _motivos(resultado))
    almacen.guardar_lado(fid, lado, contenido, imagen.jpeg(recorte, 90), resultado)
    resultado.pop("_cajas", None)                    # (solo para aprender al enviar; no va al teléfono)
    resultado.pop("_clave", None)
    resultado["ficha"] = fid
    resultado["lado"] = lado
    resultado["imagen"] = _miniatura(recorte)
    resultado["combinado"] = almacen.combinar(fid)
    return resultado


@app.post("/api/guardar")
async def guardar(request: Request) -> dict[str, Any]:
    _comprobar(request)
    datos = await request.json()
    try:
        return almacen.guardar(str(datos.get("ficha", "")), dict(datos.get("campos") or {}), red.origen(request))
    except KeyError as e:
        raise HTTPException(404, str(e.args[0] if e.args else e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except OSError as e:
        raise HTTPException(500, f"No se pudo enviar a la dirección de envío (¿está encendido el equipo o la red?): "
                                 f"{e.strerror or e}") from e


@app.post("/api/vista_previa")
async def vista_previa(request: Request) -> dict[str, Any]:
    """Cómo quedará el PDF, antes de enviarlo (no guarda nada)."""
    _comprobar(request)
    datos = await request.json()
    try:
        paginas = await asyncio.to_thread(almacen.vista_previa, str(datos.get("ficha", "")),
                                          dict(datos.get("campos") or {}))
    except KeyError as e:
        raise HTTPException(404, str(e.args[0] if e.args else e)) from e
    return {"paginas": ["data:image/jpeg;base64," + base64.b64encode(p).decode() for p in paginas]}


@app.post("/api/pdf")
async def ver_pdf(request: Request) -> FileResponse:
    """El PDF de un registro guardado (la ruta va en el cuerpo, no en la dirección: lleva nombres)."""
    _comprobar(request)
    _solo_este_pc(request, "Los registros enviados solo se ven en el PC.")
    datos = await request.json()
    try:
        p = almacen.ruta_pdf_segura(str(datos.get("ruta", "")))
    except KeyError as e:
        raise HTTPException(404, str(e.args[0] if e.args else e)) from e
    return FileResponse(p, media_type="application/pdf", filename=p.name)


@app.post("/api/descartar")
async def descartar(request: Request) -> dict[str, Any]:
    _comprobar(request)
    datos = await request.json()
    almacen.descartar(str(datos.get("ficha", "")))
    return {"ok": True}


@app.get("/api/registros")
def registros(request: Request) -> list[dict[str, str]]:
    _comprobar(request)
    if not _es_este_pc(request):
        return []                                   # el teléfono no ve registros anteriores
    return almacen.ultimos(20)


@app.exception_handler(HTTPException)
async def error_http(_: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


# --------------------------------------------------------------- la página

@app.get("/")
def portada() -> FileResponse:
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/admin")
def panel_admin() -> FileResponse:
    return FileResponse(WEB / "admin.html", headers={"Cache-Control": "no-cache"})


@app.get("/sw.js")
def service_worker() -> FileResponse:
    return FileResponse(WEB / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=WEB), name="web")


# --------------------------------------------------------------- arranque

def _ips_locales() -> list[str]:
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))   # no envía nada: solo para saber la IP de salida
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))


def _qr_consola(texto: str) -> str:
    try:
        import numpy as np
        import zxingcpp
        m = np.asarray(zxingcpp.create_barcode(texto, zxingcpp.BarcodeFormat.QRCode).to_image(scale=1, add_quiet_zones=True)) < 128
    except Exception:  # noqa: BLE001
        return ""
    lineas = []
    for y in range(0, m.shape[0], 2):
        fila = ""
        for x in range(m.shape[1]):
            arriba = m[y, x]
            abajo = m[y + 1, x] if y + 1 < m.shape[0] else False
            # fondo claro, módulos oscuros (se lee mejor en una consola negra invirtiendo)
            fila += {(False, False): "█", (True, True): " ", (True, False): "▄", (False, True): "▀"}[(bool(arriba), bool(abajo))]
        lineas.append("  " + fila)
    return "\n".join(lineas)


async def _servir() -> None:
    cfg = almacen.leer_config()
    ips = _ips_locales()
    cert, llave = certificado.asegurar(ips)
    principal = next((ip for ip in ips if ip.startswith(("192.168.", "10."))), ips[0] if ips else "localhost")
    url_movil = f"https://{principal}:{cfg['puerto_https']}"
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n" + "=" * 64)
    print("  ESCÁNER DE DOCUMENTOS")
    print("=" * 64)
    print(f"  En este PC:      http://localhost:{cfg['puerto_local']}")
    for ip in ips:
        print(f"  En el móvil:     https://{ip}:{cfg['puerto_https']}")
    if cfg.get("pedir_clave"):
        print(f"\n  CLAVE DE ACCESO: {cfg['clave']}")
    print(f"  Envío a:         {cfg.get('carpeta') or '(sin dirección: ponla en http://localhost:8080 → Ajustes)'}")
    qr = _qr_consola(f"{url_movil}/#clave={cfg['clave']}" if cfg.get("pedir_clave") else f"{url_movil}/")
    if qr:
        print("\n  Escanea este código con la cámara del móvil (misma red WiFi):\n")
        print(qr)
    print("\n  El móvil avisará de que el certificado no es de confianza: es normal")
    print("  (es un certificado propio de este PC). Toca «Avanzado» → «Continuar».")
    print("  Para cerrar el servidor: Ctrl+C o cierra esta ventana.")
    print("=" * 64 + "\n")
    servidores = [
        uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=cfg["puerto_https"], ssl_certfile=str(cert),
                                      ssl_keyfile=str(llave), log_level="warning")),
        uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cfg["puerto_local"], log_level="warning")),
    ]
    basedatos.sincronizar_aparte()   # copia en PostgreSQL lo que falte
    almacen.actualizar_clientes()    # Excel de clientes al día
    ocr.precalentar()           # el OCR queda abierto y listo: el primer escaneo no espera a que arranque
    try:
        await asyncio.gather(*(s.serve() for s in servidores))
    finally:
        ocr.cerrar()


if __name__ == "__main__":
    asyncio.run(_servir())
