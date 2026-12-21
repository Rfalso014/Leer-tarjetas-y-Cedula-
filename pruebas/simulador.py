"""Simulador de documentos y de la cámara de un teléfono, para probar el lector sin documentos reales.

Inventa cédulas (modelo nuevo y antiguo), reversos de cédula (MRZ TD1) y pasaportes (MRZ TD3) con datos
falsos pero coherentes (número de cédula con su dígito verificador, MRZ con sus dígitos de control), y los
«fotografía» como lo haría un móvil: mano, fondo, inclinación, perspectiva, desenfoque, movimiento, ruido,
luz desigual, reflejo y compresión JPEG. También calcula el marco guía que mandaría la app.

    python pruebas\\simulador.py [carpeta_salida] [--rapido]

Imprime los aciertos campo por campo y guarda las fotos que fallan en la carpeta de salida.
"""

from __future__ import annotations

import io
import json
import math
import random
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "servidor"))

from mrz import digito_control  # noqa: E402
from textos import luhn_ok  # noqa: E402
import paises  # noqa: E402

FUENTES = Path(r"C:\Windows\Fonts")
MESES = ["ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO", "AGOSTO", "SEPTIEMBRE", "OCTUBRE",
         "NOVIEMBRE", "DICIEMBRE"]
NOMBRES_H = ["JOSE", "JUAN CARLOS", "LUIS", "RAMON", "FRANCISCO", "PEDRO", "MIGUEL ANGEL", "DARIEL", "ESMERLIN",
             "JOSELITO", "ELVIS", "RAFAEL", "FERNANDO", "JUNIOR", "WILKIN", "SERGIO", "ANDERSON", "YEFRI"]
NOMBRES_M = ["MARIA", "ANA", "YOKASTA", "CARMEN", "ROSA", "ALTAGRACIA", "YANELIS", "WENDY", "KATHERINE",
             "MARIA KAREN", "YUDELKA", "ALUNDRA ANNELLIS", "MASSIEL", "LISBETH", "DAHIANA"]
APELLIDOS = ["PEREZ", "RODRIGUEZ", "MARTINEZ", "GARCIA", "SANTANA", "NUÑEZ", "CRUZ", "REYES", "DE LA CRUZ",
             "PEÑA", "ALMONTE", "ROSARIO", "MEJIA", "GUZMAN", "DE LOS SANTOS", "FERNANDEZ", "BAEZ", "TAVERAS",
             "JIMENEZ", "MARCIAL", "DIAZ", "SANCHEZ", "ESTRELLA", "POLANCO", "VARGAS"]
LUGARES = ["SANTO DOMINGO, R.D.", "SANTIAGO, R.D.", "LA VEGA, R.D.", "SAN CRISTOBAL, R.D.",
           "SAN PEDRO DE MACORIS, R.D.", "PUERTO PLATA, R.D.", "HIGUEY, R.D.", "MOCA, R.D.", "BANI, R.D.",
           "AZUA, R.D.", "SAN JUAN DE LA MAGUANA, R.D.", "BARAHONA, R.D."]
OCUPACIONES = ["ESTUDIANTE", "EMPLEADO PRIVADO", "COMERCIANTE", "AGRICULTOR", "AMA DE CASA", "CHOFER",
               "ENFERMERA", "MECANICO", "PROFESOR", "INGENIERO", "EMPLEADO PUBLICO", "CONTABLE"]
SANGRE = ["O+", "A+", "B+", "O-", "AB+", "A-"]


def fuente(nombre: str, tam: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FUENTES / nombre), max(6, int(round(tam))))


def sin_acentos(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


# ------------------------------------------------------------------ datos inventados

@dataclass
class Persona:
    nombres: str
    apellidos: str
    sexo: str
    nacimiento: tuple[int, int, int]      # (año, mes, día)
    vencimiento: tuple[int, int, int]
    expedicion: tuple[int, int, int]
    lugar: str
    estado_civil: str
    ocupacion: str
    sangre: str
    cedula: str                            # 11 dígitos
    pasaporte: str                         # 2 letras + 7 dígitos
    extra: dict = field(default_factory=dict)

    @property
    def cedula_fmt(self) -> str:
        return f"{self.cedula[:3]}-{self.cedula[3:10]}-{self.cedula[10]}"

    def iso(self, f: tuple[int, int, int]) -> str:
        return f"{f[0]:04d}-{f[1]:02d}-{f[2]:02d}"


def cedula_valida(rng: random.Random) -> str:
    base = rng.choice(["001", "402", "031", "047", "223", "012", "026"]) + f"{rng.randrange(10**7):07d}"
    for d in "0123456789":
        if luhn_ok(base + d):
            return base + d
    raise AssertionError


def persona(rng: random.Random) -> Persona:
    sexo = rng.choice("MF")
    nombres = rng.choice(NOMBRES_H if sexo == "M" else NOMBRES_M)
    apellidos = " ".join(rng.sample(APELLIDOS, 2))
    nac = (rng.randrange(1955, 2007), rng.randrange(1, 13), rng.randrange(1, 29))
    exp = (rng.randrange(2016, 2026), rng.randrange(1, 13), rng.randrange(1, 29))
    venc = (exp[0] + 10, exp[1], exp[2])
    civil = rng.choice(["SOLTERO", "CASADO", "UNION LIBRE"]) if sexo == "M" else rng.choice(["SOLTERA", "CASADA", "UNION LIBRE"])
    return Persona(nombres, apellidos, sexo, nac, venc, exp, rng.choice(LUGARES), civil, rng.choice(OCUPACIONES),
                   rng.choice(SANGRE), cedula_valida(rng), rng.choice(["RD", "SC", "PA"]) + f"{rng.randrange(10**7):07d}")


# ------------------------------------------------------------------ los documentos

def _fondo_degradado(w: int, h: int, c1, c2, c3=None, ondas=True, rng=None) -> Image.Image:
    x = np.linspace(0, 1, w)[None, :]
    y = np.linspace(0, 1, h)[:, None]
    t = np.clip(0.6 * x + 0.4 * y + 0.08 * np.sin(6 * x + 3 * y), 0, 1)
    a, b = np.array(c1, float), np.array(c2, float)
    img = a * (1 - t[..., None]) + b * t[..., None]
    if c3 is not None:
        m = np.clip(np.sin(3.2 * x * math.pi + 1.5 * y) * 0.5 + 0.5, 0, 1)[..., None] * 0.45
        img = img * (1 - m) + np.array(c3, float) * m
    if ondas:
        for k in range(40):
            fase = k * 0.7
            yy = (k / 40) * h
            ys = (yy + 12 * np.sin(np.linspace(0, 14, w) + fase)).astype(int)
            xs = np.arange(w)
            ok = (ys >= 0) & (ys < h)
            img[ys[ok], xs[ok]] *= 0.965
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))


