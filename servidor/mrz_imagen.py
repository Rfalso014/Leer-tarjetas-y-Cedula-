"""Leer la MRZ de la imagen aunque el OCR de Windows no la lea.

El OCR de Windows descarta cualquier palabra con «<<» (y la MRZ está llena de ellos).
Solución:
  1. Se buscan los renglones de la MRZ por su forma: 30, 36 o 44 caracteres sueltos,
     del mismo alto y a distancia fija (la letra de la MRZ es de ancho fijo).
  2. Se reconocen los «<» por su geometría (un ángulo que se abre a la derecha) y se borran.
  3. Lo que queda (letras y números) lo lee el OCR de Windows sin problema.
  4. Cada carácter va a su casilla según su posición: casilla = (x - x_primero) / paso.
"""

from __future__ import annotations

from bisect import insort
from statistics import median
from typing import Any

import cv2
import numpy as np
from PIL import Image

import ocr

LARGOS = (44, 36, 30)


def _es_chevron(m: np.ndarray) -> bool:
    """¿La mancha (máscara booleana recortada) es un «<»?"""
    h, w = m.shape
    if h < 5 or w < 3 or w > 1.4 * h:
        return False
    n = cv2.resize(m.astype(np.uint8) * 255, (24, 24), interpolation=cv2.INTER_AREA) > 100
    if n.mean() > 0.45 or n.mean() < 0.06:
        return False
    filas = np.arange(24)
    izq = n[:, :6]
    der = n[:, -6:]
    fi = filas[izq.any(axis=1)]
    fd = filas[der.any(axis=1)]
    if len(fi) == 0 or len(fd) == 0:
        return False
    # a la izquierda solo la punta, en el centro; a la derecha los dos brazos (arriba y abajo) y hueco en medio
    if fi.min() < 5 or fi.max() > 18:
        return False
    arriba = (fd < 8).any()
    abajo = (fd > 15).any()
    medio = der[9:15].sum()
    # el centro-derecha de un «<» está vacío (los brazos van por arriba y por abajo); un 4, una K… lo cruzan
    centro = n[9:15, 11:18].sum()
    return bool(arriba and abajo and medio <= 3 and centro <= 4)


def _componentes(tinta: np.ndarray) -> list[dict[str, Any]]:
    n, etiquetas, stats, _ = cv2.connectedComponentsWithStats(tinta.astype(np.uint8), 8)
    H = tinta.shape[0]
    comps = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if h < 8 or h > H * 0.12 or area < 12 or w > 4 * h:
            continue
        comps.append({"i": i, "x": int(x), "y": int(y), "w": int(w), "h": int(h), "cx": x + w / 2, "cy": y + h / 2})
    return comps, etiquetas


class _Fila(list):
    """Un renglón en construcción, con sus medianas al día (antes se recalculaban en cada comparación,
    y con el moiré de una pantalla había miles de manchas: tardaba segundos)."""
    def __init__(self, c: dict[str, Any]) -> None:
        super().__init__([c])
        self.cys = [c["cy"]]
        self.hs = [c["h"]]
        self.cy_max = c["cy"]
        self.h_max = c["h"]

    def poner(self, c: dict[str, Any]) -> None:
        self.append(c)
        insort(self.cys, c["cy"])
        insort(self.hs, c["h"])
        self.cy_max = max(self.cy_max, c["cy"])
        self.h_max = max(self.h_max, c["h"])

    @staticmethod
    def _mediana(v: list[float]) -> float:
        n = len(v)
        return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2

    def encaja(self, c: dict[str, Any]) -> bool:
        return abs(c["cy"] - self._mediana(self.cys)) < 0.45 * max(self._mediana(self.hs), c["h"])


