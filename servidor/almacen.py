"""Configuración, escaneos en curso («fichas») y envío.

A la dirección de envío solo llega el PDF de cada cliente (con las fotos dentro). El registro general
(CSV y Excel) se queda en este PC, en la carpeta «registro» del proyecto."""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import re
import secrets
import shutil
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

from textos import fecha_legible, normalizar, sin_acentos

AQUI = Path(__file__).resolve().parent
CONFIG = AQUI / "config.json"
TEMPORAL = Path(tempfile.gettempdir()) / "escaneo_documentos"
REGISTRO = AQUI.parent / "registro"          # registro.csv / registro.xlsx (solo en este PC)
CADUCIDAD_FICHA = 3 * 3600   # un escaneo sin guardar se borra a las 3 horas

COLUMNAS = [
    ("fecha_registro", "Fecha de escaneo"), ("tipo", "Tipo de documento"), ("numero_cedula", "Número de cédula"),
    ("numero_documento", "Número de documento"), ("nombres", "Nombres"), ("apellidos", "Apellidos"),
    ("nombre_completo", "Nombre completo"), ("sexo", "Sexo"), ("fecha_nacimiento", "Fecha de nacimiento"),
    ("lugar_nacimiento", "Lugar de nacimiento"), ("nacionalidad", "Nacionalidad"), ("estado_civil", "Estado civil"),
    ("ocupacion", "Ocupación"), ("sangre", "Tipo de sangre"), ("fecha_vencimiento", "Fecha de vencimiento"),
    ("fecha_expedicion", "Fecha de expedición"), ("pais_emisor", "País emisor"), ("autoridad", "Autoridad"),
    ("iccid", "ICCID (SIM)"), ("pin", "PIN (SIM)"), ("puk", "PUK (SIM)"), ("mrz_valida", "MRZ válida"),
    ("corregidos", "Datos corregidos a mano"), ("dudosos", "Datos dudosos sin corregir"), ("origen", "Enviado desde"),
    ("pdf", "PDF"),
]

TIPOS_LEGIBLES = {"cedula_nueva": "Cédula (nueva)", "cedula_antigua": "Cédula (antigua)", "cedula_reverso": "Cédula",
                  "pasaporte": "Pasaporte", "sim": "SIM", "desconocido": "Otro"}

_cerrojo = threading.Lock()


# ------------------------------------------------------------------ configuración

