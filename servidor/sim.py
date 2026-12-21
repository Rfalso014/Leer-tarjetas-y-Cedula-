"""Leer el carné de una tarjeta SIM: ICCID (el número largo, 89…), PIN y PUK.

El ICCID se toma del código de barras cuando se puede (el del PC o el que leyó el móvil en
vivo) y, si no, del texto impreso; siempre se comprueba con su dígito verificador (Luhn).
"""

from __future__ import annotations

import re
import time
from collections import Counter
from typing import Any

import numpy as np
from PIL import Image, ImageOps

import imagen
import ocr
from lector import _campo, _preparar

ETIQUETAS = {"iccid": "ICCID (número de la SIM)", "pin": "PIN", "puk": "PUK"}
REQUERIDOS = ["iccid", "pin", "puk"]

VERSIONES = [
    ("es-ES", "gris", 2200),
    ("en-US", "gris", 2200),
    ("es-ES", "realce", 2800),
    ("en-US", "nitidez", 2800),
    ("es-ES", "rojo", 2200),
]

A_DIGITO = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "I": "1", "l": "1", "|": "1", "!": "1",
                          "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2", "?": "7", "G": "6"})


def luhn(numero: str) -> bool:
    if not numero.isdigit():
        return False
    total = 0
    for i, c in enumerate(reversed(numero)):
        n = int(c)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def es_iccid(numero: str) -> bool:
    return bool(re.fullmatch(r"89\d{17,18}", numero))


def _con_luhn(digitos: str) -> list[str]:
    """Los ICCID que cumplen el dígito verificador dentro de una tira de dígitos: en cada «89» se prueban
    20 y luego 19 dígitos (así un dígito de más pegado al final o un «8» suelto delante no lo estropean).
    Idea tomada del lector de SIM de referencia (lector_sim.html)."""
    salida = []
    pos = digitos.find("89")
    while pos != -1 and pos <= len(digitos) - 19:
        salto = 1
        for largo in (20, 19):
            n = digitos[pos:pos + largo]
            # 19 solo si ahí acaba el número: si sigue un dígito, es uno de 20 mal leído (y el voto lo arregla)
            if len(n) == largo and luhn(n) and (largo == 20 or pos + 19 == len(digitos)):
                salida.append(n)
                salto = largo
                break
        pos = digitos.find("89", pos + salto)
    return salida


def iccids_en(texto: str) -> list[str]:
    """ICCID que aparecen en un texto, enteros o partidos en dos renglones de dígitos
    (en el chip suele ir «8901020012» encima de «6649835554»). Primero los que cumplen el dígito
    verificador; si no hay, lo que más se parece (para votar dígito a dígito entre lecturas)."""
    renglones = []
    for linea in texto.split("\n"):
        limpio = re.sub(r"[\s\-.]", "", linea)
        if len(limpio) >= 6 and sum(c.isdigit() for c in limpio) >= 0.75 * len(limpio):
            renglones.append(re.sub(r"\D", "", limpio.translate(A_DIGITO)))
    tiras = renglones + [a + b for a, b in zip(renglones, renglones[1:])]
    buenos = [n for t in tiras for n in _con_luhn(t)]
    if buenos:
        return list(dict.fromkeys(buenos))
    vistos = [m for r in renglones for m in re.findall(r"89\d{17,18}", r)]
    vistos += [t for t in tiras[len(renglones):] if es_iccid(t)]
    return list(dict.fromkeys(vistos))


def _arreglar_con_luhn(votado: str, lecturas: list[str]) -> str:
    """Si el número votado no cumple el dígito verificador, prueba en las posiciones donde las lecturas
    no coinciden los otros dígitos que se vieron allí (también en lecturas que solo vieron la primera mitad).
    Solo vale si sale una única opción correcta."""
    opciones = set()
    for i in range(len(votado)):
        for d in {n[i] for n in lecturas if len(n) > i} - {votado[i]}:
            prueba = votado[:i] + d + votado[i + 1:]
            if luhn(prueba):
                opciones.add(prueba)
    return opciones.pop() if len(opciones) == 1 else ""


def _casi_igual(a: str, b: str) -> bool:
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 2


def _pin_puk(texto: str) -> dict[str, str]:
    t = texto.upper().replace("P1N", "PIN").replace("PlN", "PIN")
    salida = {}
    m = re.search(r"\bPIN\s*1?\s*[:;.]?\s*([0-9OIl]{4,8})\b", t)
    if m:
        salida["pin"] = m.group(1).translate(A_DIGITO)
    m = re.search(r"\bPUK\s*1?\s*[:;.]?\s*([0-9OIl]{8})\b", t)
    if m:
        salida["puk"] = m.group(1).translate(A_DIGITO)
    return salida