def _foto_persona(d: ImageDraw.ImageDraw, caja, rng: random.Random, gris=True):
    x0, y0, x1, y1 = (int(v) for v in caja)
    w, h = x1 - x0, y1 - y0
    foto = Image.new("RGB", (w, h), (225, 225, 222))
    f = ImageDraw.Draw(foto)
    piel = (90, 90, 90) if gris else (120, 85, 60)
    f.ellipse((w * 0.28, h * 0.15, w * 0.72, h * 0.55), fill=piel)
    f.ellipse((w * 0.05, h * 0.6, w * 0.95, h * 1.3), fill=(60, 60, 60))
    d._image.paste(foto, (x0, y0))


def fecha_larga(f) -> str:
    return f"{f[2]:02d} {MESES[f[1] - 1]} {f[0]}"


def cedula_nueva(p: Persona, rng: random.Random) -> Image.Image:
    W, H = 1712, 1080
    img = _fondo_degradado(W, H, (196, 214, 240), (240, 200, 215), (232, 238, 246), rng=rng)
    d = ImageDraw.Draw(img)
    gris = (55, 55, 62)
    eti = fuente("arial.ttf", H * 0.019)
    val = fuente("arial.ttf", H * 0.034)
    d.text((W * 0.155, H * 0.07), "REPÚBLICA\nDOMINICANA", font=fuente("arialbd.ttf", H * 0.026), fill=(70, 70, 90))
    d.text((W * 0.37, H * 0.085), "Junta Central Electoral", font=fuente("ariali.ttf", H * 0.03), fill=(70, 60, 50))
    d.text((W * 0.68, H * 0.07), "CÉDULA DE IDENTIDAD\n     Y ELECTORAL", font=fuente("arialbd.ttf", H * 0.026), fill=(70, 70, 90))
    _foto_persona(d, (W * 0.07, H * 0.21, W * 0.35, H * 0.76), rng)
    x = W * 0.375
    filas = [
        (0.18, "Número de cédula", None),
        (0.31, "Nombre", p.nombres),
        (0.42, "Apellido", p.apellidos.replace(" ", "\n", 1) if rng.random() < 0.5 else p.apellidos),
        (0.60, "Nacionalidad", "DOMINICANA"),
        (0.69, "Fecha de nacimiento", fecha_larga(p.nacimiento)),
        (0.78, "Lugar de nacimiento", p.lugar),
        (0.87, "Ocupación u oficio", p.ocupacion),
    ]
    for y, etiqueta, valor in filas:
        d.text((x, H * y), etiqueta, font=eti, fill=gris)
        if valor:
            d.multiline_text((x, H * y + H * 0.027), valor, font=val, fill=gris, spacing=H * 0.012)
    d.text((x, H * 0.205), p.cedula_fmt, font=fuente("arialbd.ttf", H * 0.048), fill=(40, 40, 48))
    xd = W * 0.70
    d.text((xd, H * 0.60), "Estado civil", font=eti, fill=gris)
    d.text((xd, H * 0.627), p.estado_civil, font=val, fill=gris)
    # la gota roja; el tipo de sangre a su lado solo si la persona lo registró
    gx, gy = W * 0.875, H * 0.632
    d.ellipse((gx, gy + H * 0.012, gx + H * 0.026, gy + H * 0.04), fill=(205, 30, 40))
    d.polygon([(gx + H * 0.013, gy), (gx + H * 0.002, gy + H * 0.022), (gx + H * 0.024, gy + H * 0.022)], fill=(205, 30, 40))
    if p.extra.setdefault("sangre_impresa", rng.random() < 0.6):
        d.text((gx + H * 0.035, H * 0.627), p.sangre, font=val, fill=gris)
    d.text((xd, H * 0.69), "Sexo", font=eti, fill=gris)
    d.text((xd, H * 0.717), p.sexo, font=val, fill=gris)
    v = p.vencimiento
    d.text((W * 0.06, H * 0.915), f"Vigencia hasta  {v[2]:02d}-{v[1]:02d}-{v[0]}", font=fuente("arial.ttf", H * 0.024), fill=gris)
    d.text((W * 0.06, H * 0.82), "Firma", font=eti, fill=gris)
    d.line([(W * 0.12, H * 0.86), (W * 0.2, H * 0.80), (W * 0.24, H * 0.86), (W * 0.3, H * 0.79)], fill=(30, 30, 30), width=3)
    d.text((W * 0.93, H * 0.25), f"{rng.randrange(10**6):06d}", font=fuente("arial.ttf", H * 0.04), fill=gris)
    return img


def cedula_antigua(p: Persona, rng: random.Random) -> Image.Image:
    W, H = 1712, 1080
    img = _fondo_degradado(W, H, (246, 236, 190), (236, 226, 175), (250, 244, 214), rng=rng)
    d = ImageDraw.Draw(img)
    ng = (25, 25, 30)
    eti = fuente("arialbd.ttf", H * 0.019)
    val = fuente("arialbd.ttf", H * 0.03)
    d.text((W * 0.19, H * 0.05), "REPUBLICA DOMINICANA", font=fuente("arialbd.ttf", H * 0.045), fill=ng)
    d.text((W * 0.19, H * 0.105), "JUNTA CENTRAL ELECTORAL", font=fuente("arialbd.ttf", H * 0.04), fill=ng)
    d.text((W * 0.19, H * 0.155), "CEDULA DE IDENTIDAD Y ELECTORAL", font=fuente("arialbd.ttf", H * 0.026), fill=ng)
    d.text((W * 0.40, H * 0.21), p.cedula_fmt, font=fuente("arialbd.ttf", H * 0.065), fill=ng)
    _foto_persona(d, (W * 0.05, H * 0.30, W * 0.33, H * 0.78), rng, gris=False)
    x = W * 0.36
    d.text((x, H * 0.33), "LUGAR DE NACIMIENTO:", font=eti, fill=ng)
    d.text((x, H * 0.36), p.lugar, font=val, fill=ng)
    d.text((x, H * 0.42), "FECHA DE NACIMIENTO:", font=eti, fill=ng)
    d.text((x, H * 0.45), fecha_larga(p.nacimiento), font=val, fill=ng)
    d.text((x, H * 0.51), "NACIONALIDAD:", font=eti, fill=ng)
    d.text((x + W * 0.13, H * 0.505), "REPUBLICA DOMINICANA", font=val, fill=ng)
    d.text((x, H * 0.57), "SEXO:", font=eti, fill=ng)
    d.text((x + W * 0.05, H * 0.565), p.sexo, font=val, fill=ng)
    d.text((x + W * 0.09, H * 0.57), "SANGRE:", font=eti, fill=ng)
    d.text((x + W * 0.165, H * 0.565), p.sangre, font=val, fill=ng)
    d.text((x + W * 0.24, H * 0.57), "ESTADO CIVIL:", font=eti, fill=ng)
    d.text((x + W * 0.36, H * 0.565), p.estado_civil, font=val, fill=ng)
    d.text((x, H * 0.63), "OCUPACION:", font=eti, fill=ng)
    d.text((x + W * 0.11, H * 0.625), p.ocupacion, font=val, fill=ng)
    d.text((x, H * 0.69), "FECHA DE EXPIRACION:", font=eti, fill=ng)
    d.text((x, H * 0.72), fecha_larga(p.vencimiento), font=val, fill=ng)
    nom = fuente("arialbd.ttf", H * 0.045)
    d.text((W * 0.05, H * 0.81), p.nombres, font=nom, fill=ng)
    d.text((W * 0.05, H * 0.875), p.apellidos, font=nom, fill=ng)
    return img


