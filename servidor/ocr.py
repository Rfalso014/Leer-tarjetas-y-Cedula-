"""Llamar al OCR de Windows (ocr.ps1) con varias imágenes de una vez."""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from textos import normalizar

OCR_PS1 = Path(__file__).with_name("ocr.ps1")


@dataclass
class Palabra:
    t: str          # texto tal cual
    x: float        # caja, en píxeles de la imagen base (ya deshecha la escala)
    y: float
    w: float
    h: float
    linea: int      # nº de línea del OCR (las palabras de una línea van juntas)
    id: int = 0

    @property
    def n(self) -> str:
        return normalizar(self.t)

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    @property
    def x1(self) -> float:
        return self.x + self.w

    @property
    def y1(self) -> float:
        return self.y + self.h


@dataclass
class Lectura:
    palabras: list[Palabra]
    lineas: list[list[Palabra]]
    angulo: float | None
    idioma: str
    nombre: str

    @property
    def texto(self) -> str:
        return "\n".join(" ".join(p.t for p in l) for l in self.lineas)


# ------------------------------------------------------------------ OCR siempre abierto
# Arrancar PowerShell y cargar el motor de OCR cuesta ~0,5 s cada vez. Se dejan abiertos unos
# cuantos procesos (ocr_servicio.ps1) y las imágenes de un escaneo se reparten entre ellos.

