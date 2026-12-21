"""Preparar la foto: encontrar el documento, enderezarlo, medir la calidad y
generar las versiones que se le pasan al OCR."""

from __future__ import annotations

import io
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageFilter, ImageOps

# Proporción ancho/alto de cada documento (ISO 7810)
PROPORCION = {"cedula": 85.6 / 54.0, "sim": 85.6 / 54.0, "pasaporte": 125.0 / 88.0}


def cargar(contenido: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(contenido))
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def _ordenar(pts: np.ndarray) -> np.ndarray:
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], dtype=np.float32)


def detectar_documento(img: Image.Image) -> np.ndarray | None:
    """Las 4 esquinas del documento (en píxeles de `img`) o None si no se ve claro."""
    rgb = np.asarray(img)
    lado = max(rgb.shape[:2])
    f = 1000 / lado if lado > 1000 else 1.0
    peq = cv2.resize(rgb, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else rgb
    area_total = peq.shape[0] * peq.shape[1]
    gris = cv2.cvtColor(peq, cv2.COLOR_RGB2GRAY)
    gris = cv2.GaussianBlur(gris, (5, 5), 0)
    intentos = []
    for bajo, alto in ((30, 90), (50, 150), (75, 200)):
        bordes = cv2.Canny(gris, bajo, alto)
        bordes = cv2.dilate(bordes, np.ones((3, 3), np.uint8), iterations=2)
        intentos.append(bordes)
    # también por color: la tarjeta suele ser más clara que el fondo
    _, otsu = cv2.threshold(gris, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    intentos.append(cv2.morphologyEx(otsu, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)))
    mejor, mejor_area = None, 0.0
    for mascara in intentos:
        contornos, _ = cv2.findContours(mascara, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in sorted(contornos, key=cv2.contourArea, reverse=True)[:5]:
            area = cv2.contourArea(c)
            if area < 0.12 * area_total or area > 0.985 * area_total:
                continue
            peri = cv2.arcLength(c, True)
            aprox = cv2.approxPolyDP(c, 0.02 * peri, True)
            if len(aprox) == 4 and cv2.isContourConvex(aprox):
                pts = aprox.reshape(4, 2).astype(np.float32)
            else:
                rect = cv2.minAreaRect(c)
                (w, h) = rect[1]
                if w * h == 0 or area / (w * h) < 0.88:   # no es lo bastante rectangular
                    continue
                pts = cv2.boxPoints(rect).astype(np.float32)
            p = _ordenar(pts)
            ancho = max(np.linalg.norm(p[1] - p[0]), np.linalg.norm(p[2] - p[3]))
            alto = max(np.linalg.norm(p[3] - p[0]), np.linalg.norm(p[2] - p[1]))
            prop = max(ancho, alto) / max(1.0, min(ancho, alto))
            if not 1.25 <= prop <= 1.9:
                continue
            if area > mejor_area:
                mejor, mejor_area = p, area
    if mejor is None:
        return None
    return mejor / f


def enderezar(img: Image.Image, esquinas: np.ndarray, ancho_salida: int = 2000) -> Image.Image:
    p = _ordenar(esquinas)
    ancho = max(np.linalg.norm(p[1] - p[0]), np.linalg.norm(p[2] - p[3]))
    alto = max(np.linalg.norm(p[3] - p[0]), np.linalg.norm(p[2] - p[1]))
    # se respeta la resolución real (no se inventa detalle), con un mínimo para el OCR
    escala = max(1.0, min(ancho_salida / max(ancho, alto), 3.0))
    W, H = int(ancho * escala), int(alto * escala)
    destino = np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], dtype=np.float32)
    M = cv2.getPerspectiveTransform(p, destino)
    salida = cv2.warpPerspective(np.asarray(img), M, (W, H), flags=cv2.INTER_CUBIC)
    return Image.fromarray(salida)