def _mrz_td3(p: Persona, pais: str = "DOM", personal: str | None = None) -> list[str]:
    def campo(t, n):
        return (sin_acentos(t).replace(" ", "<").replace("-", "<").replace(",", "").replace(".", "") + "<" * n)[:n]
    l1 = campo(f"P<{pais}" + sin_acentos(p.apellidos).replace(" ", "<") + "<<" + sin_acentos(p.nombres).replace(" ", "<"), 44)
    num = campo(p.pasaporte, 9)
    nac = f"{p.nacimiento[0] % 100:02d}{p.nacimiento[1]:02d}{p.nacimiento[2]:02d}"
    ven = f"{p.vencimiento[0] % 100:02d}{p.vencimiento[1]:02d}{p.vencimiento[2]:02d}"
    pers = campo(p.cedula if personal is None else personal, 14)
    control_pers = digito_control(pers) if pers.strip("<") else "<"
    l2 = num + digito_control(num) + pais + nac + digito_control(nac) + p.sexo + ven + digito_control(ven) + pers + control_pers
    compuesto = l2[0:10] + l2[13:20] + l2[21:43]
    return [l1, l2 + digito_control(compuesto)]


def _mrz_td1(p: Persona, numero_doc: str) -> list[str]:
    def campo(t, n):
        return (sin_acentos(t).replace(" ", "<") + "<" * n)[:n]
    doc = campo(numero_doc, 9)
    opc1 = campo(p.cedula, 15)
    l1 = "IDDOM" + doc + digito_control(doc) + opc1
    nac = f"{p.nacimiento[0] % 100:02d}{p.nacimiento[1]:02d}{p.nacimiento[2]:02d}"
    ven = f"{p.vencimiento[0] % 100:02d}{p.vencimiento[1]:02d}{p.vencimiento[2]:02d}"
    l2 = nac + digito_control(nac) + p.sexo + ven + digito_control(ven) + "DOM" + "<" * 11
    compuesto = l1[5:30] + l2[0:7] + l2[8:15] + l2[18:29]
    l2 += digito_control(compuesto)
    l3 = campo(sin_acentos(p.apellidos).replace(" ", "<") + "<<" + sin_acentos(p.nombres).replace(" ", "<"), 30)
    return [l1, l2, l3]


def pasaporte(p: Persona, rng: random.Random, con_mrz: bool = True) -> Image.Image:
    W, H = 1750, 1232
    img = _fondo_degradado(W, H, (226, 236, 232), (214, 226, 236), (240, 242, 236), rng=rng)
    d = ImageDraw.Draw(img)
    ng = (30, 32, 40)
    eti = fuente("arial.ttf", H * 0.02)
    val = fuente("arialbd.ttf", H * 0.031)
    d.text((W * 0.30, H * 0.03), "REPÚBLICA DOMINICANA", font=fuente("arialbd.ttf", H * 0.04), fill=(20, 40, 90))
    d.text((W * 0.30, H * 0.08), "PASAPORTE / PASSPORT", font=fuente("arialbd.ttf", H * 0.03), fill=(20, 40, 90))
    _foto_persona(d, (W * 0.04, H * 0.15, W * 0.27, H * 0.62), rng)
    x1, x2, x3 = W * 0.30, W * 0.52, W * 0.74
    def par(x, y, e, v):
        d.text((x, H * y), e, font=eti, fill=(80, 80, 90))
        d.text((x, H * y + H * 0.025), v, font=val, fill=ng)
    par(x1, 0.14, "Tipo / Type", "P")
    par(x2, 0.14, "Código / Code", "DOM")
    par(x3, 0.14, "Pasaporte No. / Passport No.", p.pasaporte)
    par(x1, 0.22, "Apellidos / Surname", p.apellidos)
    par(x1, 0.30, "Nombres / Given names", p.nombres)
    par(x1, 0.38, "Nacionalidad / Nationality", "DOMINICANA")
    par(x3, 0.38, "Sexo / Sex", p.sexo)
    par(x1, 0.46, "Fecha de nacimiento / Date of birth", fecha_larga(p.nacimiento))
    par(x3, 0.46, "Cédula No.", p.cedula_fmt)
    par(x1, 0.54, "Lugar de nacimiento / Place of birth", p.lugar)
    par(x1, 0.62, "Fecha de expedición / Date of issue", fecha_larga(p.expedicion))
    par(x3, 0.62, "Fecha de vencimiento / Date of expiry", fecha_larga(p.vencimiento))
    par(x1, 0.70, "Autoridad / Authority", "DIRECCION GENERAL DE PASAPORTES")
    if not con_mrz:
        return img.crop((0, 0, W, int(H * 0.79)))
    mrz_f = fuente("consola.ttf", H * 0.052)
    for i, linea in enumerate(_mrz_td3(p)):
        d.text((W * 0.035, H * (0.80 + i * 0.085)), linea, font=mrz_f, fill=(15, 15, 20))
    return img


