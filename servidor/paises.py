"""Países: del código de la MRZ («BRA») al nombre en español («BRASIL») y a la nacionalidad («BRASILEÑA»).

La tabla está en web/paises.json, la misma que usa la app para las listas desplegables.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from textos import parecido, sin_acentos

TABLA = Path(__file__).resolve().parent.parent / "web" / "paises.json"

# códigos de la MRZ que no son el ISO de 3 letras
ALIAS = {"D": "DEU", "GBD": "GBR", "GBN": "GBR", "GBO": "GBR", "GBP": "GBR", "GBS": "GBR", "XXB": "XXA", "XXC": "XXA"}


def femenino(gentilicio: str) -> str:
    """brasileño → brasileña, francés → francesa, alemán → alemana; belga, estadounidense… no cambian."""
    g = gentilicio
    for fin, cambio in (("és", "esa"), ("án", "ana"), ("ín", "ina"), ("ón", "ona"), ("ís", "isa"), ("ol", "ola")):
        if g.endswith(fin):
            return g[: -len(fin)] + cambio
    return g[:-1] + "a" if g.endswith("o") else g


@lru_cache(maxsize=1)
def _tabla() -> dict[str, tuple[str, str]]:
    try:
        filas = json.loads(TABLA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {f[0]: (f[1], f[2]) for f in filas}


@lru_cache(maxsize=1)
def _otros() -> dict[str, list[str]]:
    """Otros nombres de cada país (inglés, nombre oficial, gentilicios en otros idiomas): 4ª columna."""
    try:
        filas = json.loads(TABLA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {f[0]: list(f[3]) if len(f) > 3 else [] for f in filas}


def _codigo(codigo: str | None) -> str:
    c = re.sub(r"[^A-Z]", "", (codigo or "").upper())
    return ALIAS.get(c, c)


def pais(codigo: str | None) -> str | None:
    """«BRA» → «BRASIL» (None si el código no se conoce)."""
    fila = _tabla().get(_codigo(codigo))
    return fila[0].upper() if fila else None


def nacionalidad(codigo: str | None, sexo: str | None = None) -> str | None:
    """«BRA», F → «BRASILEÑA»; «BRA», M → «BRASILEÑO» (sin sexo: la forma masculina)."""
    fila = _tabla().get(_codigo(codigo))
    if not fila:
        return None
    g = femenino(fila[1]) if (sexo or "").upper() == "F" else fila[1]
    return g.upper()


def codigo_de_texto(texto: str) -> str | None:
    """Un país o nacionalidad escrito («Brasil», «BRASILEIRA», «dominicana») → su código, si se parece bastante."""
    t = sin_acentos(texto or "").upper().strip()
    if not t:
        return None
    if _codigo(t) in _tabla():
        return _codigo(t)
    mejor, codigo = 0.0, None
    for c, (n, g) in _tabla().items():
        for forma in (n, g, femenino(g), *_otros().get(c, [])):
            r = parecido(t, sin_acentos(forma).upper())
            if r > mejor:
                mejor, codigo = r, c
    return codigo if mejor >= 0.8 else None
