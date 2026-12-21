"""Leer un documento de una foto: lo encuentra, lo endereza, lo lee varias veces
con el OCR de Windows, vota cada dato y dice qué falta y qué hay que revisar.

    python lector.py <foto> [auto|cedula|pasaporte|sim]   → imprime el resultado en JSON
"""

from __future__ import annotations

import datetime as dt
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np
from PIL import Image, ImageFilter, ImageOps

import aprendizaje
import documentos
import imagen
import mrz
import mrz_imagen
import ocr
import paises
import pasaporte_contenido
from textos import (cedulas_en, corregir_cedula, fecha_de, fecha_legible, formato_cedula, luhn_ok, nombre_de, parecido,
                    sin_acentos, texto_de)

ETIQUETAS = {
    "numero_cedula": "Número de cédula", "numero_documento": "Número de documento", "nombres": "Nombres",
    "apellidos": "Apellidos", "nombre_completo": "Nombre completo", "nacionalidad": "Nacionalidad",
    "fecha_nacimiento": "Fecha de nacimiento", "lugar_nacimiento": "Lugar de nacimiento", "sexo": "Sexo",
    "estado_civil": "Estado civil", "ocupacion": "Ocupación", "sangre": "Tipo de sangre",
    "fecha_vencimiento": "Fecha de vencimiento", "fecha_expedicion": "Fecha de expedición",
    "pais_emisor": "País emisor", "autoridad": "Autoridad", "iccid": "ICCID (número de la SIM)",
}

ORDEN = list(ETIQUETAS)

REQUERIDOS = {
    "cedula_nueva": ["numero_cedula", "nombres", "apellidos", "nacionalidad", "fecha_nacimiento",
                     "lugar_nacimiento", "sexo", "estado_civil", "ocupacion", "fecha_vencimiento"],
    "cedula_antigua": ["numero_cedula", "nombre_completo", "nacionalidad", "fecha_nacimiento",
                       "lugar_nacimiento", "sexo", "estado_civil", "ocupacion", "fecha_vencimiento"],
    "pasaporte": ["numero_documento", "apellidos", "nombres", "nacionalidad", "fecha_nacimiento", "sexo",
                  "fecha_vencimiento", "pais_emisor"],
    "cedula_reverso": [],
    "sim": [],
    "desconocido": [],
}

NOMBRES_TIPO = {"cedula_nueva": "Cédula (modelo nuevo) · frente", "cedula_antigua": "Cédula (modelo antiguo) · frente",
                "cedula_reverso": "Cédula · reverso", "pasaporte": "Pasaporte", "sim": "Tarjeta SIM",
                "desconocido": "Documento no reconocido"}

# fotos de una pantalla: lado máximo de las lecturas y suavizado del moiré que queda
PANTALLA_LADO = 2000      # el contenido de una pantalla ya viene de una imagen pequeña: ampliar más solo agranda el moiré
PANTALLA_SUAVE = 1.0
PANTALLA_CONTRASTE = 1.0

_hilos = ThreadPoolExecutor(max_workers=8, thread_name_prefix="lector")

PERMITIDOS = {"cedula": {"cedula_nueva", "cedula_antigua", "cedula_reverso"}, "pasaporte": {"pasaporte"},
              "sim": {"sim"}}

# (idioma, preparación, lado largo en px). El orden importa: en un empate manda la primera.
VERSIONES = [
    ("es-ES", "gris", 2200),
    ("en-US", "gris", 2200),
    ("es-ES", "realce", 2800),
    ("es-ES", "rojo", 2200),
    ("en-US", "nitidez", 2800),
    ("en-US", "binaria", 2200),
]


def _preparar(img: Image.Image, como: str, pantalla: bool = False) -> Image.Image:
    if pantalla:
        # foto de una pantalla: todo parte del gris a partes iguales; el canal rojo solo traería el moiré
        img = imagen.gris_igual(img)
        if PANTALLA_SUAVE:
            img = img.filter(ImageFilter.GaussianBlur(PANTALLA_SUAVE))
        if PANTALLA_CONTRASTE:
            # la pantalla aclara los negros: se estira el contraste para que el texto fino y claro se vea
            img = ImageOps.autocontrast(img, cutoff=PANTALLA_CONTRASTE)
        if como == "rojo":
            return imagen.realzar(img.filter(ImageFilter.GaussianBlur(0.8)))
    if como == "realce":
        return imagen.realzar(img)
    if como == "rojo":
        return imagen.canal_rojo(img)
    if como == "nitidez":
        return imagen.nitidez_extra(img)
    if como == "binaria":
        return imagen.binarizar(img)
    return img.convert("L")


# ------------------------------------------------------------------ votación

def _votar_texto(valores: list[str]) -> tuple[str, int]:
    """El valor que más lecturas dan (comparando sin acentos); entre iguales, el que más se parece a los demás."""
    grupos: dict[str, list[str]] = defaultdict(list)
    for v in valores:
        grupos[sin_acentos(v)].append(v)
    def peso(k: str) -> tuple[int, float]:
        return len(grupos[k]), sum(parecido(k, sin_acentos(o)) for o in valores)
    clave = max(grupos, key=peso)
    variantes = Counter(grupos[clave]).most_common()
    # entre «MARÍA» y «MARIA», si hay empate, la que tiene acento (la lectura en español los pone)
    mejor = max(variantes, key=lambda x: (x[1], x[0] != sin_acentos(x[0])))[0]
    return mejor, len(grupos[clave])