# Pasaportes de otros países: etiquetas dobles en su idioma + inglés, y dos columnas como los de verdad
# (el sexo junto al lugar de nacimiento; la autoridad junto a la fecha de expedición)
EXTRANJEROS = [
    {"pais": "BRA", "titulo": "REPÚBLICA FEDERATIVA DO BRASIL", "pas": "PASSAPORTE / PASSPORT",
     "et": {"ape": "SOBRENOME / SURNAME", "nom": "NOME / GIVEN NAMES", "nac": "NACIONALIDADE / NATIONALITY",
            "fnac": "DATA DE NASCIMENTO / DATE OF BIRTH", "sexo": "SEXO / SEX", "lugar": "NATURALIDADE / PLACE OF BIRTH",
            "fexp": "DATA DE EXPEDIÇÃO / DATE OF ISSUE", "aut": "AUTORIDADE / AUTHORITY",
            "fven": "VÁLIDO ATÉ / DATE OF EXPIRY"},
     "gent": ("BRASILEIRO", "BRASILEIRA"), "meses": ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET",
                                                    "OUT", "NOV", "DEZ"],
     "lugares": ["SÃO PAULO, SP, BRASIL", "CANINDÉ, CE, BRASIL", "RECIFE, PE, BRASIL"],
     "autoridades": ["POLÍCIA FEDERAL", "SÃO DOMINGOS EMB"]},
    {"pais": "HTI", "titulo": "RÉPUBLIQUE D'HAÏTI", "pas": "PASSEPORT / PASSPORT",
     "et": {"ape": "NOM / SURNAME", "nom": "PRÉNOMS / GIVEN NAMES", "nac": "NATIONALITÉ / NATIONALITY",
            "fnac": "DATE DE NAISSANCE / DATE OF BIRTH", "sexo": "SEXE / SEX", "lugar": "LIEU DE NAISSANCE / PLACE OF BIRTH",
            "fexp": "DATE DE DÉLIVRANCE / DATE OF ISSUE", "aut": "AUTORITÉ / AUTHORITY",
            "fven": "DATE D'EXPIRATION / DATE OF EXPIRY"},
     "gent": ("HAÏTIEN", "HAÏTIENNE"), "meses": ["JANV", "FÉVR", "MARS", "AVR", "MAI", "JUIN", "JUIL", "AOÛT", "SEPT",
                                               "OCT", "NOV", "DÉC"],
     "lugares": ["PORT-AU-PRINCE", "CAP-HAÏTIEN", "JACMEL"],
     "autoridades": ["DIRECTION IMMIGRATION ET EMIGRATION"]},
    {"pais": "ITA", "titulo": "REPUBBLICA ITALIANA", "pas": "PASSAPORTO / PASSPORT",
     "et": {"ape": "COGNOME / SURNAME", "nom": "NOME / NAME", "nac": "CITTADINANZA / NATIONALITY",
            "fnac": "DATA DI NASCITA / DATE OF BIRTH", "sexo": "SESSO / SEX", "lugar": "LUOGO DI NASCITA / PLACE OF BIRTH",
            "fexp": "DATA DI RILASCIO / DATE OF ISSUE", "aut": "AUTORITÀ / AUTHORITY",
            "fven": "DATA DI SCADENZA / DATE OF EXPIRY"},
     "gent": ("ITALIANA", "ITALIANA"), "meses": ["GEN", "FEB", "MAR", "APR", "MAG", "GIU", "LUG", "AGO", "SET",
                                               "OTT", "NOV", "DIC"],
     "lugares": ["ROMA (RM)", "NAPOLI (NA)", "MILANO (MI)"],
     "autoridades": ["MINISTRO AFFARI ESTERI", "QUESTURA DI ROMA"]},
    # como el de verdad: etiquetas en 3 idiomas, en minúsculas y diminutas; todo en una columna y la
    # autoridad debajo del vencimiento
    {"pais": "USA", "titulo": "THE UNITED STATES OF AMERICA", "pas": "PASSPORT", "una_columna": True,
     "et": {"ape": "Surname/Nom/Apellidos", "nom": "Given names/Prénoms/Nombres",
            "nac": "Nationality/Nationalité/Nacionalidad", "fnac": "Date of birth/Date de naissance/Fecha de nacimiento",
            "sexo": "Sex/Sexe/Sexo", "lugar": "Place of birth/Lieu de naissance/Lugar de nacimiento",
            "fexp": "Date of issue/Date de délivrance/Fecha de expedición", "aut": "Authority/Autorité/Autoridad",
            "fven": "Date of expiration/Date d'expiration/Fecha de caducidad"},
     "gent": ("UNITED STATES OF AMERICA", "UNITED STATES OF AMERICA"),
     "meses": ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"],
     "lugares": ["NEW YORK, U.S.A.", "WASHINGTON, D.C., U.S.A.", "NEW JERSEY, U.S.A."],
     "autoridades": ["UNITED STATES DEPARTMENT OF STATE"]},
    # como el mexicano: el sexo y el lugar de nacimiento en el mismo renglón
    {"pais": "MEX", "titulo": "ESTADOS UNIDOS MEXICANOS", "pas": "PASAPORTE / PASSPORT", "una_columna": True,
     "sexo_y_lugar": True,
     "et": {"ape": "Apellidos / Surname", "nom": "Nombres / Given names", "nac": "Nacionalidad / Nationality",
            "fnac": "Fecha de nacimiento / Date of birth", "sexo": "Sexo / Sex",
            "lugar": "Lugar de nacimiento / Place of birth", "fexp": "Fecha de expedición / Date of issue",
            "aut": "Autoridad / Authority", "fven": "Fecha de caducidad / Date of expiry"},
     "gent": ("MEXICANO / MEXICAN", "MEXICANA / MEXICAN"),
     "meses": ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"],
     "lugares": ["GUADALAJARA, JALISCO", "MONTERREY, NUEVO LEON", "PUEBLA, PUEBLA"],
     "autoridades": ["SECRETARIA DE RELACIONES EXTERIORES"]},
]
MESES_EN = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def pasaporte_sin_mrz(p: Persona, rng: random.Random) -> Image.Image:
    """Solo la parte de arriba de la página (la foto se hace sin las líneas <<<)."""
    if rng.random() < 0.35:
        return pasaporte(p, rng, con_mrz=False)
    return pasaporte_extranjero(p, rng, con_mrz=False)


