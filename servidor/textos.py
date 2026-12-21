"""Utilidades de texto: normalizar lo que lee el OCR, comparar parecidos y
validar/convertir cada tipo de dato (fechas, número de cédula, sexo, etc.)."""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

MESES = {
    "ENERO": 1, "FEBRERO": 2, "MARZO": 3, "ABRIL": 4, "MAYO": 5, "JUNIO": 6, "JULIO": 7,
    "AGOSTO": 8, "SEPTIEMBRE": 9, "SETIEMBRE": 9, "OCTUBRE": 10, "NOVIEMBRE": 11, "DICIEMBRE": 12,
    # abreviaturas de pasaporte (español / inglés)
    "ENE": 1, "FEB": 2, "MAR": 3, "ABR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AGO": 8, "SEP": 9,
    "SET": 9, "OCT": 10, "NOV": 11, "DIC": 12, "JAN": 1, "APR": 4, "AUG": 8, "DEC": 12,
    # otros idiomas de pasaporte: portugués, francés, italiano, alemán (sin acentos)
    "FEV": 2, "MAI": 5, "OUT": 10, "DEZ": 12, "JANV": 1, "FEVR": 2, "MARS": 3, "AVR": 4, "JUIN": 6,
    "JUIL": 7, "AOUT": 8, "SEPT": 9, "GEN": 1, "MAG": 5, "GIU": 6, "LUG": 7, "OTT": 10, "MRZ": 3, "OKT": 10,
}

ESTADOS_CIVILES = ["SOLTERO", "SOLTERA", "CASADO", "CASADA", "UNION LIBRE", "DIVORCIADO",
                   "DIVORCIADA", "VIUDO", "VIUDA", "SEPARADO", "SEPARADA"]

# Letras que el OCR confunde con dígitos y al revés
A_DIGITO = str.maketrans({"O": "0", "o": "0", "Q": "0", "D": "0", "I": "1", "l": "1", "|": "1",
                          "i": "1", "Z": "2", "z": "2", "S": "5", "s": "5", "B": "8", "G": "6",
                          "b": "6", "T": "7", "g": "9", "q": "9"})


def sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def normalizar(s: str) -> str:
    """Mayúsculas, sin acentos (la Ñ se conserva), signos sueltos fuera, espacios simples."""
    s = s.replace("ñ", "\x00").replace("Ñ", "\x00")
    s = sin_acentos(s).upper().replace("\x00", "Ñ")
    s = re.sub(r"[^A-ZÑ0-9<+\-/ ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@lru_cache(maxsize=300_000)
def parecido(a: str, b: str) -> float:
    # con caché: las mismas palabras se comparan una y otra vez (una vez por lectura y etiqueta)
    return SequenceMatcher(None, a, b).ratio()


# ------------------------------------------------------------------ cédula

def luhn_ok(digitos: str) -> bool:
    """El dígito verificador de la cédula dominicana (11 dígitos) es Luhn sobre los 10 primeros."""
    if not re.fullmatch(r"\d{11}", digitos):
        return False
    suma = 0
    for i, c in enumerate(digitos[:10]):
        v = int(c) * (2 if i % 2 else 1)
        suma += v - 9 if v > 9 else v
    return (10 - suma % 10) % 10 == int(digitos[10])


def formato_cedula(d: str) -> str:
    return f"{d[:3]}-{d[3:10]}-{d[10]}"


# 3-7-1 dígitos; a veces el OCR se come un guion («402-10013344») o lo cambia por un espacio
_CEDULA = re.compile(r"(?<![0-9A-Z])([0-9OoIlSBZG|]{3})\s?[-–—.\s]?\s?([0-9OoIlSBZG|]{7})\s?[-–—.\s]?\s?([0-9OoIlSBZG|])(?![0-9])")
_CEDULA_PEGADA = re.compile(r"(?<!\d)(\d{11})(?!\d)")

# pares que el OCR suele confundir en números grandes (para corregir con el verificador)
_CONFUSOS = {"0": "86", "1": "7", "3": "8", "5": "6", "6": "58", "7": "1", "8": "036", "9": "4", "4": "9"}


def cedulas_en(texto: str) -> list[str]:
    """Números de cédula (11 dígitos) que aparecen en un texto, con o sin guiones."""
    salida = []
    for m in _CEDULA.finditer(texto):
        d = (m.group(1) + m.group(2) + m.group(3)).translate(A_DIGITO)
        if d.isdigit():
            salida.append(d)
    for m in _CEDULA_PEGADA.finditer(texto):
        salida.append(m.group(1))
    # sin repetir (un mismo número puede casar con los dos patrones). Un número de una sola cifra repetida
    # («111-1111111-1») no es una cédula: son las barras de un código de barras leídas como «l» o «I»
    return [d for d in dict.fromkeys(salida) if len(set(d)) > 1]


def corregir_cedula(d: str) -> list[str]:
    """Las correcciones de un dígito (entre los que el OCR confunde) que hacen válido el verificador."""
    opciones = []
    for i, c in enumerate(d):
        for r in _CONFUSOS.get(c, ""):
            nuevo = d[:i] + r + d[i + 1:]
            if luhn_ok(nuevo):
                opciones.append(nuevo)
    return opciones


# ------------------------------------------------------------------ fechas

def _mes(palabra: str) -> int | None:
    p = palabra.upper().strip(".")
    if p in MESES:
        return MESES[p]
    # «/NOV» con la barra leída como I, L o 1: «INOV»
    if len(p) >= 4 and p[0] in "IL1|!" and p[1:] in MESES:
        return MESES[p[1:]]
    # «JANV/JAN», «AVR/APR» con la barra leída como I, L o 1: «JANVIJAN», «AVRIAPR»
    for k in range(3, len(p) - 2):
        if p[k] in "IL1|!" and p[:k] in MESES and p[k + 1:] in MESES:
            return MESES[p[:k]]
    mejor, valor = 0.0, None
    for nombre, n in MESES.items():
        if len(nombre) >= 4 and len(p) >= 4:
            r = parecido(p, nombre)
            if r > mejor:
                mejor, valor = r, n
    return valor if mejor >= 0.72 else None


def _anio(s: str) -> int | None:
    s = s.translate(A_DIGITO)
    if re.fullmatch(r"\d{4}", s) and 1900 <= int(s) <= 2100:
        return int(s)
    return None


def _anio2(s: str) -> int | None:
    """Año de 2 cifras («30 NOV / NOV 95», pasaporte haitiano): hasta 12 años en el futuro es 20xx (un
    vencimiento); más allá, 19xx (un nacimiento)."""
    s = s.translate(A_DIGITO)
    if not re.fullmatch(r"\d{2}", s):
        return None
    yy, hoy = int(s), dt.date.today().year % 100
    return 2000 + yy if yy <= hoy + 12 else 1900 + yy


def _dia(s: str) -> int | None:
    s = s.translate(A_DIGITO)
    if re.fullmatch(r"\d{1,2}", s) and 1 <= int(s) <= 31:
        return int(s)
    return None


def fecha_de(texto: str) -> str | None:
    """'08 NOVIEMBRE 2001', '24-04-2042', '19 MAR/MAR 1987'... → '2001-11-08' (o None)."""
    t = normalizar(texto).replace("/", " / ")
    # «21 FEB 1 FEB 2024»: la barra entre los dos meses leída como 1, I o L (no es el día)
    t = re.sub(r"\b([A-Z]{3,5})\s+[1IL|]\s+(?=([A-Z]{3,5})\b)",
               lambda m: f"{m.group(1)} / " if _mes(m.group(1)) and _mes(m.group(2)) else m.group(0), t)
    # numérica dd-mm-aaaa o dd/mm/aaaa
    m = re.search(r"(?<!\d)([0-9OIl]{1,2})\s?[-/.]\s?([0-9OIl]{1,2})\s?[-/.]\s?([0-9OIl]{4})(?!\d)", texto)
    if m:
        d, mes, a = _dia(m.group(1)), _dia(m.group(2)), _anio(m.group(3))
        if d and mes and mes <= 12 and a:
            try:
                return dt.date(a, mes, d).isoformat()
            except ValueError:
                pass
    tokens = [x for x in re.split(r"[\s/]+", t) if x and x not in ("DE", "DEL")]   # «1 DE ENERO DE 2020»
    for i, tok in enumerate(tokens):
        d = _dia(tok)
        if d is None:
            continue
        # dd MES [/MES] aaaa
        j = i + 1
        mes = None
        while j < len(tokens) and j <= i + 3:
            mes = mes or _mes(tokens[j])
            a = _anio(tokens[j])
            if not a and mes and j > i + 1 and not (j + 1 < len(tokens) and _anio(tokens[j + 1])):
                a = _anio2(tokens[j])            # año de 2 cifras, justo detrás del mes
            if a and mes:
                try:
                    return dt.date(a, mes, d).isoformat()
                except ValueError:
                    break
            j += 1
    return None


def fecha_legible(iso: str | None) -> str:
    if not iso:
        return ""
    partes = str(iso).split("-")
    if len(partes) != 3:
        return str(iso)            # una fecha a medio escribir (se envía tal cual, sin corregir) se deja como está
    a, m, d = partes
    return f"{d}/{m}/{a}"


# ------------------------------------------------------------------ otros campos

def sexo_de(texto: str) -> str | None:
    t = normalizar(texto)
    if t in ("M", "MASCULINO", "H"):
        return "M"
    if t in ("F", "FEMENINO", "E"):  # la F sola a veces sale como E
        return "F"
    m = re.match(r"^([MF])\b", t)
    return m.group(1) if m else None


def estado_civil_de(texto: str) -> str | None:
    t = normalizar(texto)
    if not t:
        return None
    mejor, valor = 0.0, None
    for e in ESTADOS_CIVILES:
        r = parecido(t, e)
        if r > mejor:
            mejor, valor = r, e
    return valor if mejor >= 0.75 else None


def sangre_de(texto: str) -> str | None:
    t = normalizar(texto).replace(" ", "")
    m = re.fullmatch(r"(AB|A|B|O|0)([+\-])", t)
    if not m:
        return None
    return ("O" if m.group(1) == "0" else m.group(1)) + m.group(2)


def nombre_de(texto: str) -> str | None:
    """Nombres y apellidos: solo letras (con acentos y Ñ), espacios y guiones."""
    t = re.sub(r"\s+", " ", texto).strip(" .,:;-")
    t = t.upper()
    if not t or re.search(r"\d", t):
        return None
    if not re.fullmatch(r"[A-ZÁÉÍÓÚÜÑ' \-]+", t):
        t = re.sub(r"[^A-ZÁÉÍÓÚÜÑ' \-]", "", t).strip()
    return t if len(t.replace(" ", "")) >= 2 else None


def texto_de(texto: str) -> str | None:
    t = re.sub(r"\s+", " ", texto).strip(" .,:;-|")
    t = t.upper()
    return t if len(re.sub(r"[^A-ZÁÉÍÓÚÜÑ0-9]", "", t)) >= 2 else None