def _campo(valor: str, votos: int, vistos: int, total: int, motivo: str = "", dudoso: bool | None = None) -> dict[str, Any]:
    if dudoso is None:
        dudoso = bool(motivo) or votos < 2 or votos < 0.5 * vistos
        if not motivo and dudoso:
            motivo = "solo lo leyó una lectura" if votos < 2 else "las lecturas no coinciden"
    return {"valor": valor, "votos": votos, "lecturas": total, "dudoso": dudoso, "motivo": motivo}


def _votar_cedula(candidatos: list[str], total: int) -> dict[str, Any] | None:
    if not candidatos:
        return None
    validos = [c for c in candidatos if luhn_ok(c)]
    if validos:
        conteo = Counter(validos).most_common()
        valor, votos = conteo[0]
        otros = [v for v, n in conteo[1:] if n >= votos]
        motivo = "hay lecturas con otro número válido" if otros else ""
        return _campo(formato_cedula(valor), votos, len(candidatos), total, motivo,
                      dudoso=bool(motivo) or votos < 2)
    # ninguna cuadra: voto dígito a dígito y, si aun así no cuadra, se corrige con el verificador
    votado = "".join(Counter(c[i] for c in candidatos).most_common(1)[0][0] for i in range(11))
    if luhn_ok(votado):
        return _campo(formato_cedula(votado), 0, len(candidatos), total, "armado dígito a dígito entre lecturas")
    opciones = corregir_cedula(votado)
    if len(opciones) == 1:
        return _campo(formato_cedula(opciones[0]), 0, len(candidatos), total,
                      f"corregido con el dígito verificador (se leyó {formato_cedula(votado)})")
    return _campo(formato_cedula(votado), 0, len(candidatos), total, "el dígito verificador no cuadra: revisa el número")


# ------------------------------------------------------------------ lectura principal