def pasaporte_extranjero(p: Persona, rng: random.Random, con_mrz: bool = True) -> Image.Image:
    m = rng.choice(EXTRANJEROS)
    lugar, autoridad = rng.choice(m["lugares"]), rng.choice(m["autoridades"])
    p.extra.update(pais=m["pais"], lugar=lugar, autoridad=autoridad)
    def fecha(f):   # «21 JAN/JAN 2003»: el mes en su idioma y en inglés
        ing = MESES_EN[f[1] - 1]
        mes = m["meses"][f[1] - 1]
        return f"{f[2]:02d} {mes}/{ing} {f[0]}" if mes != ing else f"{f[2]:02d} {mes} {f[0]}"
    W, H = 1750, 1232
    img = _fondo_degradado(W, H, (230, 236, 226), (220, 228, 238), (242, 240, 236), rng=rng)
    d = ImageDraw.Draw(img)
    ng = (30, 32, 40)
    eti = fuente("arial.ttf", H * 0.019)
    val = fuente("arialbd.ttf", H * 0.03)
    d.text((W * 0.30, H * 0.03), m["titulo"], font=fuente("arialbd.ttf", H * 0.036), fill=(20, 40, 90))
    d.text((W * 0.30, H * 0.075), m["pas"], font=fuente("arialbd.ttf", H * 0.028), fill=(20, 40, 90))
    # el número, arriba a la derecha (en rojo oscuro, como muchos)
    d.text((W * 0.74, H * 0.075), p.pasaporte, font=fuente("arialbd.ttf", H * 0.032), fill=(150, 30, 40))
    _foto_persona(d, (W * 0.04, H * 0.15, W * 0.27, H * 0.62), rng)
    x1, x2 = W * 0.30, W * 0.52
    def par(x, y, e, v):
        d.text((x, H * y), e, font=eti, fill=(80, 80, 90))
        d.text((x, H * y + H * 0.024), v, font=val, fill=ng)
    e = m["et"]
    par(x1, 0.13, e["ape"], p.apellidos)
    par(x1, 0.21, e["nom"], p.nombres)
    par(x1, 0.29, e["nac"], m["gent"][p.sexo == "F"])
    par(x1, 0.37, e["fnac"], fecha(p.nacimiento))
    if m.get("sexo_y_lugar"):          # «F   GUADALAJARA, JALISCO»
        par(x1, 0.45, e["sexo"], p.sexo)
        par(x1 + W * 0.06, 0.45, e["lugar"], lugar)
        par(x1, 0.53, e["fexp"], fecha(p.expedicion))
        par(x1, 0.61, e["fven"], fecha(p.vencimiento))
        par(x1, 0.69, e["aut"], autoridad)
    elif m.get("una_columna"):
        par(x1, 0.44, e["sexo"], p.sexo)
        par(x1, 0.51, e["lugar"], lugar)
        par(x1, 0.58, e["fexp"], fecha(p.expedicion))
        par(x1, 0.65, e["fven"], fecha(p.vencimiento))
        par(x1, 0.72, e["aut"], autoridad)
    else:
        par(x1, 0.45, e["sexo"], p.sexo)
        par(x2, 0.45, e["lugar"], lugar)
        par(x1, 0.53, e["fexp"], fecha(p.expedicion))
        par(x2, 0.53, e["aut"], autoridad)
        par(x1, 0.61, e["fven"], fecha(p.vencimiento))
    if not con_mrz:
        return img.crop((0, 0, W, int(H * 0.79)))
    mrz_f = fuente("consola.ttf", H * 0.052)
    for i, linea in enumerate(_mrz_td3(p, m["pais"], "")):
        d.text((W * 0.035, H * (0.80 + i * 0.085)), linea, font=mrz_f, fill=(15, 15, 20))
    return img


def cedula_reverso(p: Persona, rng: random.Random) -> Image.Image:
    W, H = 1712, 1080
    img = _fondo_degradado(W, H, (236, 222, 234), (210, 222, 240), None, rng=rng)
    d = ImageDraw.Draw(img)
    numero_doc = f"{rng.randrange(10**8):08d}" + rng.choice("0123456789")
    p.extra["numero_doc_td1"] = numero_doc
    d.rectangle((W * 0.06, H * 0.08, W * 0.5, H * 0.45), fill=(250, 250, 250))
    for i in range(18):
        d.rectangle((W * (0.08 + i * 0.022), H * 0.12, W * (0.088 + i * 0.022), H * 0.40), fill=(30, 30, 30))
    mrz_f = fuente("consola.ttf", H * 0.066)
    for i, linea in enumerate(_mrz_td1(p, numero_doc)):
        d.text((W * 0.06, H * (0.62 + i * 0.105)), linea, font=mrz_f, fill=(15, 15, 20))
    return img


def redondear(doc: Image.Image, radio_frac: float = 0.035) -> Image.Image:
    m = Image.new("L", doc.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, doc.width - 1, doc.height - 1), radius=int(doc.width * radio_frac), fill=255)
    rgba = doc.convert("RGBA")
    rgba.putalpha(m)
    return rgba


# ------------------------------------------------------------------ la cámara del teléfono

@dataclass
class Toma:
    """Cómo se hace la foto."""
    video: tuple[int, int] = (1080, 1920)      # ancho x alto del vídeo (en vertical)
    pantalla: tuple[int, int] = (375, 812)     # CSS px de la pantalla
    marco_ancho: float = 0.9                   # fracción del ancho de pantalla que ocupa el marco
    escala: float = 1.0                        # tamaño del documento respecto al marco
    desplazamiento: tuple[float, float] = (0.0, 0.0)
    giro: float = 0.0                          # grados
    perspectiva: float = 0.0                   # 0..0.1 (inclinación del teléfono)
    desenfoque: float = 0.0                    # sigma en px, referido a un documento de 1000 px de ancho
    movimiento: float = 0.0                    # largo del trazo en px (ref. 1000 px)
    ruido: float = 3.0
    luz: float = 1.0                           # multiplicador global
    sombra: float = 0.0                        # 0..0.5 degradado de luz
    reflejo: float = 0.0                       # 0..1 intensidad de un brillo
    mano: bool = True
    fondo: str = "mesa"
    jpeg: int = 88
    foto_completa: bool = False                # Android: además del vídeo, una foto 3024x4032 (takePhoto)
    pantalla_pc: float = 0.0                   # >0: el documento se ve en un monitor; tamaño de su píxel en la foto


def en_monitor(doc: Image.Image, t: Toma, rng: random.Random) -> Image.Image:
    """El documento tal como lo enseña un monitor: a la resolución de la pantalla, con la rejilla de subpíxeles
    RGB (lo que da el moiré al fotografiarla), negros grises, otro color y menos contraste."""
    # la imagen de ejemplo suele ser pequeña (p. ej. 600 px) y el visor la amplía
    origen = rng.choice([600, 800, 1100])
    pequeña = doc.convert("RGB").resize((origen, int(origen * doc.height / doc.width)), Image.LANCZOS)
    # en la pantalla ocupa unos 800-1000 píxeles de ancho
    ancho_px = rng.randint(800, 1000)
    alto_px = int(ancho_px * doc.height / doc.width)
    en_px = np.asarray(pequeña.resize((ancho_px, alto_px), Image.BILINEAR)).astype(np.float32)
    # cada píxel de pantalla → k×k, con tres franjas verticales R, G, B y una raya oscura entre filas
    k = 6
    grande = np.repeat(np.repeat(en_px, k, axis=0), k, axis=1)
    mascara = np.zeros((k, k, 3), np.float32)
    mascara[:k - 1, 0:2, 0] = 1
    mascara[:k - 1, 2:4, 1] = 1
    mascara[:k - 1, 4:6, 2] = 1
    # la óptica del teléfono suaviza la rejilla: queda una modulación (moiré) de ±35 % aprox.
    fuerza = rng.uniform(0.25, 0.45)
    grande *= 1 - fuerza + fuerza * np.tile(mascara, (alto_px, ancho_px, 1)) * 3 * 5 / 6
    # el monitor: el negro no es negro, el blanco algo azulado
    grande = 22 + grande * np.array([0.92, 0.95, 1.0], np.float32) * 0.86
    rgba = np.dstack([np.clip(grande, 0, 255), np.full(grande.shape[:2], 255, np.float32)]).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA")