def _puntos(lectura: ocr.Lectura) -> float:
    """Cuánto «parece» un carné de SIM bien orientado."""
    texto = lectura.texto.upper()
    p = 0.0
    p += 3 if re.search(r"\bPIN\b", texto) else 0
    p += 3 if re.search(r"\bPUK\b", texto) else 0
    p += 4 if iccids_en(lectura.texto) else 0
    p += 1 if "CLARO" in texto or "ALTICE" in texto or "VIVA" in texto else 0
    p += sum(1 for w in lectura.palabras if re.fullmatch(r"\d{4,}", w.t)) * 0.5
    return p


def _codigos(img: Image.Image) -> list[dict[str, str]]:
    try:
        import zxingcpp
    except ImportError:
        return []
    gris = img.convert("L")
    pruebas = [gris, ImageOps.autocontrast(gris, cutoff=2)]
    if max(gris.size) > 1800:
        f = 1800 / max(gris.size)
        pruebas.append(gris.resize((int(gris.width * f), int(gris.height * f))))
    salida = []
    for p in pruebas:
        try:
            res = zxingcpp.read_barcodes(np.asarray(p), try_rotate=True, try_downscale=True)
        except Exception:  # noqa: BLE001
            continue
        for r in res:
            if r.text and r.text not in [s["texto"] for s in salida]:
                salida.append({"formato": str(r.format).split(".")[-1], "texto": r.text, "origen": "pc"})
        if salida:
            break
    return salida