def leer_documento(contenido: bytes, tipo_pedido: str = "auto", guia: dict[str, Any] | None = None) -> tuple[dict[str, Any], Image.Image]:
    t0 = time.time()
    original = imagen.cargar(contenido)
    # Candidatas: el documento recortado y enderezado (si se encontraron sus bordes), lo que
    # había dentro del marco de la cámara y la foto entera. Se queda la que mejor se lee.
    bases: dict[str, Image.Image] = {}
    esquinas = imagen.detectar_documento(original)
    if esquinas is not None:
        bases["documento"] = imagen.enderezar(original, esquinas)
    recorte = imagen.recortar_guia(original, guia)
    if recorte is not None:
        bases["marco"] = recorte
    bases["foto"] = original
    # ¿foto de una pantalla? Entonces el gris se hace con R, G y B a partes iguales (anula el moiré)
    pantalla = imagen.es_pantalla(bases["marco"] if "marco" in bases else original)
    gris = imagen.gris_igual if pantalla else (lambda im: im.convert("L"))

    # 1) cuál se lee mejor y hacia dónde está girada. Todas las candidatas a la vez (el OCR las reparte
    #    entre sus procesos), y si la primera (el documento enderezado) se lee bien, manda esa
    def probar(pares: list[tuple[str, int]]) -> list[tuple[str, int, ocr.Lectura]]:
        pruebas = []
        for nombre, g in pares:
            img, esc = imagen.a_tamano(gris(imagen.girar(bases[nombre], g)), 1800)
            pruebas.append((img, "es-ES", esc, f"{nombre}-giro{g}"))
        return [(n, g, l) for (n, g), l in zip(pares, ocr.leer(pruebas))]
    def giros_de(img: Image.Image) -> list[int]:
        # una foto vertical del móvil suele traer el documento derecho (en horizontal, en medio): 0 primero
        return [0, 90, 270] if img.height > img.width * 1.05 else [0]
    nota = lambda r: documentos.puntuacion_orientacion(r[2])   # noqa: E731
    primero = next(iter(bases))
    resultados = probar([(n, g) for n in bases for g in giros_de(bases[n])])
    del_primero = [r for r in resultados if r[0] == primero]
    if max(map(nota, del_primero)) >= 8:
        resultados = del_primero
    elif max(map(nota, resultados)) < 8:
        nombre_mejor = max(resultados, key=nota)[0]
        probados = {g for n, g, _ in resultados if n == nombre_mejor}
        resultados += probar([(nombre_mejor, g) for g in (0, 180, 90, 270) if g not in probados])
    nombre_base, mejor_giro, mejor = max(resultados, key=nota)
    detectado = nombre_base == "documento"
    base = imagen.girar(bases[nombre_base], mejor_giro)
    inclinacion = float(mejor.angulo or 0)
    lecturas: list[ocr.Lectura] = []
    # el documento enderezado ya está recto (el ángulo que da Windows ahí no es fiable)
    if not detectado and 0.8 <= abs(inclinacion) <= 20:
        base = imagen.girar(base, inclinacion)
    else:
        inclinacion = 0.0
        lecturas.append(mejor)

    # 2) varias lecturas de la foto preparada de distinta forma. Mientras el OCR trabaja (en otros
    #    procesos), aquí se buscan la MRZ dibujada y los códigos de barras
    futura_mrz = _hilos.submit(mrz_imagen.leer, imagen.gris_igual(base) if pantalla else base)
    futuros_codigos = _hilos.submit(_codigos, base)
    def version(v: tuple[str, str, int]) -> tuple[Image.Image, str, float, str]:
        idioma, como, lado = v
        img, esc = imagen.a_tamano(_preparar(base, como, pantalla), min(lado, PANTALLA_LADO) if pantalla else lado)
        return img, idioma, esc, f"{idioma}-{como}-{lado}"
    versiones = list(_hilos.map(version, VERSIONES))
    lecturas = ocr.leer(versiones) + lecturas
    total = len(lecturas)

    # 3) la MRZ: primero la leída a partir de la imagen (el OCR de Windows se salta los «<<»),
    #    luego la que haya podido leer el OCR directamente
    lineas_mrz = futura_mrz.result()
    lineas_mrz += [mrz.lineas_de_lectura(l.texto.split("\n")) for l in lecturas]
    info_mrz = mrz.votar([ls for ls in lineas_mrz if len(ls) >= 2])
    # Si no cuadra, se prueba con las otras candidatas sin girar: la hoja del pasaporte se curva y
    # enderezar la foto entera por la inclinación media puede dejar la MRZ peor de lo que estaba
    if tipo_pedido != "sim" and not (info_mrz and info_mrz["valida"]):
        for nombre, otra in bases.items():
            if nombre == nombre_base and not inclinacion and not mejor_giro:
                continue
            otra = imagen.girar(otra, mejor_giro) if mejor_giro else otra
            mas = mrz_imagen.leer(imagen.gris_igual(otra) if pantalla else otra)
            if mas:
                lineas_mrz += mas
                nueva = mrz.votar([ls for ls in lineas_mrz if len(ls) >= 2])
                if nueva and (not info_mrz or nueva["valida"] or sum(nueva["controles"].values()) > sum(info_mrz["controles"].values())):
                    info_mrz = nueva
                if info_mrz and info_mrz["valida"]:
                    break
    if info_mrz and not any(info_mrz["controles"].values()):
        info_mrz = None   # ni un dígito de control cuadra: no era una MRZ

    # 4) qué documento es
    puntos: Counter[str] = Counter()
    for l in lecturas:
        t, p = documentos.clasificar(l)
        puntos[t] += p
    if info_mrz:
        puntos["pasaporte" if info_mrz.get("tipo", "").startswith("P") else "cedula_reverso"] += 10 * total
    permitidos = PERMITIDOS.get(tipo_pedido)
    candidatos = [(t, p) for t, p in puntos.most_common() if (not permitidos or t in permitidos) and p > 0]
    if candidatos:
        tipo = candidatos[0][0]
    elif tipo_pedido == "cedula":
        tipo = "cedula_nueva"
    elif tipo_pedido in ("pasaporte", "sim"):
        tipo = tipo_pedido
    else:
        tipo = "desconocido"

    # 5) los datos de cada lectura, y el voto
    extracciones = [documentos.extraer(tipo, l) for l in lecturas]
    campos: dict[str, dict[str, Any]] = {}
    por_clave: dict[str, list[str]] = defaultdict(list)
    for ex in extracciones:
        for k, v in ex.valores.items():
            por_clave[k].append(v)
    for k, valores in por_clave.items():
        if k == "numero_cedula" or k.startswith("_"):
            continue
        valor, votos = _votar_texto(valores)
        campos[k] = _campo(valor, votos, len(valores), total)
    numeros = [n for ex in extracciones for n in cedulas_en(ex.valores.get("numero_cedula", ""))]
    voto = _votar_cedula(numeros, total)
    if voto:
        campos["numero_cedula"] = voto

    if tipo == "cedula_antigua" and por_clave.get("_filas_nombre"):
        filas, votos = _votar_texto(por_clave["_filas_nombre"])
        partes = filas.split("|")
        sin_ancla = len(por_clave.get("_nombre_sin_ancla", [])) > len(por_clave["_filas_nombre"]) / 2
        campos["nombre_completo"] = _campo(" ".join(partes), votos, len(por_clave["_filas_nombre"]), total,
                                           "no se encontró la «fecha de expiración» para ubicar el nombre: compruébalo" if sin_ancla else "")
        if len(partes) >= 2:
            aviso = "la cédula antigua no separa nombres y apellidos: comprueba la división"
            campos["nombres"] = _campo(partes[0], votos, votos, total, aviso)
            campos["apellidos"] = _campo(" ".join(partes[1:]), votos, votos, total, aviso)
    if tipo == "cedula_nueva" and "nombres" in campos and "apellidos" in campos:
        n, a = campos["nombres"], campos["apellidos"]
        campos["nombre_completo"] = _campo(f"{n['valor']} {a['valor']}", min(n["votos"], a["votos"]), 0, total,
                                           dudoso=n["dudoso"] or a["dudoso"])

    # el sexo de la cédula nueva es una letra sola, que el OCR casi nunca devuelve: se mira su forma
    if tipo == "cedula_nueva" and not campos.get("sexo"):
        _sexo_por_forma(base, lecturas, campos, total)
    # el tipo de sangre (si la cédula lo trae) va al lado de una gota roja, detrás del estado civil
    if tipo == "cedula_nueva" and not campos.get("sangre"):
        _sangre_por_forma(base, lecturas, campos, total)

    # 5) los datos de la MRZ (pasaporte y reverso de la cédula)
    if info_mrz:
        _numero_impreso(info_mrz, lecturas)
        _nombres_impresos(info_mrz, lecturas)
        _aplicar_mrz(info_mrz, campos, total)
        if tipo == "pasaporte":
            _expedicion_por_descarte(info_mrz, lecturas, campos, total)
    if tipo == "pasaporte":
        _pasaporte_por_contenido(base, lecturas, extracciones, campos, total)
    # lo aprendido de envíos anteriores: datos que faltan, buscados donde suelen estar en este documento,
    # y palabras que el OCR suele leer mal (todo marcado en amarillo para comprobarlo)
    clave_doc = aprendizaje.clave(tipo, campos, (info_mrz or {}).get("pais_emisor"))
    aprendizaje.completar(tipo, clave_doc, campos, lecturas, base.width, base.height, total, REQUERIDOS.get(tipo, []))
    aprendizaje.corregir_palabras(campos)
    if tipo == "pasaporte":
        _paises_en_espanol(campos, (info_mrz or {}).get("pais_emisor"))

    # 6) códigos de barras / QR
    codigos = futuros_codigos.result() or _codigos(original)
    if tipo == "sim":
        _sim(campos, codigos, lecturas, total)
    for c in codigos:
        for n in cedulas_en(c["texto"]):
            if luhn_ok(n) and "numero_cedula" not in campos:
                campos["numero_cedula"] = _campo(formato_cedula(n), total, total, total, dudoso=False)

    # 7) calidad y qué falta
    zona = base
    ps = max(lecturas, key=lambda l: len(l.palabras)).palabras if lecturas else []
    if not detectado and len(ps) >= 5:
        # sin bordes, la zona útil es la que ocupa el texto (no la foto entera con el fondo)
        x0, y0 = min(p.x for p in ps), min(p.y for p in ps)
        x1, y1 = max(p.x1 for p in ps), max(p.y1 for p in ps)
        mx, my = (x1 - x0) * 0.04, (y1 - y0) * 0.04
        zona = base.crop((int(max(0, x0 - mx)), int(max(0, y0 - my)),
                          int(min(base.width, x1 + mx)), int(min(base.height, y1 + my))))
    cal = imagen.calidad(zona)
    cal["documento_detectado"] = detectado
    cal["origen"] = nombre_base
    cal["pantalla"] = pantalla
    cal["palabras"] = int(np.median([len(l.palabras) for l in lecturas])) if lecturas else 0
    requeridos = REQUERIDOS.get(tipo, [])
    faltantes = [k for k in requeridos if not campos.get(k, {}).get("valor")]
    cal.update(_evaluar(cal, faltantes, campos, tipo, info_mrz))

    salida_campos = {}
    for k in sorted(campos, key=lambda k: ORDEN.index(k) if k in ORDEN else 99):
        c = campos[k]
        c["etiqueta"] = ETIQUETAS.get(k, k)
        c["mostrar"] = fecha_legible(c["valor"]) if k.startswith("fecha_") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(c["valor"])) else c["valor"]
        c["requerido"] = k in requeridos
        salida_campos[k] = c

    resultado = {
        "tipo": tipo,
        "tipo_nombre": NOMBRES_TIPO.get(tipo, tipo),
        "campos": salida_campos,
        "faltantes": [{"clave": k, "etiqueta": ETIQUETAS.get(k, k)} for k in faltantes],
        "completo": not faltantes and (not info_mrz or info_mrz["valida"] or tipo not in ("pasaporte", "cedula_reverso")),
        "mrz": {k: info_mrz[k] for k in ("formato", "lineas", "valida", "controles", "votos", "lecturas")} if info_mrz else None,
        "codigos": codigos,
        "calidad": cal,
        "giro": mejor_giro,
        "inclinacion": round(inclinacion, 1),
        "texto": max(lecturas, key=lambda l: len(l.palabras)).texto if lecturas else "",
        "lecturas": total,
        "segundos": round(time.time() - t0, 1),
        # dónde está cada palabra (solo se guarda con el escaneo, para aprender al enviar; no va al teléfono)
        "_cajas": aprendizaje.cajas(max(lecturas, key=lambda l: len(l.palabras)), base.width, base.height) if lecturas else None,
        "_clave": clave_doc,
    }
    return resultado, base