def leer_config() -> dict[str, Any]:
    datos: dict[str, Any] = {}
    if CONFIG.exists():
        try:
            datos = json.loads(CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            datos = {}
    cambio = False
    if not re.fullmatch(r"\d{6}", str(datos.get("clave", ""))):
        datos["clave"] = f"{secrets.randbelow(10**6):06d}"
        cambio = True
    datos.setdefault("carpeta", "")
    datos.setdefault("pedir_clave", False)     # true: la app pide la clave de 6 dígitos para entrar
    datos.setdefault("puerto_https", 8443)
    datos.setdefault("puerto_local", 8080)
    # panel del administrador: la contraseña se guarda cifrada (nunca tal cual)
    if not datos.get("admin_hash"):
        datos["admin_sal"], datos["admin_hash"] = cifrar_contrasena(CONTRASENA_INICIAL)
        cambio = True
    datos.setdefault("admin_internet", False)     # el panel se abre solo desde este PC y la red de la oficina
    datos.setdefault("nombre_pdf", "fecha_tipo_nombre_numero")
    datos.setdefault("subcarpetas", "no")
    datos.setdefault("horas_fotos", 3)            # las fotos que no se llegan a enviar se borran a las N horas
    if cambio:
        guardar_config(datos)
    return datos


CONTRASENA_INICIAL = "123456789/admin"
NOMBRES_PDF = {"fecha_tipo_nombre_numero": "Fecha_Tipo_Nombre_Número", "numero_nombre": "Número_Nombre",
               "nombre_fecha": "Nombre_Fecha"}
SUBCARPETAS = {"no": "No, todos juntos", "mes": "Una por mes", "tipo": "Una por tipo de documento"}


def cifrar_contrasena(contrasena: str, sal: str | None = None) -> tuple[str, str]:
    sal = sal or secrets.token_hex(16)
    return sal, hashlib.pbkdf2_hmac("sha256", contrasena.encode(), bytes.fromhex(sal), 200_000).hex()


def contrasena_ok(contrasena: str) -> bool:
    cfg = leer_config()
    _, h = cifrar_contrasena(contrasena, cfg["admin_sal"])
    return secrets.compare_digest(h, cfg["admin_hash"])


def guardar_config(datos: dict[str, Any]) -> None:
    CONFIG.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")


def poner_carpeta(ruta: str) -> str:
    ruta = ruta.strip().strip('"')
    if not ruta:
        raise ValueError("Escribe la dirección de una carpeta (por ejemplo D:\\Registros o \\\\SERVIDOR\\Registros).")
    p = Path(ruta)
    if not p.is_absolute():
        raise ValueError("La dirección tiene que ser completa, por ejemplo D:\\Registros o \\\\SERVIDOR\\Registros")
    try:
        p.mkdir(parents=True, exist_ok=True)
        prueba = p / ".prueba_escritura"
        prueba.write_text("ok", encoding="utf-8")
        prueba.unlink()
    except OSError as e:
        raise ValueError(f"No se puede escribir en esa dirección: {e.strerror or e}") from e
    datos = leer_config()
    datos["carpeta"] = str(p)
    guardar_config(datos)
    return str(p)


# ------------------------------------------------------------------ fichas (escaneos sin guardar)

def _limpiar_viejas() -> None:
    if not TEMPORAL.exists():
        return
    ahora = time.time()
    try:
        caducidad = float(leer_config().get("horas_fotos", 3)) * 3600
    except (TypeError, ValueError):
        caducidad = CADUCIDAD_FICHA
    for d in TEMPORAL.iterdir():
        try:
            if d.is_dir() and ahora - d.stat().st_mtime > caducidad:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def nueva_ficha() -> str:
    _limpiar_viejas()
    fid = secrets.token_hex(8)
    (TEMPORAL / fid).mkdir(parents=True, exist_ok=True)
    return fid


def _dir_ficha(fid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{16}", fid or ""):
        raise KeyError("ficha no válida")
    d = TEMPORAL / fid
    if not d.is_dir():
        raise KeyError("Ese escaneo ya no existe (caducó o ya se guardó). Empieza de nuevo.")
    return d


def guardar_lado(fid: str, lado: str, original: bytes, recorte: bytes, resultado: dict[str, Any]) -> None:
    d = _dir_ficha(fid)
    (d / f"{lado}_original.jpg").write_bytes(original)
    (d / f"{lado}.jpg").write_bytes(recorte)
    (d / f"{lado}.json").write_text(json.dumps(resultado, ensure_ascii=False), encoding="utf-8")


def lados(fid: str) -> dict[str, dict[str, Any]]:
    d = _dir_ficha(fid)
    salida = {}
    for lado in ("frente", "reverso", "pagina", "sim"):
        f = d / f"{lado}.json"
        if f.exists():
            salida[lado] = json.loads(f.read_text(encoding="utf-8"))
    return salida


def descartar(fid: str) -> None:
    try:
        shutil.rmtree(_dir_ficha(fid), ignore_errors=True)
    except KeyError:
        pass


def _igual(a: str, b: str) -> bool:
    return normalizar(sin_acentos(str(a))) == normalizar(sin_acentos(str(b)))


def combinar(fid: str) -> dict[str, Any]:
    """Junta los datos de todos los lados escaneados (frente + reverso de la cédula).
    Si un dato del reverso (MRZ válida) no coincide con el del frente, se marca para revisar."""
    ls = lados(fid)
    principal = ls.get("frente") or ls.get("pagina") or ls.get("reverso") or ls.get("sim") or {}
    campos: dict[str, dict[str, Any]] = {k: dict(v) for k, v in (principal.get("campos") or {}).items()}
    tipo = principal.get("tipo", "desconocido")
    for nombre, r in ls.items():
        if r is principal:
            continue
        for k, v in (r.get("campos") or {}).items():
            actual = campos.get(k)
            if not actual or not actual.get("valor"):
                campos[k] = dict(v)
            elif v.get("valor") and not _igual(actual["valor"], v["valor"]) and not v.get("dudoso"):
                actual["dudoso"] = True
                actual["motivo"] = f"no coincide con el {nombre} ({v.get('mostrar') or v['valor']})"
    faltantes = []
    for lado_r in ls.values():
        for f in lado_r.get("faltantes") or []:
            if not campos.get(f["clave"], {}).get("valor") and f not in faltantes:
                faltantes.append(f)
    return {"tipo": tipo, "tipo_nombre": principal.get("tipo_nombre", ""), "campos": campos,
            "faltantes": faltantes, "lados": list(ls)}


# ------------------------------------------------------------------ guardar

def _seguro(texto: str, largo: int = 60) -> str:
    t = unicodedata.normalize("NFKD", texto)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^A-Za-z0-9Ññ\- ]+", "", t).strip()
    t = re.sub(r"\s+", "_", t)
    return t[:largo] or "SIN_NOMBRE"


def guardar(fid: str, campos_finales: dict[str, str], origen: str = "") -> dict[str, Any]:
    cfg = leer_config()
    if not cfg.get("carpeta"):
        raise ValueError("Todavía no hay dirección de envío: hay que ponerla en el PC (Ajustes).")
    raiz = Path(cfg["carpeta"])
    d = _dir_ficha(fid)
    ahora = dt.datetime.now()
    datos, nombre_dir, info = _armar(fid, campos_finales, ahora)
    finales, tipo, corregidos, dudosos, mrz_valida = (info[k] for k in ("finales", "tipo", "corregidos", "dudosos", "mrz_valida"))
    if cfg.get("subcarpetas") == "mes":
        raiz = raiz / ahora.strftime("%Y-%m")
    elif cfg.get("subcarpetas") == "tipo":
        raiz = raiz / _seguro(TIPOS_LEGIBLES.get(tipo, tipo), 30)
    raiz.mkdir(parents=True, exist_ok=True)
    import pdf  # noqa: PLC0415 (solo hace falta al guardar)
    # solo el PDF (las fotos van dentro); se escribe aparte y se renombra, para que nunca quede uno a medias
    ruta_pdf = raiz / f"{nombre_dir}.pdf"
    n = 2
    while ruta_pdf.exists():
        ruta_pdf = raiz / f"{nombre_dir}_{n}.pdf"
        n += 1
    temporal = d / "envio.pdf"
    pdf.crear(temporal, datos, d, archivo=ruta_pdf.stem)
    shutil.copyfile(temporal, ruta_pdf)
    try:                                             # copia para el panel del administrador (el bot se lleva el original)
        copia = copia_pdf(ahora.strftime("%d/%m/%Y %H:%M:%S"), ruta_pdf.name)
        copia.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(temporal, copia)
    except OSError:
        pass

    fila = {k: "" for k, _ in COLUMNAS}
    for k in fila:
        if k in finales:
            v = finales[k]
            fila[k] = fecha_legible(v) if k.startswith("fecha_") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else v
    fila.update({"fecha_registro": ahora.strftime("%d/%m/%Y %H:%M:%S"), "tipo": TIPOS_LEGIBLES.get(tipo, tipo),
                 "mrz_valida": mrz_valida, "corregidos": ", ".join(corregidos), "dudosos": ", ".join(dudosos),
                 "origen": origen, "pdf": str(ruta_pdf)})
    try:
        aviso = _registrar(REGISTRO, fila)
    except OSError as e:
        aviso = f"El PDF llegó, pero no se pudo anotar en el registro (Excel): {e.strerror or e}"
    try:                                             # copia en PostgreSQL (en segundo plano; si falla, se reintenta)
        import basedatos  # noqa: PLC0415
        basedatos.sincronizar_aparte()
    except Exception:  # noqa: BLE001
        pass
    try:                                             # aprender de lo que la persona ha revisado
        import aprendizaje  # noqa: PLC0415
        aprendizaje.aprender(lados(fid), finales, tipo, combinar(fid)["campos"])
    except Exception:  # noqa: BLE001 (aprender nunca puede impedir un envío)
        pass
    descartar(fid)                                   # fuera fotos y datos temporales
    return {"ok": True, "aviso": aviso}


def vista_previa(fid: str, campos_finales: dict[str, str]) -> list[bytes]:
    """El PDF tal como quedaría al enviar, en imágenes JPEG (una por página). No guarda nada en la carpeta de envío."""
    import pdf  # noqa: PLC0415
    import pymupdf  # noqa: PLC0415
    d = _dir_ficha(fid)
    datos, nombre_dir, _ = _armar(fid, campos_finales, dt.datetime.now())
    ruta = d / "previa.pdf"
    try:
        pdf.crear(ruta, datos, d, archivo=nombre_dir)   # con el nombre que tendrá: sale igual en el pie
        with pymupdf.open(ruta) as doc:
            return [p.get_pixmap(dpi=120).tobytes("jpeg", jpg_quality=82) for p in doc]
    finally:
        ruta.unlink(missing_ok=True)


def _armar(fid: str, campos_finales: dict[str, str], ahora: dt.datetime) -> tuple[dict[str, Any], str, dict[str, Any]]:
    """Los datos del registro y el nombre de su PDF."""
    combinado = combinar(fid)
    leidos = combinado["campos"]
    ls = lados(fid)

    # lo que la persona corrigió y lo que quedó dudoso sin tocar
    finales = {k: str(v).strip() for k, v in campos_finales.items() if v is not None}
    corregidos = [k for k, v in finales.items() if not _igual(v, (leidos.get(k) or {}).get("valor", ""))
                  and not _igual(v, (leidos.get(k) or {}).get("mostrar", ""))]
    dudosos = [k for k, c in leidos.items() if c.get("dudoso") and k not in corregidos and finales.get(k)]

    tipo = combinado["tipo"]
    numero = finales.get("numero_cedula") or finales.get("numero_documento") or finales.get("iccid") or ""
    persona = " ".join(x for x in (finales.get("apellidos"), finales.get("nombres")) if x) or finales.get("nombre_completo", "")
    fecha_txt = ahora.strftime("%Y-%m-%d_%H%M%S")
    persona_txt = _seguro(persona, 50) if persona else ""
    numero_txt = _seguro(numero, 25) if numero else ""
    forma = leer_config().get("nombre_pdf")
    if forma == "numero_nombre":
        partes = (numero_txt, persona_txt, "" if (numero_txt or persona_txt) else fecha_txt)
    elif forma == "nombre_fecha":
        partes = (persona_txt or numero_txt, fecha_txt)
    else:
        partes = (fecha_txt, _seguro(TIPOS_LEGIBLES.get(tipo, tipo), 20), persona_txt, numero_txt)
    nombre_dir = "_".join(x for x in partes if x)

    mrz_valida = ""
    for r in ls.values():
        if r.get("mrz"):
            mrz_valida = "Sí" if r["mrz"].get("valida") else "No"
    datos = {
        "fecha_registro": ahora.isoformat(timespec="seconds"),
        "tipo": tipo,
        "tipo_nombre": TIPOS_LEGIBLES.get(tipo, tipo),
        "datos": finales,
        "corregidos_a_mano": {k: {"leido": (leidos.get(k) or {}).get("valor", ""), "final": finales[k]} for k in corregidos},
        "dudosos_sin_corregir": {k: leidos[k].get("motivo", "") for k in dudosos},
        "lecturas": {lado: {"calidad": r.get("calidad"), "mrz": r.get("mrz"), "codigos": r.get("codigos"),
                             "texto_ocr": r.get("texto"), "campos_leidos": r.get("campos")} for lado, r in ls.items()},
    }
    return datos, nombre_dir, {"finales": finales, "tipo": tipo, "corregidos": corregidos, "dudosos": dudosos,
                               "mrz_valida": mrz_valida}


def copia_pdf(fecha_registro: str, nombre_pdf: str) -> Path:
    """Dónde se guarda la copia del PDF de un envío, en este PC (registro/pdf), para descargarlo desde el panel.
    El nombre lleva la fecha y hora del envío delante, para que dos envíos con el mismo nombre no se pisen."""
    m = re.fullmatch(r"(\d\d)/(\d\d)/(\d{4}) (\d\d):(\d\d):(\d\d)", fecha_registro.strip())
    prefijo = f"{m[3]}{m[2]}{m[1]}_{m[4]}{m[5]}{m[6]}_" if m else ""
    return REGISTRO / "pdf" / (prefijo + Path(nombre_pdf).name)


def ruta_pdf_segura(ruta: str) -> Path:
    """Un PDF enviado, solo si está dentro de la dirección de envío (para verlo desde el PC)."""
    raiz = leer_config().get("carpeta")
    if not raiz:
        raise KeyError("No hay carpeta elegida.")
    p = Path(ruta).resolve()
    if p.suffix.lower() != ".pdf" or not p.is_file() or not p.is_relative_to(Path(raiz).resolve()):
        raise KeyError("Ese PDF no existe.")
    return p


def _registrar(raiz: Path, fila: dict[str, str]) -> str:
    """Añade la fila al CSV (la fuente de verdad) y rehace el Excel a partir del CSV."""
    raiz.mkdir(parents=True, exist_ok=True)
    csv_ruta = raiz / "registro.csv"
    xlsx_ruta = raiz / "registro.xlsx"
    with _cerrojo:
        nuevo = not csv_ruta.exists()
        if not nuevo:
            _migrar_csv(csv_ruta)
        with open(csv_ruta, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            if nuevo:
                w.writerow([t for _, t in COLUMNAS])
            w.writerow([fila[k] for k, _ in COLUMNAS])
        _guardar_clientes(raiz)
        try:
            _excel(csv_ruta, xlsx_ruta)
        except PermissionError:
            return ("El Excel está abierto y no se pudo actualizar. Los datos sí quedaron en registro.csv; "
                    "el Excel se pondrá al día en el próximo guardado (ciérralo antes).")
    return ""


def _migrar_csv(csv_ruta: Path) -> None:
    """Si el CSV es de una versión anterior (otras columnas), se reescribe con las actuales."""
    titulos = [t for _, t in COLUMNAS]
    with open(csv_ruta, newline="", encoding="utf-8-sig") as f:
        crudas = list(csv.reader(f))
    if not crudas or crudas[0] == titulos:
        return
    filas = [dict(zip(crudas[0], r)) for r in crudas[1:]]
    copia = csv_ruta.with_name(f"registro_anterior_{dt.datetime.now():%Y%m%d%H%M%S}.csv")
    shutil.copy2(csv_ruta, copia)
    with open(csv_ruta, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(titulos)
        for fila in filas:
            w.writerow([fila.get(t, "") for t in titulos])


def _excel(csv_ruta: Path, xlsx_ruta: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    with open(csv_ruta, newline="", encoding="utf-8-sig") as f:
        filas = list(csv.reader(f))
    wb = Workbook()
    ws = wb.active
    ws.title = "Registro"
    for fila in filas:
        ws.append(fila)
    cab = Font(bold=True, color="FFFFFF")
    fondo = PatternFill("solid", fgColor="1F3A5F")
    for c in ws[1]:
        c.font = cab
        c.fill = fondo
        c.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    amarillo = PatternFill("solid", fgColor="FFF3C4")
    col_dudosos = [t for _, t in COLUMNAS].index("Datos dudosos sin corregir") + 1
    for fila in ws.iter_rows(min_row=2):
        if fila[col_dudosos - 1].value:
            for c in fila:
                c.fill = amarillo
    for i, _ in enumerate(filas[0] if filas else [], start=1):
        largo = max((len(str(f[i - 1])) for f in filas if len(f) >= i), default=10)
        ws.column_dimensions[get_column_letter(i)].width = min(max(12, largo + 2), 60)
    temporal = xlsx_ruta.with_suffix(".tmp.xlsx")
    wb.save(temporal)
    temporal.replace(xlsx_ruta)


# ------------------------------------------------------------------ Excel de clientes (solo lo bien leído)

def _cliente(r: dict[str, str]) -> tuple[str, ...] | None:
    """La fila del cliente (fecha, nombre, documento, número, SIM), o None si le falta alguno de los tres datos
    (nombre, número y SIM) o alguno quedó dudoso sin que nadie lo corrigiera."""
    r = {k: (v or "").strip() for k, v in r.items()}
    dudosos = {x.strip() for x in r["dudosos"].split(",")}
    if r["nombres"] and r["apellidos"]:
        nombre, usados = f"{r['nombres']} {r['apellidos']}", {"nombres", "apellidos"}
    else:
        nombre, usados = r["nombre_completo"], {"nombre_completo"}
    if r["tipo"].startswith("Cédula"):
        documento, campo = "Cédula", "numero_cedula"
        completo = len(re.sub(r"\D", "", r[campo])) == 11
    elif r["tipo"] == "Pasaporte":
        documento, campo = "Pasaporte", "numero_documento"
        completo = bool(r[campo])
    else:
        return None
    iccid = re.sub(r"\s", "", r["iccid"])
    if not nombre or not completo or not re.fullmatch(r"89\d{17,18}", iccid) or dudosos & (usados | {campo, "iccid"}):
        return None
    return r["fecha_registro"][:16], nombre, documento, r[campo], iccid


def excel_clientes(raiz: Path) -> bytes:
    """El Excel con los clientes de registro.csv que tienen los tres datos bien leídos."""
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    csv_ruta = raiz / "registro.csv"
    filas: list[tuple[str, ...]] = []
    if csv_ruta.exists():
        with open(csv_ruta, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                cliente = _cliente({k: r.get(t) or "" for k, t in COLUMNAS})
                if cliente:
                    filas.append(cliente)
    wb = Workbook()
    ws = wb.active
    ws.title = "Clientes"
    ws.append(["Fecha", "Nombre completo", "Documento", "Cédula / N.º de pasaporte", "SIM (ICCID)"])
    for c in ws[1]:
        c.font = Font(name="Arial", size=11, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3A5F")
        c.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 26
    raya = Border(bottom=Side(style="thin", color="D6DBE1"))
    for n, fila in enumerate(filas, start=2):
        ws.row_dimensions[n].height = 20
        for i, v in enumerate(fila, start=1):
            c = ws.cell(n, i, v)
            c.data_type = "s"            # siempre texto: ni fórmulas, ni los 19 números de la SIM redondeados
            c.number_format = "@"
            c.font = Font(name="Arial", size=11)
            c.border = raya
            c.alignment = Alignment(horizontal="left", vertical="center")
    ancho_nombre = max((len(f[1]) for f in filas), default=0) * 1.3 + 2
    for col, ancho in zip("ABCDE", (19, min(max(34, ancho_nombre), 60), 17, 30, 26)):
        ws.column_dimensions[col].width = ancho
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 9
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:1"
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _guardar_clientes(raiz: Path) -> None:
    """Rehace clientes.xlsx. Si está abierto en Excel no se puede: se pone al día en el siguiente envío o al arrancar."""
    try:
        temporal = raiz / "clientes.tmp.xlsx"
        temporal.write_bytes(excel_clientes(raiz))
        temporal.replace(raiz / "clientes.xlsx")
    except Exception:  # noqa: BLE001 (este Excel nunca puede impedir un envío)
        pass


def actualizar_clientes() -> None:
    """Al arrancar: crea clientes.xlsx o lo pone al día con lo que ya hay en el registro."""
    if (REGISTRO / "registro.csv").exists():
        with _cerrojo:
            _guardar_clientes(REGISTRO)


def ultimos(n: int = 15) -> list[dict[str, str]]:
    ruta = REGISTRO / "registro.csv"
    if not ruta.exists():
        return []
    with open(ruta, newline="", encoding="utf-8-sig") as f:
        filas = list(csv.DictReader(f))
    claves = {t: k for k, t in COLUMNAS}
    return [{claves.get(k, k): v for k, v in fila.items()} for fila in reversed(filas[-n:])]
