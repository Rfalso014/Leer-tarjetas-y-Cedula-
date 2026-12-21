"""Leer letras sueltas por su forma: el sexo («M»/«F») y el tipo de sangre («A+», «AB-»…) de la cédula nueva.

El OCR de Windows descarta casi siempre un texto de una o dos letras, así que se busca la tinta donde
debe estar el dato y se compara cada mancha con letras dibujadas con varias fuentes.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FUENTES = [Path(r"C:\Windows\Fonts") / n for n in ("arial.ttf", "arialbd.ttf", "arialn.ttf", "segoeui.ttf", "tahoma.ttf")]
TAM = 48


@lru_cache(maxsize=None)
def _plantillas(letras: str = "MF") -> dict[str, list[np.ndarray]]:
    salida: dict[str, list[np.ndarray]] = {c: [] for c in letras}
    for ruta in FUENTES:
        if not ruta.exists():
            continue
        f = ImageFont.truetype(str(ruta), 120)
        for letra in salida:
            im = Image.new("L", (160, 160), 0)
            ImageDraw.Draw(im).text((20, 0), letra, font=f, fill=255)
            a = np.asarray(im)
            ys, xs = np.nonzero(a > 127)
            recorte = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
            salida[letra].append(cv2.resize(recorte, (TAM, TAM), interpolation=cv2.INTER_AREA) > 127)
    return salida


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    union = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / union) if union else 0.0


def sexo_bajo_etiqueta(img: Image.Image, x: float, y1: float, h: float) -> tuple[str | None, float]:
    """(«M»/«F» o None, confianza 0-1). (x, y1, h): izquierda, borde inferior y alto de la etiqueta «Sexo»."""
    g = np.asarray(img.convert("L"))
    H, W = g.shape
    x0, x1 = int(max(0, x - 0.8 * h)), int(min(W, x + 7 * h))
    ya, yb = int(max(0, y1 + 0.05 * h)), int(min(H, y1 + 4.5 * h))
    if x1 - x0 < 4 or yb - ya < 4:
        return None, 0.0
    zona = g[ya:yb, x0:x1]
    escala = 40 / max(h, 1)            # la etiqueta a ~40 px de alto: los umbrales no dependen del tamaño
    zona = cv2.resize(zona, None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC)
    zona = cv2.GaussianBlur(zona, (3, 3), 0)
    tinta = cv2.adaptiveThreshold(zona, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 61, 18)
    n, etiquetas, stats, _ = cv2.connectedComponentsWithStats(tinta, connectivity=8)
    hh = 40
    candidatas = []
    for i in range(1, n):
        cx, cy, cw, ch, area = stats[i]
        if not (0.9 * hh <= ch <= 3.6 * hh and 0.35 * ch <= cw <= 1.8 * ch and area >= 0.12 * cw * ch):
            continue
        if cx > 3.5 * hh:              # la letra va alineada con la etiqueta, no a la derecha del todo
            continue
        candidatas.append((cy, cx, i, cw, ch))
    if not candidatas:
        return None, 0.0
    _, cx, i, cw, ch = min(candidatas)          # la primera desde arriba
    cy = stats[i][1]
    mascara = (etiquetas[cy:cy + ch, cx:cx + cw] == i).astype(np.uint8) * 255
    m = cv2.resize(mascara, (TAM, TAM), interpolation=cv2.INTER_AREA) > 127
    puntos = {k: max(_iou(m, p) for p in ps) for k, ps in _plantillas().items()}
    mejor = max(puntos, key=puntos.get)
    otro = min(puntos.values())
    confianza = puntos[mejor] - otro
    if puntos[mejor] < 0.45 or confianza < 0.12:
        return None, confianza
    return mejor, confianza


def sexo_suelto(img: Image.Image, x0: float, ya: float, x1: float, yb: float, alto: float,
                cajas: list[tuple[float, float, float, float]]) -> tuple[str | None, float]:
    """Pasaporte: una M o una F suelta (sin letras al lado) dentro del rectángulo. El OCR casi nunca devuelve
    una letra sola. `alto`: alto de la letra de los datos; `cajas`: las palabras que el OCR sí leyó (x, y, x1, y1),
    que no pueden ser. Devuelve («M»/«F» o None, confianza)."""
    g = np.asarray(img.convert("L"))
    H, W = g.shape
    x0, x1 = int(max(0, x0)), int(min(W, x1))
    ya, yb = int(max(0, ya)), int(min(H, yb))
    if x1 - x0 < 4 or yb - ya < 4 or alto <= 2:
        return None, 0.0
    escala = 40 / alto
    zona = cv2.resize(g[ya:yb, x0:x1], None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC)
    zona = cv2.GaussianBlur(zona, (3, 3), 0)
    tinta = cv2.adaptiveThreshold(zona, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 61, 18)
    n, etiquetas, stats, _ = cv2.connectedComponentsWithStats(tinta, connectivity=8)
    hh = 40
    def leida(cx: float, cy: float) -> bool:     # (en píxeles de la imagen)
        return any(a <= cx <= c and b <= cy <= d for a, b, c, d in cajas)
    trozos = [tuple(stats[i]) + (i,) for i in range(1, n) if stats[i][3] >= 0.45 * hh]
    mejor: tuple[str | None, float] = (None, 0.0)
    for cx, cy, cw, ch, area, i in trozos:
        if not (0.7 * hh <= ch <= 1.45 * hh and 0.4 * ch <= cw <= 1.4 * ch and area >= 0.12 * cw * ch):
            continue
        if leida(x0 + (cx + cw / 2) / escala, ya + (cy + ch / 2) / escala):
            continue
        # suelta: ninguna otra mancha del tamaño de una letra pegada a los lados en el mismo renglón
        vecina = any(j != i and abs((ox + ow / 2) - (cx + cw / 2)) < cw / 2 + ow / 2 + 0.9 * hh
                     and min(cy + ch, oy + oh) - max(cy, oy) > 0.4 * ch
                     for ox, oy, ow, oh, _, j in trozos)
        if vecina:
            continue
        mascara = (etiquetas[cy:cy + ch, cx:cx + cw] == i).astype(np.uint8) * 255
        m = cv2.resize(mascara, (TAM, TAM), interpolation=cv2.INTER_AREA) > 127
        puntos = {k: max(_iou(m, p) for p in ps) for k, ps in _plantillas().items()}
        letra = max(puntos, key=puntos.get)
        confianza = puntos[letra] - min(puntos.values())
        if puntos[letra] >= 0.5 and confianza >= 0.15 and confianza > mejor[1]:
            mejor = (letra, confianza)
    return mejor


def _sin_rojo(rgb: np.ndarray) -> np.ndarray:
    """Gris con lo rojo (la gota) pasado a blanco."""
    a = rgb.astype(int)
    rojo = (a[..., 0] > 110) & (a[..., 0] - a[..., 1] > 50) & (a[..., 0] - a[..., 2] > 35)
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    g[cv2.dilate(rojo.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0] = 255
    return g


def sangre_junto_a(img: Image.Image, x1: float, y: float, y1: float) -> tuple[str | None, float]:
    """Tipo de sangre de la cédula nueva: va a la derecha del estado civil, detrás de una gota roja.
    (x1, y, y1): borde derecho, arriba y abajo de la palabra del estado civil. Devuelve (tipo o None, confianza)."""
    rgb = np.asarray(img.convert("RGB"))
    H, W = rgb.shape[:2]
    h = max(4.0, y1 - y)
    xa, xb = int(min(W, x1 + 0.2 * h)), int(min(W, x1 + 9 * h))
    ya, yb = int(max(0, y - 0.6 * h)), int(min(H, y1 + 0.6 * h))
    if xb - xa < 3 * h or yb - ya < h:
        return None, 0.0
    escala = 40 / h                     # las mayúsculas a ~40 px de alto
    g = _sin_rojo(rgb[ya:yb, xa:xb])
    g = cv2.resize(g, None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC)
    g = cv2.GaussianBlur(g, (3, 3), 0)
    tinta = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 61, 18)
    n, etiquetas, stats, _ = cv2.connectedComponentsWithStats(tinta, connectivity=8)
    centro = tinta.shape[0] / 2
    piezas = []
    for i in range(1, n):
        cx, cy, cw, ch, area = stats[i]
        if abs(cy + ch / 2 - centro) > 22 or cw < 4 or area < 12:
            continue
        piezas.append((cx, cy, cw, ch, i))
    piezas.sort()
    plantillas = _plantillas("ABO0+")
    letras, signo, confianza = "", None, 1.0
    for cx, cy, cw, ch, i in piezas:
        mascara = (etiquetas[cy:cy + ch, cx:cx + cw] == i).astype(np.uint8) * 255
        if 28 <= ch <= 58 and 0.45 * ch <= cw <= 1.6 * ch and signo is None:
            m = cv2.resize(mascara, (TAM, TAM), interpolation=cv2.INTER_AREA) > 127
            puntos = {k: max(_iou(m, p) for p in ps) for k, ps in plantillas.items() if k != "+"}
            puntos["O"] = max(puntos.pop("O"), puntos.pop("0"))
            orden = sorted(puntos.items(), key=lambda kv: -kv[1])
            if orden[0][1] < 0.5:
                if letras:
                    break
                continue                 # otra cosa (el borde de la gota, el fondo): se sigue buscando
            letras += orden[0][0]
            confianza = min(confianza, orden[0][1] - orden[1][1])
        elif letras and signo is None and ch < 28:
            if cw >= 1.5 * ch and ch <= 13:
                signo = "-"
            elif 0.6 * ch <= cw <= 1.6 * ch and ch >= 14:
                m = cv2.resize(mascara, (TAM, TAM), interpolation=cv2.INTER_AREA) > 127
                if max(_iou(m, p) for p in plantillas["+"]) >= 0.5:
                    signo = "+"
            if signo:
                break
    tipo = (letras + signo) if signo else None
    if tipo not in ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-") or confianza < 0.08:
        return None, confianza
    return tipo, confianza