def _sexo_por_forma(base: Image.Image, lecturas: list[ocr.Lectura], campos: dict[str, dict[str, Any]], total: int) -> None:
    import letra
    votos: Counter[str] = Counter()
    vistas = 0
    for l in lecturas:
        e = documentos.buscar_etiquetas(l)[0].get("SEXO")
        if e is None:
            continue
        vistas += 1
        s, _ = letra.sexo_bajo_etiqueta(base, e.x, e.y1, e.h)
        if s:
            votos[s] += 1
        if vistas >= 3:
            break
    if votos:
        s, n = votos.most_common(1)[0]
        dudoso = n < 2 or len(votos) > 1
        campos["sexo"] = _campo(s, n, vistas, total, "leído por la forma de la letra: compruébalo" if dudoso else "",
                                dudoso=dudoso)


def _sangre_por_forma(base: Image.Image, lecturas: list[ocr.Lectura], campos: dict[str, dict[str, Any]], total: int) -> None:
    import letra
    from textos import estado_civil_de
    votos: Counter[str] = Counter()
    vistas = 0
    for l in lecturas:
        caja = None
        for linea in l.lineas:
            for i, w in enumerate(linea):
                for k in (2, 1):                      # «UNIÓN LIBRE» son dos palabras
                    ps = linea[i:i + k]
                    if len(ps) == k and len(ps[0].t) >= 4 and estado_civil_de(" ".join(p.t for p in ps)) \
                            and parecido(sin_acentos(" ".join(p.t for p in ps)).upper(),
                                         estado_civil_de(" ".join(p.t for p in ps))) >= 0.8:
                        caja = (ps[-1].x1, min(p.y for p in ps), max(p.y1 for p in ps))
                        break
                if caja:
                    break
            if caja:
                break
        if caja is None:
            continue
        vistas += 1
        s, _ = letra.sangre_junto_a(base, *caja)
        if s:
            votos[s] += 1
        if vistas >= 3:
            break
    if votos:
        s, n = votos.most_common(1)[0]
        dudoso = n < 2 or len(votos) > 1
        campos["sangre"] = _campo(s, n, vistas, total, "leído por la forma de las letras: compruébalo" if dudoso else "",
                                  dudoso=dudoso)