def leer_sim(contenido: bytes, guia: dict[str, Any] | None = None,
             codigos_movil: list[str] | None = None) -> tuple[dict[str, Any], Image.Image]:
    t0 = time.time()
    original = imagen.cargar(contenido)
    bases: dict[str, Image.Image] = {}
    recorte = imagen.recortar_guia(original, guia)
    if recorte is not None:
        bases["marco"] = recorte
    bases["foto"] = original

    # 1) orientación: el carné suele ir en vertical, pero se prueba en los cuatro sentidos
    #    (los cuatro giros a la vez: el OCR los reparte entre sus procesos)
    mejor = None
    for nombre, img in bases.items():
        pruebas = []
        for g in (0, 180, 90, 270):
            prueba, esc = imagen.a_tamano(imagen.girar(img, g).convert("L"), 2000)
            pruebas.append((prueba, "es-ES", esc, f"{nombre}-giro{g}"))
        for g, lectura in zip((0, 180, 90, 270), ocr.leer(pruebas)):
            puntos = _puntos(lectura)
            if mejor is None or puntos > mejor[0]:
                mejor = (puntos, nombre, g, lectura)
        if mejor[0] >= 10:
            break
    _, nombre_base, giro, primera = mejor
    base = imagen.girar(bases[nombre_base], giro)

    # 2) varias lecturas
    versiones = []
    for idioma, como, lado in VERSIONES:
        img, esc = imagen.a_tamano(_preparar(base, como), lado)
        versiones.append((img, idioma, esc, f"{idioma}-{como}-{lado}"))
    lecturas = ocr.leer(versiones) + [primera]
    total = len(lecturas)

    # 3) códigos de barras: los del PC y los que leyó el móvil en vivo
    codigos = _codigos(base) or _codigos(original)
    for c in codigos_movil or []:
        c = str(c).strip()[:64]
        if c and c not in [x["texto"] for x in codigos]:
            codigos.append({"formato": "movil", "texto": c, "origen": "movil"})
    iccid_codigo = [re.sub(r"\D", "", c["texto"]) for c in codigos]
    iccid_codigo = [n for n in iccid_codigo if es_iccid(n) and luhn(n)]

    # 4) el voto
    campos: dict[str, dict[str, Any]] = {}
    impresos = [n for l in lecturas for n in iccids_en(l.texto)]
    validos = [n for n in impresos if luhn(n)]
    if iccid_codigo:
        valor = Counter(iccid_codigo).most_common(1)[0][0]
        motivo = ""
        if validos and Counter(validos).most_common(1)[0][0] != valor:
            motivo = f"el número impreso ({Counter(validos).most_common(1)[0][0]}) no coincide con el código de barras"
        campos["iccid"] = _campo(valor, total, total, total, motivo, dudoso=bool(motivo))
    elif validos:
        valor = Counter(validos).most_common(1)[0][0]
        otros = {v for v in validos if v != valor}
        # las lecturas que solo fallan en uno o dos dígitos también cuentan a favor
        votos = sum(1 for n in impresos if _casi_igual(n, valor))
        campos["iccid"] = _campo(valor, votos, len(impresos), total,
                                 f"otra lectura da {sorted(otros)[0]}" if otros else "")
    elif impresos:
        largo = Counter(len(n) for n in impresos).most_common(1)[0][0]
        mismos = [n for n in impresos if len(n) == largo]
        votado = "".join(Counter(n[i] for n in mismos).most_common(1)[0][0] for i in range(largo))
        # trozos que empiezan por 89 (p. ej. solo el primer renglón del número), de todas las lecturas
        trozos = [m for l in lecturas for m in re.findall(r"89\d{6,}", re.sub(r"[\s\-.]", "", l.texto.translate(A_DIGITO)))]
        arreglado = _arreglar_con_luhn(votado, mismos + trozos)
        if luhn(votado):
            campos["iccid"] = _campo(votado, len(mismos), len(impresos), total, "armado dígito a dígito entre lecturas")
        elif arreglado:
            campos["iccid"] = _campo(arreglado, 0, len(impresos), total,
                                     "un dígito dudoso se corrigió con el dígito verificador: compruébalo", dudoso=True)
        else:
            campos["iccid"] = _campo(votado, 0, len(impresos), total,
                                     "el dígito verificador no cuadra: revisa el número", dudoso=True)

    for clave in ("pin", "puk"):
        vistos = [v for l in lecturas if (v := _pin_puk(l.texto).get(clave))]
        if vistos:
            valor, votos = Counter(vistos).most_common(1)[0]
            campos[clave] = _campo(valor, votos, len(vistos), total)

    # 5) calidad y mensajes
    cal = imagen.calidad(base)
    cal["documento_detectado"] = False
    cal["origen"] = nombre_base
    cal["palabras"] = int(np.median([len(l.palabras) for l in lecturas])) if lecturas else 0
    faltantes = [k for k in REQUERIDOS if not campos.get(k, {}).get("valor")]
    errores, avisos = [], []
    if cal["nitidez"] < 40:
        errores.append("La foto está borrosa: mantén el teléfono quieto y toca la pantalla para enfocar.")
    if cal["brillo"] < 60:
        errores.append("Hay poca luz: busca un sitio más iluminado o enciende la linterna.")
    if cal["reflejo_zona"] > 0.35:
        errores.append("Hay un reflejo fuerte (el plástico brilla): inclina un poco la tarjeta.")
    if faltantes:
        errores.append("No se pudo leer: " + ", ".join(ETIQUETAS[k] for k in faltantes) + ".")
    if "iccid" in campos and not iccid_codigo:
        avisos.append("El código de barras no se leyó; el número sale del texto impreso: compruébalo.")
    dudosos = [k for k, c in campos.items() if c.get("dudoso")]
    if dudosos:
        avisos.append(f"Revisa los datos marcados en amarillo ({len(dudosos)}).")
    cal.update({"nivel": "repetir" if errores else ("revisar" if avisos else "buena"),
                "errores": errores, "avisos": avisos})

    salida = {}
    for k in REQUERIDOS:
        if k in campos:
            c = campos[k]
            c.update(etiqueta=ETIQUETAS[k], mostrar=c["valor"], requerido=True)
            salida[k] = c
    resultado = {
        "tipo": "sim",
        "tipo_nombre": "Tarjeta SIM",
        "campos": salida,
        "faltantes": [{"clave": k, "etiqueta": ETIQUETAS[k]} for k in faltantes],
        "completo": not faltantes,
        "mrz": None,
        "codigos": codigos,
        "calidad": cal,
        "giro": giro,
        "inclinacion": 0.0,
        "texto": max(lecturas, key=lambda l: len(l.palabras)).texto if lecturas else "",
        "lecturas": total,
        "segundos": round(time.time() - t0, 1),
    }
    return resultado, base


if __name__ == "__main__":
    import json
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    with open(sys.argv[1], "rb") as f:
        r, _ = leer_sim(f.read())
    print(json.dumps({k: r[k] for k in ("campos", "codigos", "calidad", "giro", "segundos")}, ensure_ascii=False, indent=1))
