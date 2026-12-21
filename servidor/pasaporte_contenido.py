"""Los datos de la página del pasaporte sin etiquetas y sin la MRZ.

En las fotos reales las etiquetas («Apellidos / Surname / Nom») salen diminutas, en varios idiomas y sobre
un fondo con dibujos: el OCR casi nunca las lee. Los datos, en cambio, van en letra grande y se leen bien.
Y todos los pasaportes siguen la misma norma (OACI 9303), con los datos siempre en el mismo orden:

    número · apellidos · nombres · nacionalidad · fecha de nacimiento · sexo · lugar de nacimiento ·
    fecha de expedición · (autoridad) · fecha de vencimiento · (autoridad)

Así que cada dato se reconoce por su forma (una fecha, un número de pasaporte, una M o una F, un país)
y los que son texto libre (nombres, lugar, autoridad) por su sitio respecto a los anteriores:
  - las fechas: la más antigua es la de nacimiento, la más moderna la de vencimiento y la de en medio la
    de expedición;
  - la nacionalidad es el país escrito justo encima de la fecha de nacimiento; encima de ella, los nombres
    y encima de estos, los apellidos;
  - el lugar de nacimiento va entre la fecha de nacimiento y la de expedición;
  - la autoridad, a la derecha de la fecha de expedición o debajo de las fechas.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any
from statistics import median

import paises
from ocr import Lectura, Palabra
from textos import fecha_de, nombre_de, normalizar, sin_acentos

# palabras de los encabezados: nunca son un dato
ENCABEZADOS = {"PASAPORTE", "PASSPORT", "PASSEPORT", "PASSAPORTE", "PASSAPORTO", "REISEPASS", "REPUBLICA",
               "REPUBLIQUE", "REPUBBLICA", "REPUBLIC", "FEDERATIVA", "UNITED", "STATES", "THE", "OF", "SPECIMEN",
               "MUESTRA", "TIPO", "TYPE", "CODIGO", "CODE", "FIRMA", "SIGNATURE", "SIGNATURE DU TITULAIRE"}
SEXOS = {"M": "M", "F": "F", "H": "M", "X": "X"}


@dataclass
class Trozo:
    """Un trozo de renglón: palabras seguidas, sin un hueco grande entre ellas."""
    palabras: list[Palabra]

    @property
    def texto(self) -> str: return " ".join(p.t for p in self.palabras)
    @property
    def x(self) -> float: return min(p.x for p in self.palabras)
    @property
    def x1(self) -> float: return max(p.x1 for p in self.palabras)
    @property
    def cy(self) -> float: return median(p.cy for p in self.palabras)
    @property
    def h(self) -> float: return median(p.h for p in self.palabras)


def _trozos(lectura: Lectura) -> list[Trozo]:
    salida = []
    for linea in lectura.lineas:
        ps = sorted(linea, key=lambda p: p.x)
        actual: list[Palabra] = []
        for p in ps:
            if actual and p.x - actual[-1].x1 > 1.8 * max(p.h, actual[-1].h):
                salida.append(Trozo(actual))
                actual = []
            actual.append(p)
        if actual:
            salida.append(Trozo(actual))
    return salida


def _letras(t: str) -> str:
    return re.sub(r"[^A-Za-zÀ-ÿ]", "", t)


def _es_mrz(t: str) -> bool:
    junto = t.replace(" ", "")
    return "<<" in junto or (len(junto) >= 25 and sum(c.isdigit() for c in junto) >= 10
                             and re.fullmatch(r"[A-Z0-9<]+", junto.upper()) is not None)


def _minusculas(t: str) -> float:
    letras = _letras(t)
    return sum(c.islower() for c in letras) / len(letras) if letras else 0.0


def _es_encabezado(t: str) -> bool:
    palabras = normalizar(t).split()
    return bool(palabras) and all(p in ENCABEZADOS or len(p) <= 1 for p in palabras)


def _pais(t: str) -> str | None:
    """El código del país si el texto es un país o una nacionalidad («MEXICANA / MEXICAN» → MEX)."""
    if re.search(r"\d", t):
        return None
    for parte in re.split(r"\s*[/|]\s*", t):
        parte = re.sub(r"^(THE|LA|EL)\s+", "", normalizar(parte))
        if len(parte) >= 4:
            c = paises.codigo_de_texto(parte)
            if c:
                return c
    return None


def _fecha_y_resto(tr: Trozo) -> tuple[str | None, Trozo, list[Palabra]]:
    """La fecha del principio del trozo (solo sus palabras) y las que van detrás
    («16 GIU/JUN 2025 MINISTRO AFFARI ESTERI»)."""
    ps = tr.palabras
    for k in range(1, len(ps) + 1):
        f = fecha_de(" ".join(p.t for p in ps[:k]))
        if f:
            return f, Trozo(ps[:k]), ps[k:]
    return fecha_de(tr.texto), tr, []


def _numero(t: str) -> str | None:
    """Número de pasaporte: 6 a 9 letras y cifras, casi todo cifras (p. ej. «E12345678», «G00000000», «AB123456»)."""
    tok = t.upper().replace(" ", "")
    if re.fullmatch(r"[A-Z]{0,3}[0-9O]{6,9}", tok) and 7 <= len(tok) <= 9:
        letras = re.match(r"[A-Z]*", tok).group(0)
        if letras.endswith("O") and len(letras) > 1:
            letras = letras[:-1]
        return letras + tok[len(letras):].replace("O", "0")
    return None


def leer(lectura: Lectura, ids_etiquetas: set[int] | None = None) -> dict[str, Any]:
    ids_etiquetas = ids_etiquetas or set()
    trozos = [t for t in _trozos(lectura) if not _es_mrz(t.texto)]
    if not trozos:
        return {}
    # altura de la letra de los datos (grande, en mayúsculas); las etiquetas van más pequeñas
    altos = [t.h for t in trozos if len(_letras(t.texto) + re.sub(r"\D", "", t.texto)) >= 3 and _minusculas(t.texto) < 0.2]
    alto = median(altos) if altos else median(t.h for t in trozos)

    def es_etiqueta(t: Trozo) -> bool:
        if any(p.id in ids_etiquetas for p in t.palabras):
            return True
        return _minusculas(t.texto) > 0.4 and t.h < 0.85 * alto

    fechas: list[tuple[str, Trozo]] = []
    sexos: list[tuple[str, Trozo]] = []
    numeros: list[tuple[str, Trozo]] = []
    codigos: list[tuple[str, Trozo]] = []
    textos: list[Trozo] = []          # texto libre: candidatos a nombres, lugar, autoridad, país
    for t in trozos:
        if t.h < 0.6 * alto:
            continue
        # (una fecha nunca es una etiqueta, aunque vaya en minúsculas: «06 Nov /Nov 96»)
        f, solo_fecha, resto = _fecha_y_resto(t)
        if not f and es_etiqueta(t):
            continue
        if f:
            fechas.append((f, solo_fecha))
            if len(_letras(" ".join(p.t for p in resto))) >= 4:
                textos.append(Trozo(resto))
            continue
        toks = t.texto.replace("/", " / ").split()
        primero = normalizar(toks[0]) if toks else ""
        if primero in SEXOS and (len(toks) == 1 or toks[1] == "/" or len(_letras(" ".join(toks[1:]))) >= 3):
            sexos.append((SEXOS[primero], t))
            resto = [p for p in t.palabras[1:] if p.t != "/" and normalizar(p.t) not in SEXOS]
            if resto and len(_letras(" ".join(p.t for p in resto))) >= 3:
                textos.append(Trozo(resto))
            continue
        hecho = False
        for p in t.palabras:
            n = _numero(p.t)
            if n:
                numeros.append((n, t))
                hecho = True
            elif re.fullmatch(r"[A-Z]{3}", p.t) and paises.pais(p.t):
                codigos.append((p.t, t))
                hecho = len(t.palabras) == 1
        if hecho:
            continue
        # (en letra del tamaño de los datos es un dato aunque el OCR lo lea en minúsculas: «HAppy»)
        if len(_letras(t.texto)) >= 3 and (_minusculas(t.texto) < 0.5 or t.h >= 0.9 * alto):
            textos.append(t)

    datos: dict[str, str] = {}
    if numeros:
        # el que más se repite (suele estar impreso dos veces); a igualdad, el más largo
        cuenta: dict[str, int] = {}
        for n, _ in numeros:
            cuenta[n] = cuenta.get(n, 0) + 1
        datos["numero_documento"] = max(cuenta, key=lambda n: (cuenta[n], len(n)))

    # ---- fechas por orden
    unicas: dict[str, Trozo] = {}
    for f, t in fechas:
        if 1900 <= int(f[:4]) <= 2100:
            unicas.setdefault(f, t)
    orden = sorted(unicas)
    hoy = dt.date.today().isoformat()
    nac = exp = ven = None
    if len(orden) >= 3:
        nac, ven = orden[0], orden[-1]
        medio = [f for f in orden[1:-1] if f <= hoy]
        exp = _aniversario(medio, ven) or (medio[-1] if medio else None)
    elif len(orden) == 2:
        a, b = orden
        if _aniversario([a], b) and a >= f"{dt.date.today().year - 12}":
            exp, ven = a, b
        elif b <= hoy and a < f"{dt.date.today().year - 14}":
            # el vencimiento no se ha leído (tapado, un sello): la más moderna, ya pasada, es la expedición
            nac, exp = a, b
        else:
            nac, ven = a, b
    elif len(orden) == 1 and orden[0] < f"{dt.date.today().year - 14}":
        nac = orden[0]
    for clave, f in (("fecha_nacimiento", nac), ("fecha_expedicion", exp), ("fecha_vencimiento", ven)):
        if f:
            datos[clave] = f
    y_nac = unicas[nac].cy if nac else None
    y_exp = unicas[exp].cy if exp else None
    y_ven = unicas[ven].cy if ven else None

    # ---- sexo: la M o F suelta más cercana por debajo de la fecha de nacimiento
    if sexos:
        ref = y_nac if y_nac is not None else median(t.cy for _, t in sexos)
        datos["sexo"] = min(sexos, key=lambda s: abs(s[1].cy - ref) + (0 if s[1].cy >= ref - alto else 5 * alto))[0]

    # ---- nacionalidad: el país escrito justo encima de la fecha de nacimiento
    paises_txt = [(c, t) for t in textos if (c := _pais(t.texto))]
    nacionalidad = None
    if y_nac is not None:
        encima = [(c, t) for c, t in paises_txt if y_nac - 4 * alto < t.cy < y_nac - 0.3 * alto]
        if encima:
            nacionalidad = max(encima, key=lambda ct: ct[1].cy)
    elif paises_txt:
        nacionalidad = paises_txt[0] if len(paises_txt) == 1 else None
    if nacionalidad:
        datos["_nacionalidad_codigo"] = nacionalidad[0]
        datos["nacionalidad"] = nacionalidad[1].texto

    # ---- apellidos y nombres: los dos renglones de nombre que hay encima de la nacionalidad
    tope = nacionalidad[1].cy if nacionalidad else y_nac
    if tope is not None:
        # en la misma columna (alineados a la izquierda con la nacionalidad o la fecha de nacimiento): lo de la
        # columna de al lado («TERRE-NEUVE HTI», el lugar) no es un nombre
        x_col = nacionalidad[1].x if nacionalidad else unicas[nac].x
        nombres = [t for t in textos if t.cy < tope - 0.3 * alto and tope - t.cy < 10 * alto and abs(t.x - x_col) < 3 * alto
                   and not _es_encabezado(t.texto) and not _pais(t.texto) and nombre_de(t.texto)
                   and (_minusculas(t.texto) < 0.5 or t.h >= 0.9 * alto) and len(_letras(t.texto)) >= 2 and t.h >= 0.8 * alto
                   and max(len(w) for w in _letras_por_palabra(t.texto)) >= 3]
        nombres.sort(key=lambda t: t.cy)
        # renglones distintos (un mismo renglón partido en trozos se junta)
        filas: list[list[Trozo]] = []
        for t in nombres:
            if filas and abs(filas[-1][0].cy - t.cy) < 0.5 * alto:
                filas[-1].append(t)
            else:
                filas.append([t])
        filas = filas[-2:]
        texto_fila = lambda f: nombre_de(" ".join(t.texto for t in sorted(f, key=lambda t: t.x)))  # noqa: E731
        if len(filas) == 2:
            datos["apellidos"], datos["nombres"] = texto_fila(filas[0]), texto_fila(filas[1])
        # (con un renglón solo no se sabe si es el nombre o el apellido: que lo decidan las otras lecturas)

    # ---- país emisor: el código de 3 letras impreso (USA, MEX); si no, el país del encabezado
    if codigos:
        datos["_pais_codigo"] = min(codigos, key=lambda c: c[1].cy)[0]
    else:
        arriba = [(c, t) for c, t in paises_txt if tope is None or t.cy < tope - 2 * alto]
        if arriba:
            datos["_pais_codigo"] = min(arriba, key=lambda ct: ct[1].cy)[0]

    usados = {id(t) for t in textos if datos.get("apellidos") and nombre_de(t.texto) in (datos.get("apellidos"), datos.get("nombres"))}
    libres = [t for t in textos if id(t) not in usados and not _es_encabezado(t.texto)
              and (not nacionalidad or t is not nacionalidad[1]) and len(_letras(t.texto)) >= 3]

    # ---- lugar de nacimiento: entre la fecha de nacimiento y la de expedición (o la de vencimiento)
    hasta = y_exp if y_exp is not None else y_ven
    if y_nac is not None and hasta is not None:
        # (o en la columna de la derecha, a la altura de la fecha de nacimiento: pasaporte haitiano)
        x_nac = unicas[nac].x1
        lugar = [t for t in libres if t.cy < hasta - 0.3 * alto and not _pais_solo(t.texto, nacionalidad)
                 and (t.cy > y_nac + 0.3 * alto or (t.cy > y_nac - 0.6 * alto and t.x > x_nac + alto))]
        if lugar:
            # el primero que viene (detrás puede ir la autoridad); entre los de un mismo renglón, el más largo
            primero = min(t.cy for t in lugar if len(_letras(t.texto)) >= 4) if any(len(_letras(t.texto)) >= 4 for t in lugar) else None
            if primero is not None:
                fila = [t for t in lugar if abs(t.cy - primero) < 0.6 * alto]
                datos["lugar_nacimiento"] = max(fila, key=lambda t: len(_letras(t.texto))).texto

    # ---- autoridad: a la derecha de la fecha de expedición, o debajo de la última fecha
    if y_exp is not None:
        derecha = [t for t in libres if abs(t.cy - y_exp) < 0.6 * alto and t.x > unicas[exp].x1]
        if derecha:
            datos["autoridad"] = min(derecha, key=lambda t: t.x).texto
    if "autoridad" not in datos and (y_exp is not None or y_ven is not None):
        ultima = max(y for y in (y_exp, y_ven) if y is not None)
        debajo = [t for t in libres if ultima + 0.3 * alto < t.cy < ultima + 4 * alto and len(_letras(t.texto)) >= 6
                  and t.texto.upper() == t.texto]
        if debajo:
            datos["autoridad"] = min(debajo, key=lambda t: t.cy).texto
        elif y_exp is not None and y_ven is not None and y_ven > y_exp:
            entre = [t for t in libres if y_exp + 0.3 * alto < t.cy < y_ven - 0.3 * alto and len(_letras(t.texto)) >= 6
                     and t.texto.upper() == t.texto]
            if entre:
                datos["autoridad"] = min(entre, key=lambda t: t.cy).texto

    # ---- el sexo es una letra sola y el OCR casi nunca la devuelve: dónde buscarla por su forma
    # (junto a la nacionalidad, la fecha de nacimiento o justo debajo; a la izquierda o a la derecha)
    if "sexo" not in datos and y_nac is not None:
        arriba = nacionalidad[1].cy if nacionalidad else y_nac - 1.2 * alto
        derecha = max([t.x1 for t in textos] + [tr.x1 for _, tr in fechas])
        datos["_franja_sexo"] = (unicas[nac].x - 1.5 * alto, arriba - 0.9 * alto, derecha + 3 * alto,
                                 y_nac + 3.3 * alto, alto)
    return datos


def _letras_por_palabra(t: str) -> list[str]:
    return [_letras(w) for w in t.split()] or [""]


def _pais_solo(t: str, nacionalidad) -> bool:
    """El renglón es solo el país (repetido), no un lugar («GUADALAJARA, JALISCO» no lo es)."""
    c = _pais(t)
    return bool(c) and len(normalizar(t).split()) <= 4 and "," not in t


def _aniversario(fechas: list[str], vencimiento: str) -> str | None:
    """De las fechas, la que está a 5, 6 o 10 años justos del vencimiento (± 2 días)."""
    v = dt.date.fromisoformat(vencimiento)
    for f in reversed(fechas):
        d = dt.date.fromisoformat(f)
        for anios in (10, 5, 6):
            try:
                aniv = d.replace(year=d.year + anios)
            except ValueError:
                aniv = d.replace(year=d.year + anios, day=28)
            if abs((v - aniv).days) <= 2:
                return f
    return None


def sin_tildes(t: str) -> str:
    return sin_acentos(t).upper()