def _numero_impreso(info: dict[str, Any], lecturas: list[ocr.Lectura]) -> None:
    """Si el OCR se come un carácter del número del pasaporte («YE30742<» en vez de «YE307442»), una vez
    de cada diez el número corto también cuadra con su dígito de control y la MRZ sale «válida». Si en la
    página está impreso el número entero (el corto con un carácter más) y también cuadra, se usa ese."""
    num = info.get("numero_documento") or ""
    lineas = info.get("lineas") or []
    if info.get("formato") != "TD3" or not num or len(num) >= 9 or len(lineas) < 2 or len(lineas[-1]) < 10:
        return
    control = lineas[-1][9]
    def contiene(largo: str, corto: str) -> bool:        # ¿corto sale de largo quitando caracteres?
        it = iter(largo)
        return all(c in it for c in corto)
    cuentas = Counter()
    for l in lecturas:
        for t in re.findall(r"\b[A-Z0-9]{%d,9}\b" % (len(num) + 1), sin_acentos(l.texto).upper()):
            if contiene(t, num) and mrz.digito_control(t.ljust(9, "<")) == control:
                cuentas[t] += 1
    if not cuentas:
        return
    bueno = max(cuentas, key=lambda t: (cuentas[t], -len(t)))
    info["numero_documento"] = bueno
    info["lineas"] = [*lineas[:-1], bueno.ljust(9, "<") + lineas[-1][9:]]


def _expedicion_por_descarte(info: dict[str, Any], lecturas: list[ocr.Lectura],
                             campos: dict[str, dict[str, Any]], total: int) -> None:
    """La fecha de expedición se busca por su etiqueta, que cambia con el idioma («DATA DE EXPEDIÇÃO»,
    «DATE DE DÉLIVRANCE»…). Sin etiqueta: en la página hay 3 fechas; la de nacimiento y la de vencimiento
    ya las da la MRZ, así que la que queda entre las dos (y no es futura) es la de expedición. Si además
    el pasaporte vence a los 5 o 10 años justos de esa fecha, es segura."""
    actual = campos.get("fecha_expedicion")
    if actual and actual.get("valor") and not actual.get("dudoso"):
        return
    nac, venc = info.get("fecha_nacimiento") or "", info.get("fecha_vencimiento") or ""
    if not (info.get("valida") and nac and venc):
        return
    hoy = time.strftime("%Y-%m-%d")
    cuentas = Counter()
    for l in lecturas:
        for r in l.texto.split("\n"):
            f = fecha_de(r)
            if f and nac < f < venc and f <= hoy:
                cuentas[f] += 1
    if not cuentas:
        return

    def aniversario(f: str) -> bool:
        d, v = dt.date.fromisoformat(f), dt.date.fromisoformat(venc)
        for anios in (5, 6, 10):
            try:
                base = d.replace(year=d.year + anios)
            except ValueError:      # 29 de febrero
                base = d.replace(year=d.year + anios, day=28)
            if abs((v - base).days) <= 2:
                return True
        return False

    mejor = max(cuentas, key=lambda f: (aniversario(f), cuentas[f]))
    campos["fecha_expedicion"] = _campo(mejor, max(2, cuentas[mejor]), 0, total, dudoso=not aniversario(mejor))