def marco_en_video(t: Toma, proporcion: float) -> tuple[float, float, float, float]:
    """Dónde cae el marco de la app en el vídeo (misma cuenta que app.js: object-fit cover)."""
    Wp, Hp = t.pantalla
    if proporcion >= 1:
        w = min(Wp * t.marco_ancho, Hp * 0.5 * proporcion)
        top = 0.46
    else:
        w = min(Wp * 0.72, Hp * 0.42 * proporcion)
        top = 0.43
    h = w / proporcion
    vw, vh = t.video
    # como la app: el documento no pasa de una parte del ancho del vídeo (para que el teléfono pueda enfocar)
    ancho_video = max(Wp, Hp * vw / vh)
    if proporcion >= 1:
        parte = 0.78 if abs(proporcion - 125 / 88) < 0.02 else (0.72 if min(vw, vh) < 1500 and not t.foto_completa else 0.62)
        if w > ancho_video * parte:
            w = ancho_video * parte
            h = w / proporcion
    s = max(Wp / vw, Hp / vh)
    ox, oy = (Wp - vw * s) / 2, (Hp - vh * s) / 2
    x, y = (Wp - w) / 2, Hp * top - h / 2
    return (x - ox) / s, (y - oy) / s, w / s, h / s


def _fondo(t: Toma, rng: random.Random) -> np.ndarray:
    vw, vh = t.video
    if t.fondo == "mesa":
        base = np.array([rng.uniform(150, 200), rng.uniform(120, 160), rng.uniform(90, 120)])
        ruido = cv2.GaussianBlur(np.random.default_rng(rng.randrange(1 << 30)).normal(0, 1, (vh // 8, vw // 8)), (0, 0), 3)
        vetas = cv2.resize(ruido, (vw, vh))[..., None] * 18
        img = base[None, None, :] + vetas
    elif t.fondo == "teclado":
        img = np.full((vh, vw, 3), 230.0)
        teclas = np.full((vh, vw, 3), 230.0)
        k = vw // 11
        for fy in range(0, vh, k):
            for fx in range(0, vw, k):
                teclas[fy + 6:fy + k - 6, fx + 6:fx + k - 6] = 45
        img = np.where(np.arange(vh)[:, None, None] < vh * 0.55, teclas, img)
    else:   # oscuro
        img = np.full((vh, vw, 3), rng.uniform(25, 55))
    return np.clip(img, 0, 255).astype(np.float32)


def fotografiar(doc: Image.Image, t: Toma, rng: random.Random) -> tuple[bytes, dict]:
    prop = doc.width / doc.height
    mx, my, mw, mh = marco_en_video(t, prop)
    guia = {"x": mx / t.video[0], "y": my / t.video[1], "w": mw / t.video[0], "h": mh / t.video[1],
            "vw": t.video[0], "vh": t.video[1]}
    vw, vh = t.video
    if t.foto_completa:
        # la foto (4:3) abarca más que el vídeo (16:9): el vídeo es su parte central
        pw, ph = 2400, 3200          # lo que llega al servidor: la app reduce a 3200 px de lado
        esc = ph / vh
        dx = (pw - vw * esc) / 2
        mx, my, mw, mh = dx + mx * esc, my * esc, mw * esc, mh * esc
        vw, vh = pw, ph
    lienzo = _fondo(Toma(**{**t.__dict__, "video": (vw, vh)}), rng)

    # la mano por debajo (palma) y el pulgar por encima del borde izquierdo
    piel = np.array([rng.uniform(150, 200), rng.uniform(110, 150), rng.uniform(85, 120)], np.float32)
    w = mw * t.escala
    h = w / prop
    cx = mx + mw / 2 + t.desplazamiento[0] * mw
    cy = my + mh / 2 + t.desplazamiento[1] * mh
    if t.mano:
        palma = np.zeros((vh, vw), np.uint8)
        cv2.ellipse(palma, (int(cx - w * 0.05), int(cy + h * 0.55)), (int(w * 0.75), int(h * 1.1)), -10, 0, 360, 255, -1)
        a = cv2.GaussianBlur(palma, (0, 0), 6)[..., None] / 255.0
        lienzo = lienzo * (1 - a) + piel * a

    # el documento: giro + perspectiva
    esquinas = np.array([[-w / 2, -h / 2], [w / 2, -h / 2], [w / 2, h / 2], [-w / 2, h / 2]], np.float32)
    ang = math.radians(t.giro)
    rot = np.array([[math.cos(ang), -math.sin(ang)], [math.sin(ang), math.cos(ang)]], np.float32)
    esquinas = esquinas @ rot.T
    esquinas += np.array([[rng.uniform(-1, 1), rng.uniform(-1, 1)] for _ in range(4)], np.float32) * t.perspectiva * w
    esquinas += np.array([cx, cy], np.float32)
    if t.pantalla_pc:
        doc = en_monitor(doc, t, rng)
        rgba = np.asarray(doc).astype(np.float32)        # en pantalla no hay esquinas redondeadas ni borde de plástico
    else:
        rgba = np.asarray(redondear(doc)).astype(np.float32)
    origen = np.array([[0, 0], [doc.width, 0], [doc.width, doc.height], [0, doc.height]], np.float32)
    M = cv2.getPerspectiveTransform(origen, esquinas)
    plano = cv2.warpPerspective(rgba, M, (vw, vh), flags=cv2.INTER_AREA)
    alfa = plano[..., 3:4] / 255.0
    lienzo = lienzo * (1 - alfa) + plano[..., :3] * alfa

    if t.mano:
        pulgar = np.zeros((vh, vw), np.uint8)
        px, py = esquinas[0] * 0.25 + esquinas[3] * 0.75
        cv2.ellipse(pulgar, (int(px - w * 0.02), int(py)), (int(w * 0.09), int(h * 0.06)), 20, 0, 360, 255, -1)
        a = cv2.GaussianBlur(pulgar, (0, 0), 4)[..., None] / 255.0
        lienzo = lienzo * (1 - a) + piel * 0.95 * a

    # luz
    yy, xx = np.mgrid[0:vh, 0:vw].astype(np.float32)
    grad = 1 - t.sombra * (xx / vw * rng.uniform(0.3, 1) + yy / vh * rng.uniform(0.3, 1)) / 1.6
    lienzo = lienzo * (t.luz * grad)[..., None]
    if t.reflejo:
        gx, gy = cx + rng.uniform(-0.3, 0.3) * w, cy + rng.uniform(-0.3, 0.3) * h
        brillo = np.exp(-(((xx - gx) / (w * 0.18)) ** 2 + ((yy - gy) / (h * 0.25)) ** 2))
        lienzo = lienzo + (brillo * 255 * t.reflejo)[..., None]

    # óptica: desenfoque y movimiento, proporcionales al tamaño del documento en la foto
    ref = w / 1000
    if t.desenfoque > 0:
        lienzo = cv2.GaussianBlur(lienzo, (0, 0), t.desenfoque * ref)
    if t.movimiento > 0:
        n = max(3, int(t.movimiento * ref))
        k = np.zeros((n, n), np.float32)
        k[n // 2, :] = 1 / n
        rot_k = cv2.getRotationMatrix2D((n / 2 - 0.5, n / 2 - 0.5), rng.uniform(0, 180), 1)
        k = cv2.warpAffine(k, rot_k, (n, n))
        lienzo = cv2.filter2D(lienzo, -1, k / max(k.sum(), 1e-6))
    lienzo = lienzo + np.random.default_rng(rng.randrange(1 << 30)).normal(0, t.ruido, lienzo.shape)
    final = Image.fromarray(np.clip(lienzo, 0, 255).astype(np.uint8))
    b = io.BytesIO()
    final.save(b, "JPEG", quality=t.jpeg)
    return b.getvalue(), guia


# ------------------------------------------------------------------ comprobación

def verdad(tipo: str, p: Persona) -> dict[str, str]:
    if tipo == "cedula_nueva":
        v = {"numero_cedula": p.cedula_fmt, "nombres": p.nombres, "apellidos": p.apellidos,
             "nacionalidad": "DOMINICANA", "fecha_nacimiento": p.iso(p.nacimiento), "lugar_nacimiento": p.lugar,
             "sexo": p.sexo, "estado_civil": p.estado_civil, "ocupacion": p.ocupacion,
             "fecha_vencimiento": p.iso(p.vencimiento)}
        if p.extra.get("sangre_impresa"):
            v["sangre"] = p.sangre
        return v
    if tipo == "cedula_antigua":
        return {"numero_cedula": p.cedula_fmt, "nombre_completo": f"{p.nombres} {p.apellidos}",
                "nacionalidad": "REPUBLICA DOMINICANA", "fecha_nacimiento": p.iso(p.nacimiento),
                "lugar_nacimiento": p.lugar, "sexo": p.sexo, "estado_civil": p.estado_civil,
                "ocupacion": p.ocupacion, "sangre": p.sangre, "fecha_vencimiento": p.iso(p.vencimiento)}
    if tipo == "pasaporte":
        return {"numero_documento": p.pasaporte, "apellidos": p.apellidos, "nombres": p.nombres,
                "fecha_nacimiento": p.iso(p.nacimiento), "sexo": p.sexo, "fecha_vencimiento": p.iso(p.vencimiento),
                "numero_cedula": p.cedula_fmt, "lugar_nacimiento": p.lugar, "fecha_expedicion": p.iso(p.expedicion),
                "nacionalidad": paises.nacionalidad("DOM", p.sexo), "pais_emisor": paises.pais("DOM"),
                "autoridad": "DIRECCION GENERAL DE PASAPORTES"}
    if tipo == "pasaporte_extranjero":
        pais = p.extra["pais"]
        return {"numero_documento": p.pasaporte, "apellidos": p.apellidos, "nombres": p.nombres,
                "fecha_nacimiento": p.iso(p.nacimiento), "sexo": p.sexo, "fecha_vencimiento": p.iso(p.vencimiento),
                "nacionalidad": paises.nacionalidad(pais, p.sexo), "pais_emisor": paises.pais(pais),
                "lugar_nacimiento": p.extra["lugar"], "fecha_expedicion": p.iso(p.expedicion),
                "autoridad": p.extra["autoridad"]}
    if tipo == "pasaporte_sin_mrz":
        # lo mismo que su modelo, salvo la cédula (en el dominicano solo venía en la MRZ)
        datos = verdad("pasaporte_extranjero" if "pais" in p.extra else "pasaporte", p)
        datos.pop("numero_cedula", None)
        return datos
    if tipo == "cedula_reverso":
        return {"numero_cedula": p.cedula_fmt, "apellidos": p.apellidos, "nombres": p.nombres,
                "fecha_nacimiento": p.iso(p.nacimiento), "sexo": p.sexo, "fecha_vencimiento": p.iso(p.vencimiento)}
    return {}


def _norm(t: str) -> str:
    t = sin_acentos(str(t)).upper().replace(".", "").replace(",", "")
    return " ".join(t.split())


def comparar(esperado: dict[str, str], campos: dict) -> dict[str, tuple[bool, str]]:
    salida = {}
    for k, v in esperado.items():
        leido = (campos.get(k) or {}).get("valor", "")
        ok = _norm(leido) == _norm(v)
        if not ok and k == "nacionalidad" and _norm(v) in ("DOMINICANA", "DOMINICANO", "REPUBLICA DOMINICANA"):
            ok = _norm(leido) in ("DOMINICANA", "DOMINICANO", "REPUBLICA DOMINICANA", "DOM")
        salida[k] = (ok, str(leido))
    return salida


GENERADORES = {"cedula_nueva": cedula_nueva, "cedula_antigua": cedula_antigua, "pasaporte": pasaporte,
               "pasaporte_extranjero": pasaporte_extranjero, "pasaporte_sin_mrz": pasaporte_sin_mrz,
               "cedula_reverso": cedula_reverso}
PEDIDO = {"cedula_nueva": "cedula", "cedula_antigua": "cedula", "cedula_reverso": "cedula", "pasaporte": "pasaporte",
          "pasaporte_extranjero": "pasaporte", "pasaporte_sin_mrz": "pasaporte"}


FINA_RECHAZO = 35      # como app.js: por debajo la app no envía la foto (pide repetirla)
REPARTO_RECHAZO = 0.25  # como app.js: foto movida (todo el detalle en una sola dirección)


def nitidez_app(foto: bytes, guia: dict) -> tuple[float, float]:
    """(nitidez fina, reparto) como los mide app.js en la zona de texto del marco: para saber si la app la enviaría."""
    img = Image.open(io.BytesIO(foto)).convert("L")
    W, H = img.size
    vw, vh = guia["vw"], guia["vh"]
    x, y, w, h = guia["x"], guia["y"], guia["w"], guia["h"]
    if abs(W / H - vw / vh) > 0.03:     # la foto abarca más que el vídeo
        if W / H > vw / vh:
            v = H * vw / vh
            x, w = (W - v) / W / 2 + x * v / W, w * v / W
        else:
            v = W * vh / vw
            y, h = (H - v) / H / 2 + y * v / H, h * v / H
    rx, ry, rw, rh = x * W, y * H, w * W, h * H
    zona = img.crop((int(rx + rw * 0.3), int(ry + rh * 0.15), int(rx + rw * 0.95), int(ry + rh * 0.9)))
    f = min(1000 / rw, 2)
    z = np.asarray(zona).astype(np.float32)
    z = cv2.resize(z, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
    c = 2 * z[1:-1, 1:-1]
    v = [(z[1:-1, :-2] - c + z[1:-1, 2:]).var(), (z[:-2, 1:-1] - c + z[2:, 1:-1]).var(),
         (z[:-2, :-2] - c + z[2:, 2:]).var() / 2, (z[:-2, 2:] - c + z[2:, :-2]).var() / 2]
    return 4 * float(min(v)), float(min(v) / max(v)) if max(v) > 0 else 1.0


def escenarios(rapido: bool) -> list[tuple[str, Toma]]:
    # desenfoque 0.6 = el de una cámara de móvil enfocada (nunca es perfecta)
    base = [
        ("Android 1080p + foto", Toma(foto_completa=True, desenfoque=0.6)),
        ("vídeo 1800x3200", Toma(video=(1800, 3200), desenfoque=0.6)),
        ("iPhone 1080p (solo vídeo)", Toma(desenfoque=0.6)),
        ("4K 2160x3840", Toma(video=(2160, 3840), desenfoque=0.7)),
        ("teclado detrás", Toma(video=(1800, 3200), fondo="teclado", escala=0.9, desenfoque=0.6)),
        ("inclinado 6°", Toma(video=(1800, 3200), giro=6, perspectiva=0.04, desenfoque=0.6)),
        ("algo lejos (85%)", Toma(video=(1800, 3200), escala=0.85, desenfoque=0.6)),
        ("poca luz", Toma(video=(1800, 3200), luz=0.55, ruido=7, sombra=0.3, desenfoque=0.7)),
        ("reflejo", Toma(video=(1800, 3200), reflejo=0.6, desenfoque=0.6)),
        ("enfoque justo", Toma(video=(1800, 3200), desenfoque=1.1)),
        ("borrosa (como la real)", Toma(video=(1800, 3200), desenfoque=2.2)),
        ("pantalla del PC", Toma(video=(1800, 3200), pantalla_pc=1, mano=False, fondo="oscuro", desenfoque=0.6,
                                 reflejo=0.25)),
        ("pantalla del PC + foto", Toma(foto_completa=True, pantalla_pc=1, mano=False, fondo="oscuro", desenfoque=0.6)),
        ("movida", Toma(video=(1800, 3200), movimiento=7)),
    ]
    return base[:4] if rapido else base


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    from lector import leer_documento
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    rapido = "--rapido" in sys.argv
    solo = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--tipos=")), "")
    salida = Path(args[0]) if args else AQUI / "salida_simulador"
    salida.mkdir(parents=True, exist_ok=True)
    rng = random.Random(20261218)
    tipos = solo.split(",") if solo else list(GENERADORES)
    resumen: dict[str, list[int]] = {}
    por_campo: dict[str, list[int]] = {}
    filas = []
    for nombre_esc, toma in escenarios(rapido):
        for tipo in tipos:
            p = persona(rng)
            doc = GENERADORES[tipo](p, rng)
            foto, guia = fotografiar(doc, toma, rng)
            fina, reparto = nitidez_app(foto, guia)
            # como esMovida() de app.js: con muchísimo detalle incluso en la dirección pobre, no es movida (pantallas)
            if fina < FINA_RECHAZO or (reparto < REPARTO_RECHAZO and fina < 70 * 3):
                print(f"[{nombre_esc:22s}] {tipo:15s} → la app NO la envía (nitidez {fina:.0f}, reparto {reparto:.2f}): "
                      "pide repetirla", flush=True)
                filas.append({"escenario": nombre_esc, "tipo": tipo, "rechazada": True, "fina": round(fina, 1)})
                continue
            t0 = time.time()
            r, _ = leer_documento(foto, PEDIDO[tipo], guia)
            seg = time.time() - t0
            esperado = verdad(tipo, p)
            cmp_ = comparar(esperado, r["campos"])
            bien = sum(ok for ok, _ in cmp_.values())
            resumen.setdefault(nombre_esc, [0, 0])
            resumen[nombre_esc][0] += bien
            resumen[nombre_esc][1] += len(cmp_)
            for k, (ok, _) in cmp_.items():
                por_campo.setdefault(f"{tipo}.{k}", [0, 0])
                por_campo[f"{tipo}.{k}"][0] += ok
                por_campo[f"{tipo}.{k}"][1] += 1
            fallos = {k: f"{v[1]!r} (era {esperado[k]!r})" for k, v in cmp_.items() if not v[0]}
            print(f"[{nombre_esc:22s}] {tipo:15s} → {r['tipo']:15s} {bien:2d}/{len(cmp_)}  nivel={r['calidad']['nivel']:8s} "
                  f"nitidez app={fina:5.0f} {seg:4.1f}s", flush=True)
            for k, v in fallos.items():
                print(f"      ✗ {k}: {v}")
            if fallos or r["tipo"] != ("pasaporte" if tipo.startswith("pasaporte") else tipo):
                nombre = f"{len(filas):03d}_{tipo}_{nombre_esc.split()[0]}.jpg"
                (salida / nombre).write_bytes(foto)
            filas.append({"escenario": nombre_esc, "tipo": tipo, "detectado": r["tipo"], "bien": bien,
                          "total": len(cmp_), "nivel": r["calidad"]["nivel"], "fallos": fallos,
                          "segundos": round(seg, 1)})
    print("\n=== Aciertos por escenario")
    for k, (b, n) in resumen.items():
        print(f"  {k:24s} {b:3d}/{n:3d}  {100 * b / max(n, 1):5.1f}%")
    print("\n=== Aciertos por campo")
    for k, (b, n) in sorted(por_campo.items()):
        print(f"  {k:34s} {b:3d}/{n:3d}")
    rechazadas = [f for f in filas if f.get("rechazada")]
    if rechazadas:
        print(f"\n=== Fotos que la app no envía (borrosas: pide repetirlas): {len(rechazadas)}")
        for f in rechazadas:
            print(f"  {f['escenario']:24s} {f['tipo']:15s} nitidez {f['fina']}")
    total = sum(f.get("bien", 0) for f in filas), sum(f.get("total", 0) for f in filas)
    print(f"\nTOTAL leídas {total[0]}/{total[1]} = {100 * total[0] / max(total[1], 1):.1f}%")
    (salida / "resultado.json").write_text(json.dumps(filas, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