def _renglones(comps: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    filas: list[_Fila] = []
    activas: list[_Fila] = []          # las que todavía pueden recibir manchas (en el mismo orden que filas)
    h_tope = max((c["h"] for c in comps), default=0)
    for c in sorted(comps, key=lambda c: c["cy"]):
        # las manchas llegan de arriba abajo: una fila que ya quedó muy por encima no recibe ninguna más
        activas = [f for f in activas if c["cy"] - f.cy_max <= 0.45 * max(f.h_max, h_tope)]
        for f in activas:
            if f.encaja(c):
                f.poner(c)
                break
        else:
            nueva = _Fila(c)
            filas.append(nueva)
            activas.append(nueva)
    salida = []
    for f in filas:
        f.sort(key=lambda c: c["x"])
        # se parte donde hay mucho hueco
        tramo = [f[0]]
        for a, b in zip(f, f[1:]):
            paso = median(q["h"] for q in tramo) * 0.75
            if b["x"] - (a["x"] + a["w"]) > 2.2 * paso:
                salida.append(tramo)
                tramo = []
            tramo.append(b)
        salida.append(tramo)
    return [s for s in salida if len(s) >= 22]


def _marcar_chevrones(renglon: list[dict[str, Any]], etiquetas: np.ndarray, paso: float) -> list[tuple[float, bool]]:
    """(centro x, es «<») de cada carácter del renglón; las manchas anchas («<<» pegados) se parten."""
    salida = []
    for c in renglon:
        m = etiquetas[c["y"]:c["y"] + c["h"], c["x"]:c["x"] + c["w"]] == c["i"]
        k = max(1, round(c["w"] / paso)) if c["w"] > 1.5 * paso else 1
        if k == 1:
            salida.append((c["cx"], _es_chevron(m)))
        else:
            ancho = c["w"] / k
            for j in range(k):
                trozo = m[:, int(j * ancho):int((j + 1) * ancho)]
                salida.append((c["x"] + (j + 0.5) * ancho, _es_chevron(trozo)))
    return salida


def buscar(img: Image.Image) -> list[dict[str, Any]]:
    """Los renglones que parecen MRZ, con sus caracteres y cuáles son «<».
    Prueba varias binarizaciones y devuelve la que encuentra un bloque MRZ más claro."""
    g = np.asarray(img.convert("L"))
    escala = 2000 / g.shape[1] if g.shape[1] < 1600 or g.shape[1] > 2600 else 1.0
    if escala != 1.0:
        g = cv2.resize(g, None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC if escala > 1 else cv2.INTER_AREA)
    mejores: list[dict[str, Any]] = []
    for bloque, c in ((31, 12), (51, 18), (21, 8)):
        tinta = cv2.adaptiveThreshold(cv2.GaussianBlur(g, (3, 3), 0), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                      cv2.THRESH_BINARY_INV, bloque, c) > 0
        comps, etiquetas = _componentes(tinta)
        candidatos = []
        for r in _renglones(comps):
            alto = median(q["h"] for q in r)
            # las motas (polvo, brillo, un trozo de letra) no son caracteres: correrían todas las casillas
            r = [q for q in r if q["h"] >= 0.5 * alto]
            if len(r) < 22:
                continue
            diffs = [b["cx"] - a["cx"] for a, b in zip(r, r[1:])]
            paso = median(diffs) if diffs else alto
            marcas = _marcar_chevrones(r, etiquetas, paso)
            chevrones = sum(1 for _, ch in marcas if ch)
            # un renglón sin «<» o con uno solo puede ser MRZ (la 2.ª línea del pasaporte, con el número
            # personal lleno, tiene 0 o 1): se guarda, pero solo cuenta si va justo debajo de uno con «<<»
            if chevrones < 2 and not 26 <= len(marcas) <= 60:
                continue
            candidatos.append({"comps": r, "marcas": marcas, "paso": paso, "alto": alto, "chevrones": chevrones,
                               "y0": min(q["y"] for q in r), "y1": max(q["y"] + q["h"] for q in r),
                               "x0": min(q["x"] for q in r), "x1": max(q["x"] + q["w"] for q in r)})
        if not candidatos:
            continue
        # el bloque MRZ: los últimos 2-3 renglones seguidos de largo parecido
        candidatos.sort(key=lambda c: c["y0"])
        bloques: list[list[dict[str, Any]]] = []
        for c in candidatos:
            debil = c["chevrones"] < 2
            if bloques and c["y0"] - bloques[-1][-1]["y1"] < 2.5 * c["alto"] and \
                    abs(len(c["marcas"]) - len(bloques[-1][-1]["marcas"])) <= 6 and \
                    (not debil or bloques[-1][-1]["chevrones"] >= 2):
                bloques[-1].append(c)
            elif not debil:                   # un renglón débil nunca empieza un bloque (sería texto normal)
                bloques.append([c])
        bloques = [b for b in bloques if len(b) >= 2]
        if not bloques:
            continue
        bloque_mrz = max(bloques, key=lambda b: (sum(c["chevrones"] for c in b), b[-1]["y1"]))[-3:]
        if len(bloque_mrz) == 3 and len(bloque_mrz[0]["marcas"]) > 38:
            bloque_mrz = bloque_mrz[-2:]
        puntos = sum(c["chevrones"] for c in bloque_mrz)
        if not mejores or puntos > mejores[0]["puntos"]:
            for c in bloque_mrz:
                c["tinta"] = tinta
                c["etiquetas"] = etiquetas
                c["puntos"] = puntos
            mejores = bloque_mrz
    return mejores


def _inclinacion(renglones: list[dict[str, Any]]) -> float:
    """Grados que están torcidos los renglones (por la recta de los centros de sus caracteres)."""
    angulos = []
    for r in renglones:
        cs = r["comps"]
        if len(cs) >= 8:
            x = np.array([c["cx"] for c in cs])
            y = np.array([c["cy"] for c in cs])
            if np.ptp(x) > 0:
                angulos.append(np.degrees(np.arctan(np.polyfit(x, y, 1)[0])))
    return float(median(angulos)) if angulos else 0.0


def _completos(renglones: list[dict[str, Any]]) -> float:
    """Cuánto se parecen los renglones a una MRZ entera (44, 36 o 30 caracteres por renglón)."""
    if not renglones:
        return 0.0
    largo = median(len(r["marcas"]) for r in renglones)
    return len(renglones) * min(1.0, largo / 44) + 0.01 * sum(r["chevrones"] for r in renglones)


def _tira_curva(g: np.ndarray, contorno: np.ndarray) -> np.ndarray | None:
    """El renglón siguiendo su propia curva: la hoja abierta del pasaporte se dobla y la línea no es
    recta (girar la foto entera no lo arregla: un extremo queda alto y el otro bajo). Se mide el centro
    del renglón en cada columna, se ajusta una parábola y se «plancha» la tira (alto de letra ≈ 48 px)."""
    x, y, w, h = cv2.boundingRect(contorno)
    mascara = np.zeros((h, w), np.uint8)
    cv2.drawContours(mascara, [contorno - [x, y]], -1, 1, -1)
    cuenta = mascara.sum(axis=0)
    if (cuenta > 0).sum() < 0.6 * w:
        return None
    alto = float(np.median(cuenta[cuenta > 0])) * 0.85           # la mancha cerrada es algo más alta que las letras
    if alto < 6:
        return None
    letra = 32                                                    # alto de letra con el que mejor se lee
    columnas = np.arange(w)
    centros = (mascara * np.arange(h)[:, None]).sum(axis=0) / np.maximum(cuenta, 1)
    buenas = cuenta > 0.5 * alto
    if buenas.sum() < 0.5 * w:
        return None
    coef = np.polyfit(columnas[buenas], centros[buenas], 2)
    f = letra / alto
    margen = alto                                                # un carácter de más a cada lado
    xs = np.arange(x - margen, x + w + margen, 1 / f, dtype=np.float32)
    ys_centro = (np.polyval(coef, np.clip(xs - x, 0, w - 1)) + y).astype(np.float32)
    dy = np.arange(-1.05 * alto, 1.05 * alto, 1 / f, dtype=np.float32)
    mapa_x = np.tile(xs, (len(dy), 1))
    mapa_y = ys_centro[None, :] + dy[:, None]
    return cv2.remap(g, mapa_x, mapa_y.astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT,
                     borderValue=255)


def _tiras(img: Image.Image) -> list[tuple[np.ndarray, float]]:
    """Los renglones de la MRZ como tiras enderezadas (imagen en gris, alto de letra ≈ 48 px).
    Se unen los caracteres de cada renglón en una mancha alargada; la MRZ son los 2 o 3 renglones
    más largos, seguidos y del mismo largo. Cada uno se endereza con su propio ángulo."""
    g = np.asarray(img.convert("L"))
    escala = 2000 / g.shape[1] if g.shape[1] < 1600 or g.shape[1] > 2600 else 1.0
    if escala != 1.0:
        g = cv2.resize(g, None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC if escala > 1 else cv2.INTER_AREA)
    H, W = g.shape
    tinta = cv2.adaptiveThreshold(cv2.GaussianBlur(g, (3, 3), 0), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                  cv2.THRESH_BINARY_INV, 31, 12)
    # solo manchas del tamaño de una letra: el borde de la hoja, la sombra de la mesa o una raya
    # pegados a la MRZ la convertirían en una sola mancha enorme
    n, etiquetas, stats, _ = cv2.connectedComponentsWithStats(tinta, 8)
    alto_max, ancho_max = 0.04 * H, 0.03 * W
    validas = (stats[:, cv2.CC_STAT_HEIGHT] <= alto_max) & (stats[:, cv2.CC_STAT_WIDTH] <= ancho_max) \
        & (stats[:, cv2.CC_STAT_HEIGHT] >= 6)
    validas[0] = False
    tinta = np.where(validas[etiquetas], 255, 0).astype(np.uint8)
    cerrado = cv2.morphologyEx(tinta, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, W // 55), 3)))
    cerrado = cv2.morphologyEx(cerrado, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 5)))
    contornos, _ = cv2.findContours(cerrado, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    lineas = []
    for c in contornos:
        caja = cv2.minAreaRect(c)
        (cx, cy), (w, h) = caja[0], (max(caja[1]), min(caja[1]))
        # el ángulo, del lado largo del rectángulo (lo que da OpenCV cambia de convenio según la versión)
        p = cv2.boxPoints(caja)
        lados = [p[(k + 1) % 4] - p[k] for k in range(2)]
        dx, dy = max(lados, key=lambda v: float(np.hypot(*v)))
        ang = float(np.degrees(np.arctan2(dy, dx)))
        if ang > 90:
            ang -= 180
        elif ang <= -90:
            ang += 180
        # (una línea curvada —la hoja del pasaporte se dobla— da un rectángulo algo más alto: se admite)
        if w < 0.35 * W or h < 12 or h > 0.1 * H or w / h < 9 or abs(ang) > 20:
            continue
        lineas.append({"cx": cx, "cy": cy, "w": w, "h": h, "ang": ang, "contorno": c})
    if len(lineas) < 2:
        return []
    lineas.sort(key=lambda l: l["cy"])
    # grupos de renglones seguidos y de largo parecido; la MRZ, el de renglones más largos
    grupos: list[list[dict[str, Any]]] = []
    for l in lineas:
        ult = grupos[-1][-1] if grupos else None
        if ult and l["cy"] - ult["cy"] < 3.2 * max(l["h"], ult["h"]) and 0.8 < l["w"] / ult["w"] < 1.25:
            grupos[-1].append(l)
        else:
            grupos.append([l])
    grupos = [gr for gr in grupos if len(gr) >= 2]
    if not grupos:
        return []
    grupo = max(grupos, key=lambda gr: (min(l["w"] for l in gr[-3:]), gr[-1]["cy"]))[-3:]
    if len(grupo) == 3 and abs(grupo[0]["w"] - grupo[1]["w"]) > 0.1 * grupo[1]["w"]:
        grupo = grupo[-2:]
    salida = []
    for l in grupo:
        curva = _tira_curva(g, l["contorno"]) if abs(l["ang"]) <= 8 else None
        if curva is not None:
            salida.append((curva, l["ang"]))
            continue
        M = cv2.getRotationMatrix2D((l["cx"], l["cy"]), l["ang"], 1.0)
        recto = cv2.warpAffine(g, M, (W, H), flags=cv2.INTER_CUBIC, borderValue=255)
        alto = l["h"] * 0.8                                   # la mancha cerrada es algo más alta que las letras
        y0, y1 = int(max(0, l["cy"] - 1.0 * l["h"])), int(min(H, l["cy"] + 1.0 * l["h"]))
        x0, x1 = int(max(0, l["cx"] - l["w"] / 2 - alto)), int(min(W, l["cx"] + l["w"] / 2 + alto))
        tira = recto[y0:y1, x0:x1]
        f = 48 / max(alto, 1)
        tira = cv2.resize(tira, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC)
        salida.append((tira, l["ang"]))
    return salida


def _mrz_enderezada(img: Image.Image) -> Image.Image | None:
    """Los renglones de la MRZ, cada uno enderezado, puestos sobre una hoja blanca como en el documento."""
    tiras = _tiras(img)
    # solo pasaportes y visados (2 renglones largos): con los 3 renglones cortos del reverso de la
    # cédula, medido con el simulador, lee peor que la imagen tal cual
    if len(tiras) != 2:
        return None
    ancho = max(t.shape[1] for t, _ in tiras) + 200
    hoja = np.full((900, max(ancho, 2000)), 255, np.uint8)
    y = 250
    for t, _ in tiras:
        hoja[y:y + t.shape[0], 100:100 + t.shape[1]] = t
        y += t.shape[0] - 10                      # renglones casi pegados, como en la MRZ
    return Image.fromarray(hoja)


def leer(img: Image.Image) -> list[list[str]]:
    """Lecturas candidatas de la MRZ (cada una, una lista de 2 o 3 líneas). Primero, la imagen tal cual;
    si así no cuadra, también la MRZ enderezada renglón a renglón (aguanta la foto torcida o en
    perspectiva, y los caracteres de un renglón largo que se salen de la línea)."""
    import mrz  # noqa: PLC0415
    lecturas = _leer_caracteres(img)
    votada = mrz.votar(lecturas) if lecturas else None
    if votada and (votada["valida"] or votada["formato"] == "TD1"):
        return lecturas
    recta = _mrz_enderezada(img)
    if recta is not None:
        lecturas = _leer_caracteres(recta) + lecturas
    return lecturas


def _leer_caracteres(img: Image.Image) -> list[list[str]]:
    renglones = buscar(img)
    if not renglones:
        return []
    n = len(renglones)
    total_chars = median(len(r["marcas"]) for r in renglones)
    if n == 3:
        largo = 30
    else:
        largo = min((44, 36), key=lambda L: abs(L - total_chars))
    pruebas = []
    info = []
    for r in renglones:
        tinta = r["tinta"]
        y0 = max(0, int(r["y0"] - 0.35 * r["alto"]))
        y1 = min(tinta.shape[0], int(r["y1"] + 0.35 * r["alto"]))
        x0 = max(0, int(r["x0"] - 1.5 * r["paso"]))
        x1 = min(tinta.shape[1], int(r["x1"] + 1.5 * r["paso"]))
        # imagen limpia: solo la tinta de los caracteres (sin motas ni «<<»)
        etq = r["etiquetas"][y0:y1, x0:x1]
        borrar = set()
        sueltos = []                      # «<» de uno en uno, en orden: (índice en comps, mancha)
        for j, c in enumerate(r["comps"]):
            m = r["etiquetas"][c["y"]:c["y"] + c["h"], c["x"]:c["x"] + c["w"]] == c["i"]
            if c["h"] < 0.5 * r["alto"]:
                borrar.add(c["i"])        # motas (polvo, brillo): al OCR le estorban
            elif c["w"] <= 1.5 * r["paso"] and _es_chevron(m):
                sueltos.append(j)
            elif c["w"] > 1.5 * r["paso"]:
                # varios «<» pegados: si todos los trozos lo son, se borra entero
                k = max(1, round(c["w"] / r["paso"]))
                ancho = c["w"] / k
                if all(_es_chevron(m[:, int(j2 * ancho):int((j2 + 1) * ancho)]) for j2 in range(k)):
                    borrar.add(c["i"])
        # Dos versiones del renglón, y votan las dos:
        #  · sin ningún «<» (el OCR de Windows descarta las palabras con «<<»);
        #  · dejando los «<» sueltos entre letras o números: hay renglones que el OCR solo lee así
        #    (p. ej. «…123456<012345», la 2.ª línea de un pasaporte con el número personal lleno), y otros
        #    que lee peor (un «<» deformado tras la «P» le hace saltarse la palabra).
        juntos = set(sueltos)
        pares = {r["comps"][j]["i"] for j in sueltos
                 if (j - 1 in juntos) or (j + 1 in juntos)
                 or any(r["comps"][v]["i"] in borrar and r["comps"][v]["w"] > 1.5 * r["paso"]
                        for v in (j - 1, j + 1) if 0 <= v < len(r["comps"]))}
        versiones = [borrar | {r["comps"][j]["i"] for j in sueltos}]
        if len(pares) < len(sueltos):
            versiones.append(borrar | pares)
        for v, quitar in enumerate(versiones):
            recorte = np.full((y1 - y0, x1 - x0), 255, np.uint8)
            recorte[np.isin(etq, list({c["i"] for c in r["comps"]} - quitar))] = 0
            # dos tamaños de letra (unos 44 y 64 px de alto), que es lo que mejor lee el OCR
            for alto_letra in (44, 64):
                f = alto_letra / max(r["alto"], 1)
                grande = cv2.resize(recorte, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC)
                lienzo = np.full((grande.shape[0] + 80, grande.shape[1] + 80), 255, np.uint8)
                lienzo[40:40 + grande.shape[0], 40:40 + grande.shape[1]] = grande
                info.append((id(r), (v, alto_letra), r, x0, f))
                pruebas.append((Image.fromarray(lienzo), "en-US", 1.0, "mrz"))
    lecturas = ocr.leer(pruebas)
    por_renglon: dict[int, dict[tuple[int, int], str]] = {}
    for (rid, clave, r, x0, f), l in zip(info, lecturas):
        por_renglon.setdefault(rid, {})[clave] = _reconstruir(r, l, x0, f, largo)
    # cada lectura candidata, un renglón de cada; si un renglón no tiene la 2.ª versión, se usa la 1.ª
    claves = sorted({k for d in por_renglon.values() for k in d})
    salida = [[por_renglon[id(r)].get(k) or por_renglon[id(r)][(0, k[1])] for r in renglones] for k in claves]
    return [s for s in salida if s]


def _sin_trozos(marcas: list[tuple[float, bool]]) -> list[tuple[float, bool]]:
    """Une las marcas demasiado juntas (un carácter partido en dos manchas cuenta como uno)."""
    if len(marcas) < 3:
        return marcas
    tipico = median(b[0] - a[0] for a, b in zip(marcas, marcas[1:]))
    salida = [marcas[0]]
    for x, ch in marcas[1:]:
        if x - salida[-1][0] < 0.55 * tipico:
            px, pch = salida.pop()
            salida.append(((px + x) / 2, pch and ch))
        else:
            salida.append((x, ch))
    return salida


def _reconstruir(r: dict[str, Any], lectura: ocr.Lectura, x0: int, f: float, largo: int) -> str:
    marcas = _sin_trozos(r["marcas"])
    primero, ultimo = marcas[0][0], marcas[-1][0]
    paso = (ultimo - primero) / max(largo - 1, 1)
    # Si hay justo una marca por casilla, cada carácter va en la suya aunque la foto esté en perspectiva
    # (las letras del lado lejano se ven más juntas y un reparto uniforme las corre una posición).
    if len(marcas) == largo:
        posiciones = np.array([x for x, _ in marcas])
    else:
        posiciones = primero + paso * np.arange(largo)
    casillas = ["?"] * largo
    def casilla(x: float) -> int:
        if x < primero - 0.5 * paso:
            return -1
        if x > ultimo + 0.5 * paso:
            return largo
        return int(np.argmin(np.abs(posiciones - x)))
    for x, es_ch in marcas:
        i = casilla(x)
        if 0 <= i < largo and es_ch:
            casillas[i] = "<"
    libres = sorted({casilla(x) for x, es_ch in marcas if not es_ch})
    for p in lectura.palabras:
        texto = "".join(ch for ch in p.t.upper() if ch.isalnum())
        if not texto:
            continue
        # coordenadas del OCR → coordenadas del renglón
        izq = (p.x - 40) / f + x0
        der = (p.x1 - 40) / f + x0
        dentro = [i for i in libres if 0 <= i < largo and izq - 0.5 * paso <= posiciones[i] <= der + 0.5 * paso]
        if 0 < len(dentro) - len(texto) <= 2:
            # sobra una casilla o dos en un extremo (un trozo de letra que el OCR no leyó): se quitan del
            # extremo que mejor encaja con dónde empieza y acaba la palabra
            ancho = (der - izq) / len(texto)
            def desajuste(tramo: list[int]) -> float:
                return abs(posiciones[tramo[0]] - (izq + ancho / 2)) + abs(posiciones[tramo[-1]] - (der - ancho / 2))
            dentro = min((dentro[k:k + len(texto)] for k in range(len(dentro) - len(texto) + 1)), key=desajuste)
        if len(dentro) == len(texto):
            for i, ch in zip(dentro, texto):
                if 0 <= i < largo:
                    casillas[i] = ch
        else:
            ancho = (der - izq) / len(texto)
            for k, ch in enumerate(texto):
                i = casilla(izq + (k + 0.5) * ancho)
                if 0 <= i < largo and casillas[i] != "<":
                    casillas[i] = ch
    return "".join(casillas)