def recortar_guia(img: Image.Image, guia: dict[str, Any] | None) -> Image.Image | None:
    """Recorta lo que estaba dentro del marco de la cámara (con margen) si el móvil lo mandó.
    `guia` = {x, y, w, h} normalizados (0-1) sobre el vídeo, y {vw, vh} tamaño del vídeo."""
    if not guia:
        return None
    try:
        x, y, w, h = (float(guia[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return None
    W, H = img.size
    vw, vh = float(guia.get("vw") or W), float(guia.get("vh") or H)
    # Si la foto tiene otra proporción que el vídeo, el vídeo suele ser un recorte centrado de la foto
    if abs(W / H - vw / vh) > 0.03:
        if W / H > vw / vh:   # la foto es más ancha: el vídeo cubre un ancho menor
            visible = H * vw / vh
            x = (W - visible) / W / 2 + x * visible / W
            w = w * visible / W
        else:
            visible = W * vh / vw
            y = (H - visible) / H / 2 + y * visible / H
            h = h * visible / H
    margen = 0.12
    x0, y0 = max(0.0, x - w * margen), max(0.0, y - h * margen)
    x1, y1 = min(1.0, x + w * (1 + margen)), min(1.0, y + h * (1 + margen))
    if x1 - x0 < 0.1 or y1 - y0 < 0.1:
        return None
    return img.crop((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)))


# ------------------------------------------------------------------ calidad

def calidad(region: Image.Image) -> dict[str, Any]:
    """Nitidez, luz, reflejos y resolución de la zona del documento."""
    gris = np.asarray(region.convert("L"))
    ancho_real = region.width
    f = 1000 / max(gris.shape[1], 1)
    g = cv2.resize(gris, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC)
    nitidez = float(cv2.Laplacian(g, cv2.CV_64F).var())
    brillo = float(g.mean())
    # reflejo = píxeles quemados en los tres colores (un blanco impreso no llega a 250 en todos)
    rgb = np.asarray(region.convert("RGB"))
    minimo = cv2.resize(rgb.min(axis=2), (g.shape[1], g.shape[0]), interpolation=cv2.INTER_AREA)
    quemado = minimo >= 250
    reflejo = float(quemado.mean())
    # reflejo concentrado: alguna zona de la tarjeta quemada (aunque el total sea poco)
    bloques = [quemado[i:i + 100, j:j + 100] for i in range(0, g.shape[0] - 99, 100) for j in range(0, g.shape[1] - 99, 100)]
    reflejo_zona = max((b.mean() for b in bloques), default=0.0)
    return {"nitidez": round(nitidez, 1), "brillo": round(brillo, 1), "reflejo": round(reflejo, 4),
            "reflejo_zona": round(float(reflejo_zona), 3), "ancho_px": ancho_real}


# ------------------------------------------------------------------ versiones para el OCR

def a_tamano(img: Image.Image, lado_largo: int, max_escala: float = 6.0) -> tuple[Image.Image, float]:
    escala = min(lado_largo / max(img.size), max_escala)
    if abs(escala - 1) < 0.02:
        return img, 1.0
    nuevo = img.resize((max(1, int(img.width * escala)), max(1, int(img.height * escala))),
                       Image.LANCZOS if escala < 1 else Image.BICUBIC)
    return nuevo, escala


def realzar(img: Image.Image) -> Image.Image:
    """Contraste local (CLAHE): ayuda con los fondos de seguridad de colores."""
    g = np.asarray(img.convert("L"))
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    return Image.fromarray(clahe.apply(g))


def binarizar(img: Image.Image) -> Image.Image:
    g = np.asarray(img.convert("L"))
    g = cv2.GaussianBlur(g, (3, 3), 0)
    b = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 41, 15)
    return Image.fromarray(b)


def nitidez_extra(img: Image.Image) -> Image.Image:
    g = ImageOps.autocontrast(img.convert("L"), cutoff=1)
    return g.filter(ImageFilter.UnsharpMask(radius=2, percent=160, threshold=2))


def es_pantalla(img: Image.Image) -> bool:
    """¿Es la foto de un documento que se ve en una pantalla (monitor, otro teléfono)?
    Los subpíxeles rojo/verde/azul dejan un moiré de colores finos que una cédula de verdad no tiene:
    se mide el color de alta frecuencia respecto al brillo de alta frecuencia (fotos normales 0,1–0,3; pantallas 1,5–5)."""
    a = np.asarray(img.convert("RGB"))
    h, w = a.shape[:2]
    a = a[int(h * 0.3):int(h * 0.7), int(w * 0.2):int(w * 0.8)].astype(np.float32)
    if a.size == 0:
        return False
    if a.shape[1] > 1400:
        f = 1400 / a.shape[1]
        a = cv2.resize(a, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    def alta(x: np.ndarray) -> float:
        return float(np.std(x - cv2.GaussianBlur(x, (0, 0), 2)))
    g = a.mean(axis=2)
    return (alta(a[..., 0] - a[..., 1]) + alta(a[..., 2] - a[..., 1])) / (alta(g) + 1) > 0.8


def gris_igual(img: Image.Image) -> Image.Image:
    """Gris con rojo, verde y azul a partes iguales: en la foto de una pantalla cada píxel son tres
    subpíxeles R, G, B, y sumarlos por igual anula el moiré (el gris normal pesa más el verde y lo deja)."""
    a = np.asarray(img.convert("RGB")).astype(np.uint16)
    return Image.fromarray(((a[..., 0] + a[..., 1] + a[..., 2]) // 3).astype(np.uint8))


def canal_rojo(img: Image.Image) -> Image.Image:
    """El fondo rosado/celeste de la cédula nueva casi desaparece en el canal rojo."""
    return ImageOps.autocontrast(img.getchannel("R"), cutoff=1)


def girar(img: Image.Image, grados: float) -> Image.Image:
    if not grados:
        return img
    if grados in (90, 180, 270):
        return img.rotate(grados, expand=True)
    return img.rotate(grados, expand=True, resample=Image.BICUBIC, fillcolor=(255, 255, 255) if img.mode == "RGB" else 255)


def jpeg(img: Image.Image, calidad_jpeg: int = 90) -> bytes:
    b = io.BytesIO()
    img.convert("RGB").save(b, "JPEG", quality=calidad_jpeg)
    return b.getvalue()