def _nombres_impresos(info: dict[str, Any], lecturas: list[ocr.Lectura]) -> None:
    """Los nombres de la MRZ no llevan dígito de control y a veces salen con un hueco («LI?MA») o sin el
    espacio entre dos apellidos («MEDEIROSLIMA»). Si el mismo nombre está impreso en la página, se usa
    el impreso: sirve para pasaportes de cualquier país, sin saber cómo se llaman sus etiquetas."""
    renglones = Counter()
    for l in lecturas:
        for r in l.texto.split("\n"):
            r = re.sub(r"[^A-Z ]", "", sin_acentos(r).upper()).strip()
            r = re.sub(r"\s+", " ", r)
            if len(r.replace(" ", "")) >= 3:
                renglones[r] += 1
    for clave in ("apellidos", "nombres"):
        v = info.get(clave) or ""
        if not v:
            continue
        # «?» = una letra sin leer (o una casilla de más); los espacios pueden faltar o sobrar
        letras = [c for c in v if c != " "]
        patron = re.compile("^" + " ?".join("[A-Z]?" if c == "?" else re.escape(c) for c in letras) + "$")
        cuadran = [r for r in renglones if patron.match(r)]
        if not cuadran:
            # una o dos letras perdidas (la foto corta el borde, un reflejo): el impreso casi igual
            junto = v.replace(" ", "").replace("?", "")
            cerca = [r for r in renglones if len(junto) >= 4 and 0 < len(r.replace(" ", "")) - len(junto) <= 2
                     and parecido(r.replace(" ", ""), junto) >= 0.85]
            if cerca:
                cuadran = [max(cerca, key=lambda r: (parecido(r.replace(" ", ""), junto), renglones[r]))]
        if not cuadran and "?" not in v:
            continue
        if cuadran:
            info[clave] = max(cuadran, key=lambda r: (renglones[r], r.count(" ")))
        else:
            info[clave] = re.sub(r"\s+", " ", v.replace("?", "")).strip()


def _pasaporte_por_contenido(base: Image.Image, lecturas: list[ocr.Lectura], extracciones: list[documentos.Extraccion],
                             campos: dict[str, dict[str, Any]], total: int) -> None:
    """Lo que falte (no hay MRZ, o no trae ese dato) se saca de los datos impresos por su forma y su orden,
    sin necesitar las etiquetas, que en las fotos casi nunca se leen (ver pasaporte_contenido.py)."""
    por: dict[str, list[Any]] = defaultdict(list)
    franjas = []
    for l, ex in zip(lecturas, extracciones):
        for k, v in pasaporte_contenido.leer(l, ex.ids_etiquetas).items():
            if k == "_franja_sexo":
                franjas.append((v, [(p.x, p.y, p.x1, p.y1) for p in l.palabras]))
            elif v:
                por[k].append(v)
    validar = {"apellidos": nombre_de, "nombres": nombre_de, "lugar_nacimiento": texto_de, "autoridad": texto_de,
               "numero_documento": lambda v: v, "sexo": lambda v: v}
    # lo que vino de una MRZ mal leída (no cuadra su dígito de control) cede ante lo impreso: «FICEIDER» en
    # la MRZ frente a «MICHNEIDER» bien impreso en la página
    def de_mrz_mala(k: str) -> bool:
        return (campos.get(k) or {}).get("motivo") == MRZ_MALA
    for k, vals in por.items():
        if k.startswith("_") or k == "nacionalidad" or ((campos.get(k) or {}).get("valor") and not de_mrz_mala(k)):
            continue
        vals = [x for x in (v if k.startswith("fecha_") else validar.get(k, texto_de)(v) for v in vals) if x]
        if vals:
            valor, votos = _votar_texto(vals)
            antes = (campos.get(k) or {}).get("valor")
            if antes and (votos < 2 or sin_acentos(str(antes)) == sin_acentos(str(valor))):
                continue
            campos[k] = _campo(valor, votos, len(vals), total, f"en las líneas <<< se leyó «{antes}»: compruébalo" if antes else "",
                               dudoso=True if antes else None)
            if antes and k in ("nombres", "apellidos") and de_mrz_mala("nombre_completo"):
                campos.pop("nombre_completo")
    if not (campos.get("sexo") or {}).get("valor") and franjas:
        import letra
        votos: Counter[str] = Counter()
        for franja, cajas in franjas[:3]:
            s, _ = letra.sexo_suelto(base, *franja, cajas)
            if s:
                votos[s] += 1
        if votos:
            s, n = votos.most_common(1)[0]
            campos["sexo"] = _campo(s, n, min(3, len(franjas)), total, "leído por la forma de la letra: compruébalo",
                                    dudoso=n < 2 or len(votos) > 1)
    sexo = (campos.get("sexo") or {}).get("valor")
    nac_actual = (campos.get("nacionalidad") or {}).get("valor")
    if por.get("_nacionalidad_codigo") and (not nac_actual or (de_mrz_mala("nacionalidad") and not paises.codigo_de_texto(str(nac_actual)))):
        cod, votos = _votar_texto(por["_nacionalidad_codigo"])
        campos["nacionalidad"] = _campo(paises.nacionalidad(cod, sexo) or cod, votos, len(por["_nacionalidad_codigo"]), total)
    if not (campos.get("pais_emisor") or {}).get("valor"):
        if por.get("_pais_codigo"):
            cod, votos = _votar_texto(por["_pais_codigo"])
            campos["pais_emisor"] = _campo(paises.pais(cod) or cod, votos, len(por["_pais_codigo"]), total)
        elif por.get("_nacionalidad_codigo"):
            cod, votos = _votar_texto(por["_nacionalidad_codigo"])
            campos["pais_emisor"] = _campo(paises.pais(cod) or cod, votos, len(por["_nacionalidad_codigo"]), total,
                                           "se supone el de la nacionalidad: compruébalo")
    if (campos.get("nombres") or {}).get("valor") and (campos.get("apellidos") or {}).get("valor") \
            and not (campos.get("nombre_completo") or {}).get("valor"):
        n, a = campos["nombres"], campos["apellidos"]
        campos["nombre_completo"] = _campo(f"{n['valor']} {a['valor']}", min(n["votos"], a["votos"]), 0, total,
                                           dudoso=n["dudoso"] or a["dudoso"])