OCR_SERVICIO = Path(__file__).with_name("ocr_servicio.ps1")
N_PROCESOS = max(2, min(4, (os.cpu_count() or 4) // 2))


class _Proceso:
    def __init__(self) -> None:
        self.cerrojo = threading.Lock()
        self.p: subprocess.Popen | None = None

    def _arrancar(self) -> None:
        self.p = subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(OCR_SERVICIO)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if self._linea(60) != "LISTO":
            self.cerrar()
            raise RuntimeError("no arrancó el OCR")

    def _linea(self, espera: float) -> str:
        assert self.p and self.p.stdout
        caja: list[bytes] = []
        hilo = threading.Thread(target=lambda: caja.append(self.p.stdout.readline()), daemon=True)
        hilo.start()
        hilo.join(espera)
        if not caja:
            self.cerrar()
            raise RuntimeError("el OCR no contestó a tiempo")
        return caja[0].decode("utf-8", errors="ignore").strip()

    def cerrar(self) -> None:
        if self.p:
            try:
                self.p.kill()
            except OSError:
                pass
        self.p = None

    def pedir(self, lista: Path) -> list[dict]:
        with self.cerrojo:
            for intento in range(2):
                try:
                    if self.p is None or self.p.poll() is not None:
                        self._arrancar()
                    assert self.p and self.p.stdin
                    self.p.stdin.write((str(lista) + "\n").encode("utf-8"))
                    self.p.stdin.flush()
                    datos = json.loads(self._linea(120))
                    if isinstance(datos, dict) and "error" in datos:
                        raise RuntimeError(datos["error"])
                    return [datos] if isinstance(datos, dict) else datos
                except (OSError, ValueError, RuntimeError):
                    self.cerrar()
                    if intento:
                        raise
        return []


_procesos = [_Proceso() for _ in range(N_PROCESOS)]
_hilos = ThreadPoolExecutor(max_workers=8, thread_name_prefix="ocr")


def precalentar() -> None:
    """Arranca los procesos de OCR en segundo plano (al iniciar el servidor), para que el primer escaneo no espere."""
    def uno(pr: _Proceso) -> None:
        try:
            with pr.cerrojo:
                if pr.p is None:
                    pr._arrancar()
        except (OSError, RuntimeError):
            pass
    for pr in _procesos:
        _hilos.submit(uno, pr)


def cerrar() -> None:
    for pr in _procesos:
        pr.cerrar()


def _guardar(img: Image.Image, ruta: Path) -> None:
    # BMP: se escribe al instante (el PNG tardaba en comprimir imágenes grandes)
    (img if img.mode in ("L", "RGB") else img.convert("RGB")).save(ruta, "BMP")


def _leer_crudo(imagenes: list[tuple[Image.Image, str, float, str]], carpeta: str) -> list[dict]:
    rutas = [Path(carpeta) / f"{i}.bmp" for i in range(len(imagenes))]
    list(_hilos.map(lambda par: _guardar(par[0][0], par[1]), zip(imagenes, rutas)))
    # se reparten por tamaño (lo que tarda el OCR va con los píxeles): la más grande al proceso más libre
    n = min(len(_procesos), len(imagenes))
    grupos: list[list[int]] = [[] for _ in range(n)]
    carga = [0] * n
    for i in sorted(range(len(imagenes)), key=lambda i: -imagenes[i][0].width * imagenes[i][0].height):
        g = carga.index(min(carga))
        grupos[g].append(i)
        carga[g] += imagenes[i][0].width * imagenes[i][0].height
    listas = []
    for g, idx in enumerate(grupos):
        lista = Path(carpeta) / f"lista{g}.txt"
        lista.write_text("\n".join(f"{rutas[i]}|{imagenes[i][1]}" for i in idx), encoding="utf-8")
        listas.append(lista)
    # cada petición, al proceso libre que toque (si hay varios escaneos a la vez, esperan su turno)
    inicio = next(_turno)
    trabajos = [_hilos.submit(_procesos[(inicio + g) % len(_procesos)].pedir, listas[g]) for g in range(n)]
    datos: list[dict] = [{}] * len(imagenes)
    for idx, t in zip(grupos, trabajos):
        for i, r in zip(idx, t.result()):
            datos[i] = r
    return datos


_turno = itertools.count()


def leer(imagenes: list[tuple[Image.Image, str, float, str]]) -> list[Lectura]:
    """`imagenes`: (imagen, idioma, escala respecto a la base, nombre de la versión)."""
    if not imagenes:
        return []
    with tempfile.TemporaryDirectory(prefix="escaneo_ocr_") as carpeta:
        try:
            datos = _leer_crudo(imagenes, carpeta)
        except (OSError, RuntimeError, ValueError):
            datos = _leer_una_vez(imagenes, carpeta)      # si los procesos fallan, como antes
    return _a_lecturas(imagenes, datos)


def _leer_una_vez(imagenes: list[tuple[Image.Image, str, float, str]], carpeta: str) -> list[dict]:
    filas = []
    for i, (img, idioma, _, _) in enumerate(imagenes):
        ruta = Path(carpeta) / f"u{i}.png"
        img.save(ruta)
        filas.append(f"{ruta}|{idioma}")
    lista = Path(carpeta) / "lista.txt"
    lista.write_text("\n".join(filas), encoding="utf-8")
    hecho = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(OCR_PS1), "-Lista", str(lista)],
        capture_output=True, timeout=240, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    salida = hecho.stdout.decode("utf-8", errors="ignore").strip()
    if hecho.returncode != 0 or not salida:
        error = hecho.stderr.decode("utf-8", errors="ignore").strip()[:300]
        raise RuntimeError(f"El OCR de Windows falló{': ' + error if error else ''}")
    datos = json.loads(salida)
    return [datos] if isinstance(datos, dict) else datos


def _a_lecturas(imagenes: list[tuple[Image.Image, str, float, str]], datos: list[dict]) -> list[Lectura]:
    lecturas = []
    for (img, idioma, escala, nombre), r in zip(imagenes, datos):
        lineas_json = r.get("lineas") or []
        if isinstance(lineas_json, dict):
            lineas_json = [lineas_json]
        palabras: list[Palabra] = []
        lineas: list[list[Palabra]] = []
        for li, l in enumerate(lineas_json):
            ps = l.get("palabras") or []
            if isinstance(ps, dict):
                ps = [ps]
            fila = []
            for p in ps:
                pal = Palabra(str(p["t"]), p["x"] / escala, p["y"] / escala, p["w"] / escala, p["h"] / escala,
                              li, len(palabras))
                palabras.append(pal)
                fila.append(pal)
            if fila:
                lineas.append(fila)
        lecturas.append(Lectura(palabras, lineas, r.get("angulo"), idioma, nombre))
    return lecturas