def _paises_en_espanol(campos: dict[str, dict[str, Any]], emisor_mrz: str | None) -> None:
    """País y nacionalidad siempre en español, vengan de la MRZ o del texto impreso en otro idioma
    («BRASILEIRA» → «BRASILEÑA», «BRA» → «BRASIL»)."""
    sexo = (campos.get("sexo") or {}).get("valor")
    def codigo(v: str) -> str | None:
        return paises.codigo_de_texto(v) if not paises.pais(v) else v
    pais = campos.get("pais_emisor")
    emisor = paises.pais(emisor_mrz) and emisor_mrz
    if pais and pais.get("valor"):
        cod = codigo(pais["valor"])
        if cod and paises.pais(cod):
            pais["valor"] = paises.pais(cod)
            emisor = emisor or cod
    nac = campos.get("nacionalidad")
    if not (nac and nac.get("valor")):
        return
    v = sin_acentos(nac["valor"]).upper().strip()
    cod = codigo(v)
    if cod and paises.nacionalidad(cod, sexo):
        nac["valor"] = paises.nacionalidad(cod, sexo)
        return
    # no se entiende («HAITIENNE», «BR» a medio leer): si empieza como la del país emisor, es esa
    propia = paises.nacionalidad(emisor, sexo) if emisor else None
    if propia and len(v) >= 2 and sin_acentos(propia).startswith(v[:3]):
        nac.update(valor=propia, dudoso=True, motivo=f"se leyó «{nac['valor']}»")


MRZ_MALA = "el dígito de control de la MRZ no cuadra"


def _aplicar_mrz(info: dict[str, Any], campos: dict[str, dict[str, Any]], total: int) -> None:
    ctrl = info.get("controles", {})
    ok_general = info.get("valida", False)
    def poner(clave: str, valor: str | None, control: str | None = None) -> None:
        if not valor:
            return
        bien = ctrl.get(control, ok_general) if control else ok_general
        motivo = "" if bien else MRZ_MALA
        actual = campos.get(clave)
        if actual and not actual["dudoso"] and actual["valor"]:
            # el dato impreso ya es fiable: solo se avisa si no coincide
            if clave.startswith("fecha_") and actual["valor"] != valor and bien:
                actual.update(dudoso=True, motivo=f"no coincide con la MRZ ({fecha_legible(valor)})")
            elif clave in ("nombres", "apellidos") and ok_general:
                impreso = sin_acentos(actual["valor"]).replace(" ", "")
                if impreso != valor.replace(" ", "") and parecido(impreso, valor.replace(" ", "")) >= 0.75:
                    # una letra mal leída («ESMERIIN»): la MRZ, con su letra OCR-B, se lee mejor
                    actual.update(valor=valor, dudoso=True, motivo=f"se leyó «{actual['valor']}»; se usa el de la MRZ")
            return
        campos[clave] = _campo(valor, info.get("votos", 0) or 1, 1, total, motivo, dudoso=not bien)
    poner("numero_documento", info.get("numero_documento"), "numero_documento")
    # el país y la nacionalidad, con su nombre en español («BRA» → «BRASIL», «BRASILEÑA»)
    # (un código a medio leer, «J?M», no se usa: taparía el país leído en la parte impresa)
    def codigo(v: str | None) -> str | None:
        return v if v and re.fullmatch(r"[A-Z]{1,3}", v) else None
    poner("pais_emisor", paises.pais(info.get("pais_emisor")) or codigo(info.get("pais_emisor")))
    poner("apellidos", info.get("apellidos"))
    poner("nombres", info.get("nombres"))
    poner("nacionalidad", paises.nacionalidad(info.get("nacionalidad"), info.get("sexo")) or codigo(info.get("nacionalidad")))
    poner("fecha_nacimiento", info.get("fecha_nacimiento"), "fecha_nacimiento")
    poner("sexo", info.get("sexo"))
    poner("fecha_vencimiento", info.get("fecha_vencimiento"), "fecha_vencimiento")
    if info.get("apellidos") or info.get("nombres"):
        poner("nombre_completo", f"{info.get('nombres', '')} {info.get('apellidos', '')}".strip())
    # la cédula suele ir en el número personal (pasaporte) o en los datos opcionales (reverso)
    extra = (info.get("numero_personal") or "") + " " + (info.get("datos_opcionales") or "")
    for n in re.findall(r"\d{11}", extra.replace(" ", "")):
        if luhn_ok(n):
            poner("numero_cedula", formato_cedula(n))
            break


def _codigos(img: Image.Image) -> list[dict[str, str]]:
    try:
        import zxingcpp
    except ImportError:
        return []
    try:
        res = zxingcpp.read_barcodes(np.asarray(img.convert("RGB")))
    except Exception:  # noqa: BLE001
        return []
    return [{"formato": str(r.format).split(".")[-1], "texto": r.text} for r in res if r.text]


def _sim(campos: dict[str, dict[str, Any]], codigos: list[dict[str, str]], lecturas: list[ocr.Lectura], total: int) -> None:
    """Provisional: el ICCID (89 + 17-18 dígitos). Qué datos sacar de la SIM está por definir."""
    vistos = []
    for c in codigos:
        vistos += re.findall(r"89\d{17,18}", c["texto"])
    if vistos:
        campos["iccid"] = _campo(Counter(vistos).most_common(1)[0][0], total, total, total, dudoso=False)
        return
    for l in lecturas:
        vistos += re.findall(r"89\d{17,18}", re.sub(r"[\s-]", "", l.texto))
    if vistos:
        v, n = Counter(vistos).most_common(1)[0]
        campos["iccid"] = _campo(v, n, len(vistos), total)


def _evaluar(cal: dict[str, Any], faltantes: list[str], campos: dict[str, dict[str, Any]], tipo: str,
             info_mrz: dict[str, Any] | None) -> dict[str, Any]:
    """Nivel (buena / revisar / repetir) y los mensajes para la persona."""
    errores, avisos = [], []
    mrz_bien = bool(info_mrz and info_mrz["valida"])
    if cal["ancho_px"] < 650 and not mrz_bien:
        # si aun así se leyó todo, no hace falta repetirla: basta con revisar
        (errores if faltantes else avisos).append("La foto tiene muy poca resolución: acerca más el teléfono al documento.")
    elif cal["ancho_px"] < 1000 and not mrz_bien:
        # (con la MRZ entera y bien, los datos ya están comprobados: no hace falta repetir por esto)
        avisos.append("Resolución justa: si puedes, acerca un poco más el teléfono.")
    if cal["nitidez"] < 40:
        errores.append("La foto está borrosa: aleja un poco el teléfono (un palmo, para que pueda enfocar), "
                       "no te muevas y espera a que el marco se ponga verde.")
    elif cal["nitidez"] < 90:
        avisos.append("La foto no está del todo nítida.")
    if cal["brillo"] < 60:
        errores.append("Hay poca luz: busca un sitio más iluminado o enciende la linterna.")
    elif cal["brillo"] > 225:
        avisos.append("Hay demasiada luz: la foto sale muy clara.")
    if cal["reflejo_zona"] > 0.35:
        errores.append("Hay un reflejo fuerte sobre el documento: inclínalo un poco o apaga el flash.")
    elif cal["reflejo_zona"] > 0.15:
        avisos.append("Hay algo de reflejo sobre el documento.")
    # (con la MRZ entera y bien, da igual: en el pasaporte abierto el borde de arriba es el pliegue y casi nunca se ve)
    if not cal["documento_detectado"] and not (info_mrz and info_mrz["valida"]):
        avisos.append("No se distinguen bien los bordes del documento: ponlo sobre un fondo liso y oscuro, entero dentro del marco.")
    if cal["palabras"] < 8 and not (info_mrz and info_mrz["valida"]):
        errores.append("Casi no se pudo leer texto en la foto.")
    if tipo == "desconocido":
        errores.append("No se reconoce el documento: comprueba que sea una cédula, un pasaporte o una SIM y que se vea entero.")
    if faltantes:
        nombres = ", ".join(ETIQUETAS.get(k, k).lower() for k in faltantes)
        (errores if len(faltantes) >= 2 or "numero" in "".join(faltantes) else avisos).append(f"No se pudo leer: {nombres}.")
    if info_mrz and not info_mrz["valida"]:
        avisos.append("La zona MRZ (las líneas con <<<) no cuadra del todo: revisa los datos marcados.")
    # sin la MRZ el pasaporte se lee igual (por los datos impresos); solo si falta algo se recuerda que ayuda
    if tipo in ("pasaporte",) and not info_mrz and faltantes:
        avisos.append("Si puedes, que salgan también las 2 líneas <<< de abajo: ayudan a leer los datos.")
    venc = (campos.get("fecha_vencimiento") or {}).get("valor", "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(venc)) and venc < time.strftime("%Y-%m-%d"):
        avisos.append(f"El documento está vencido (venció el {fecha_legible(venc)}).")
    dudosos = [k for k, c in campos.items() if c.get("dudoso")]
    if dudosos:
        avisos.append(f"Revisa los datos marcados en amarillo ({len(dudosos)}).")
    nivel = "repetir" if errores else ("revisar" if avisos else "buena")
    return {"nivel": nivel, "errores": errores, "avisos": avisos}


if __name__ == "__main__":
    import json
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    with open(sys.argv[1], "rb") as f:
        r, _ = leer_documento(f.read(), sys.argv[2] if len(sys.argv) > 2 else "auto")
    print(json.dumps(r, ensure_ascii=False, indent=1))
