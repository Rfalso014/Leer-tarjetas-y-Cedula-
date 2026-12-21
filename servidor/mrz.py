"""Zona MRZ (las líneas con «<<<<» de pasaportes y documentos de identidad, norma ICAO 9303).

Formatos:
  TD3 (pasaporte): 2 líneas de 44   ·   TD2: 2 de 36   ·   TD1 (tarjeta, reverso de cédula): 3 de 30

El OCR de Windows no tiene un modo MRZ: confunde «<» con «K» o ««», el 0 con la O,
etc. Por eso: (1) se limpia cada línea, (2) se vota carácter a carácter entre varias
lecturas, (3) se fuerza cada posición a lo que puede ser (dígito o letra) y (4) se
comprueban los dígitos de control; si un número no cuadra se prueban las confusiones
típicas hasta que cuadre.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from typing import Any

LARGOS = {"TD3": (44, 2), "TD2": (36, 2), "TD1": (30, 3)}

_A_LETRA = str.maketrans({"0": "O", "1": "I", "2": "Z", "4": "A", "5": "S", "6": "G", "8": "B"})
_A_DIGITO = str.maketrans({"O": "0", "Q": "0", "D": "0", "U": "0", "I": "1", "L": "1", "Z": "2",
                           "S": "5", "B": "8", "G": "6", "T": "7", "A": "4"})


def digito_control(s: str) -> str:
    pesos = (7, 3, 1)
    total = 0
    for i, c in enumerate(s):
        if c.isdigit():
            v = int(c)
        elif "A" <= c <= "Z":
            v = ord(c) - 55
        else:
            v = 0
        total += v * pesos[i % 3]
    return str(total % 10)


def limpiar(linea: str) -> str:
    s = linea.upper()
    s = s.replace("«", "<<").replace("‹", "<").replace("〈", "<").replace("く", "<").replace("≤", "<")
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"[^A-Z0-9<]", "<", s)
    # «KKK» o «<K<» al final o entre rellenos: son «<» mal leídos
    s = re.sub(r"(?<=<)K(?=<)", "<", s)
    s = re.sub(r"K{3,}", lambda m: "<" * len(m.group(0)), s)
    s = re.sub(r"(?<=<)[KC](?=<|$)", "<", s)
    return s


def es_linea_mrz(texto: str) -> bool:
    s = limpiar(texto)
    if not 25 <= len(s) <= 50:
        return False
    # la MRZ no lleva minúsculas ni apenas espacios
    if re.search(r"[a-záéíóúñ]", texto) or texto.count(" ") > 4:
        return False
    rellenos = sum(texto.count(c) for c in "<«‹〈く")
    if rellenos >= 3:
        return True
    return sum(c.isdigit() for c in s) >= 8 and texto.count(" ") <= 2


def _ajustar(linea: str, largo: int) -> str:
    """Deja la línea del largo exacto quitando o poniendo «<» en la tira de relleno más larga."""
    s = linea
    while len(s) > largo:
        tiras = list(re.finditer(r"<+", s))
        if not tiras:
            s = s[:largo]
            break
        t = max(tiras, key=lambda m: len(m.group(0)))
        s = s[:t.start()] + s[t.start() + 1:]
    while len(s) < largo:
        tiras = list(re.finditer(r"<+", s))
        if tiras:
            t = max(tiras, key=lambda m: (len(m.group(0)), m.end() == len(s)))
            s = s[:t.start()] + "<" + s[t.start():]
        else:
            s = s + "<"
    return s


def formato_de(lineas: list[str]) -> str | None:
    if len(lineas) >= 3 and all(26 <= len(x) <= 34 for x in lineas[-3:]):
        return "TD1"
    if len(lineas) >= 2:
        l = sum(len(x) for x in lineas[-2:]) / 2
        if l >= 40:
            return "TD3"
        if l >= 33:
            return "TD2"
    return None


# --------------------------------------------------------- tipos de cada posición
# A letra (o <), N dígito (o <), X cualquiera

def _mascaras(formato: str) -> list[str]:
    if formato == "TD3":
        l1 = "AA" + "AAA" + "A" * 39
        l2 = "X" * 9 + "N" + "AAA" + "N" * 6 + "N" + "A" + "N" * 6 + "N" + "X" * 14 + "N" + "N"
        return [l1, l2]
    if formato == "TD2":
        l1 = "AA" + "AAA" + "A" * 31
        l2 = "X" * 9 + "N" + "AAA" + "N" * 6 + "N" + "A" + "N" * 6 + "N" + "X" * 7 + "N"
        return [l1, l2]
    l1 = "AA" + "AAA" + "X" * 9 + "N" + "X" * 15
    l2 = "N" * 6 + "N" + "A" + "N" * 6 + "N" + "AAA" + "X" * 11 + "N"
    l3 = "A" * 30
    return [l1, l2, l3]


def _forzar(linea: str, mascara: str) -> str:
    salida = []
    for c, m in zip(linea, mascara):
        if c != "<":
            if m == "N":
                c = c.translate(_A_DIGITO)
            elif m == "A":
                c = c.translate(_A_LETRA)
        salida.append(c)
    return "".join(salida)


# --------------------------------------------------------- lectura de los campos

def _fecha(yymmdd: str, futura: bool) -> str | None:
    if not re.fullmatch(r"\d{6}", yymmdd):
        return None
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:])
    hoy = dt.date.today()
    if futura:
        anio = 2000 + yy if yy < 70 else 1900 + yy
    else:
        anio = 2000 + yy if 2000 + yy <= hoy.year else 1900 + yy
    try:
        return dt.date(anio, mm, dd).isoformat()
    except ValueError:
        return None


def _nombres(campo: str) -> tuple[str, str]:
    campo = campo.rstrip("<")
    if "<<" in campo:
        ap, no = campo.split("<<", 1)
    else:
        ap, no = campo, ""
    return ap.replace("<", " ").strip(), no.replace("<", " ").strip()


def _reparar_numero(campo: str, control: str) -> tuple[str, bool]:
    """Si el número no cuadra con su dígito de control, prueba cambiar una letra/dígito confundible."""
    if digito_control(campo) == control:
        return campo, True
    pares = {"0": "O", "O": "0", "1": "I", "I": "1", "5": "S", "S": "5", "8": "B", "B": "8",
             "2": "Z", "Z": "2", "6": "G", "G": "6", "D": "0", "Q": "0"}
    validos = []
    for i, c in enumerate(campo):
        if c in pares:
            nuevo = campo[:i] + pares[c] + campo[i + 1:]
            if digito_control(nuevo) == control:
                validos.append(nuevo)
    if len(validos) == 1:
        return validos[0], True
    return campo, False


def _controles_td(l2: str, formato: str) -> float:
    """Cuántos dígitos de control cuadran en la línea 2 (TD3/TD2) ya forzada. Un número que solo cuadra
    cambiando una letra parecida (0/O, 8/B…) vale algo menos; un «<» en medio del número, menos aún."""
    num, ok_num = _reparar_numero(l2[0:9], l2[9])
    n = 0.0 if not ok_num else (1.0 if num == l2[0:9] else 0.6)
    n -= 0.5 * bool(re.search(r"<[A-Z0-9]", l2[0:9]))
    n += digito_control(l2[13:19]) == l2[19] and _fecha(l2[13:19], False) is not None
    n += digito_control(l2[21:27]) == l2[27] and _fecha(l2[21:27], True) is not None
    if formato == "TD3":
        if l2[28:42].strip("<"):
            n += digito_control(l2[28:42]) == l2[42]
        n += digito_control(num + l2[9] + l2[13:20] + l2[21:43]) == l2[43]
    else:
        n += digito_control(num + l2[9] + l2[13:20] + l2[21:35]) == l2[35]
    n -= l2[20] not in "MF<"
    return n


def _comodines(l2: str) -> str:
    """«?» = carácter que no se pudo leer. En un campo con dígito de control, si solo falta uno,
    el dígito de control dice cuál es; en el resto se toma por «<»."""
    if "?" not in l2:
        return l2
    s = list(l2)
    campos = ((0, 9, 9, "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ<"), (13, 19, 19, "0123456789"), (21, 27, 27, "0123456789"))
    for a, b, c, opciones in campos:
        huecos = [i for i in range(a, b) if s[i] == "?"]
        if len(huecos) == 1 and s[c] != "?":
            h = huecos[0]
            resto = [ch for ch in s[a:b] if ch != "?"]
            if resto and all(ch.isdigit() for ch in resto):
                # un número todo de cifras (como casi todos los pasaportes): con cifras solas el dígito de
                # control da una única respuesta; con letras habría varias
                opciones = "0123456789"
            buenas = [o for o in opciones if digito_control("".join(s[a:h]) + o + "".join(s[h + 1:b])) == s[c]]
            if len(buenas) == 1:
                s[h] = buenas[0]
    # los dígitos de control sin leer se dejan en «?»: los completa _completar_controles
    controles = {9, 19, 27, 42, 43} if len(s) == 44 else {9, 19, 27, 35}
    return "".join("<" if ch == "?" and i not in controles else ch for i, ch in enumerate(s))


def _completar_controles(l2: str, formato: str) -> str:
    """Un dígito de control que no se pudo leer (suele pasar con los dos últimos, al borde de la foto) se
    calcula a partir de su campo, si el campo se leyó entero. El campo queda sin comprobar, pero sus
    datos no se pierden; el de conjunto (el último) solo si los demás cuadran."""
    if "?" not in l2:
        return l2
    s = list(l2)
    campos = [(0, 9, 9), (13, 19, 19), (21, 27, 27)] + ([(28, 42, 42)] if formato == "TD3" else [])
    for a, b, c in campos:
        if s[c] == "?":
            campo = "".join(s[a:b])
            s[c] = digito_control(campo) if "?" not in campo else "<"
    ultimo = 43 if formato == "TD3" else 35
    if s[ultimo] == "?":
        x = "".join(s)
        propios = all(digito_control(x[a:b]) == x[c] for a, b, c in campos)
        compuesto = x[0:10] + x[13:20] + x[21:43] if formato == "TD3" else x[0:10] + x[13:20] + x[21:35]
        s[ultimo] = digito_control(compuesto) if propios and "?" not in compuesto else "<"
    return "".join(s)


# cifras que el OCR confunde entre sí en la letra de la MRZ (un 6 abierto parece un 0, etc.)
_CIFRAS_PARECIDAS = {"0": "689", "6": "085", "8": "0369", "9": "08", "5": "6", "3": "8", "1": "7", "7": "1"}
_LETRA_CIFRA = {"T": "7", "O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "B": "8",
                "G": "6", "A": "4", "7": "T", "0": "O", "1": "I", "5": "S", "8": "B", "4": "A", "2": "Z", "6": "G"}


def _reparar_campo(s: list[str], a: int, b: int, c: int, cambios: dict[str, str], fecha: bool | None) -> int:
    """Si el campo s[a:b] no cuadra con su dígito de control s[c], prueba a cambiar UN carácter por otro
    que se le parezca. Solo se acepta si hay una única forma de que cuadre (y, en una fecha, que sea una
    fecha que existe). Devuelve 1 si lo cambió."""
    campo = "".join(s[a:b])
    if not s[c].isdigit() or "?" in campo or digito_control(campo) == s[c]:
        return 0
    if fecha is not None and _fecha(campo, fecha) is None and not campo.isdigit():
        return 0
    validos = set()
    for i, ch in enumerate(campo):
        for otro in cambios.get(ch, ""):
            nuevo = campo[:i] + otro + campo[i + 1:]
            if digito_control(nuevo) == s[c] and (fecha is None or _fecha(nuevo, fecha) is not None):
                validos.add(nuevo)
    if len(validos) != 1:
        return 0
    s[a:b] = list(validos.pop())
    return 1


def _reparar_fechas(l2: str, formato: str) -> tuple[str, int]:
    """Fechas (y, en el pasaporte, el número personal) con una cifra mal leída: el dígito de control dice
    cuál. Devuelve la línea y cuántos campos se cambiaron."""
    s = list(l2)
    n = _reparar_campo(s, 13, 19, 19, _CIFRAS_PARECIDAS, False)
    n += _reparar_campo(s, 21, 27, 27, _CIFRAS_PARECIDAS, True)
    if formato == "TD3" and l2[28:42].strip("<"):
        n += _reparar_campo(s, 28, 42, 42, _LETRA_CIFRA, None)
    return "".join(s), n


def _mejor_linea2(l2: str, formato: str) -> str:
    """La línea 2 bien alineada. Si al leer se pierde un «<» suelto (o sobra un carácter), todo lo de
    detrás se corre una posición y no cuadra ningún dígito de control. Se prueba a poner o quitar
    un carácter en cada sitio y se queda la versión con más dígitos de control correctos."""
    largo = LARGOS[formato][0]
    mascara = _mascaras(formato)[1]

    def nota(cand: str) -> tuple[float, str]:
        antes = _forzar(_comodines(_ajustar(cand, largo)), mascara)
        forzada, reparados = _reparar_fechas(_completar_controles(antes, formato), formato)
        # un dígito de control calculado (no leído) no comprueba nada: casi no suma; un campo reparado
        # cambiando una cifra parecida, algo menos que uno que cuadró tal cual
        return _controles_td(forzada, formato) - 0.9 * antes.count("?") - 0.4 * reparados, forzada

    mejor_n, mejor = nota(l2)
    for i in range(len(l2) + 1):                       # ~90 pruebas: milisegundos
        for cand in (l2[:i] + "<" + l2[i:], l2[:i] + l2[i + 1:]):
            n, forzada = nota(cand)
            if n > mejor_n:
                mejor_n, mejor = n, forzada
    return mejor


def _alinear_nombres(l1: str, nacionalidad: str) -> str:
    """Si la foto corta el borde izquierdo, la línea de los nombres pierde el «P<» del principio y todo se
    corre. El país emisor va en las posiciones 2-4 y casi siempre coincide con la nacionalidad de la
    línea 2: si aparece algo antes o después, se recoloca."""
    if not re.fullmatch(r"[A-Z]{3}", nacionalidad or "") or l1[2:5] == nacionalidad:
        return l1
    j = l1.find(nacionalidad, 0, 6)
    if j < 0 or j == 2:
        return l1
    previo = l1[j - 2:j] if j >= 2 else "P<"[:2 - j] + l1[:j]
    if not re.fullmatch(r"[A-Z][A-Z<]", previo):
        previo = "P<"
    return previo + l1[j:]


def _sin_dudas_nombre(l1: str) -> str:
    """En la línea de los nombres, un «?» pegado a rellenos es un «<»."""
    return re.sub(r"(?<=<)\?+|\?+(?=<)", lambda m: "<" * len(m.group(0)), l1)


def interpretar(lineas: list[str]) -> dict[str, Any] | None:
    """Lineas ya limpias → campos + qué dígitos de control cuadran."""
    formato = formato_de(lineas)
    if not formato:
        return None
    largo, n = LARGOS[formato]
    if formato in ("TD3", "TD2"):
        l2 = _mejor_linea2(lineas[-1], formato)
        crudo = _alinear_nombres(_sin_dudas_nombre(lineas[-2]), l2[10:13])
        l1 = _forzar(_ajustar(crudo, largo), _mascaras(formato)[0])
        ls = [l1, l2]
    else:
        ls = [_ajustar(x, largo) for x in lineas[-n:]]
        ls = [_forzar(x, m) for x, m in zip(ls, _mascaras(formato))]
    controles: dict[str, bool] = {}
    r: dict[str, Any] = {"formato": formato, "lineas": ls}
    if formato in ("TD3", "TD2"):
        l1, l2 = ls
        r["tipo"] = l1[:2].replace("<", "")
        r["pais_emisor"] = l1[2:5].replace("<", "")
        r["apellidos"], r["nombres"] = _nombres(l1[5:])
        num, ok = _reparar_numero(l2[0:9], l2[9])
        r["numero_documento"] = num.replace("<", "")
        controles["numero_documento"] = ok
        r["nacionalidad"] = l2[10:13].replace("<", "")
        r["fecha_nacimiento"] = _fecha(l2[13:19], False)
        controles["fecha_nacimiento"] = digito_control(l2[13:19]) == l2[19]
        r["sexo"] = l2[20] if l2[20] in "MF" else ""
        r["fecha_vencimiento"] = _fecha(l2[21:27], True)
        controles["fecha_vencimiento"] = digito_control(l2[21:27]) == l2[27]
        if formato == "TD3":
            r["numero_personal"] = l2[28:42].replace("<", "")
            if l2[28:42].strip("<"):
                controles["numero_personal"] = digito_control(l2[28:42]) == l2[42]
            compuesto = l2[0:10] + l2[13:20] + l2[21:43]
            controles["general"] = digito_control(compuesto) == l2[43]
        else:
            r["datos_opcionales"] = l2[28:35].replace("<", "")
            compuesto = l2[0:10] + l2[13:20] + l2[21:35]
            controles["general"] = digito_control(compuesto) == l2[35]
    else:
        l1, l2, l3 = ls
        r["tipo"] = l1[:2].replace("<", "")
        r["pais_emisor"] = l1[2:5].replace("<", "")
        num, ok = _reparar_numero(l1[5:14], l1[14])
        r["numero_documento"] = num.replace("<", "")
        controles["numero_documento"] = ok
        r["datos_opcionales"] = (l1[15:30].replace("<", " ").strip() + " " + l2[18:29].replace("<", " ").strip()).strip()
        r["fecha_nacimiento"] = _fecha(l2[0:6], False)
        controles["fecha_nacimiento"] = digito_control(l2[0:6]) == l2[6]
        r["sexo"] = l2[7] if l2[7] in "MF" else ""
        r["fecha_vencimiento"] = _fecha(l2[8:14], True)
        controles["fecha_vencimiento"] = digito_control(l2[8:14]) == l2[14]
        r["nacionalidad"] = l2[15:18].replace("<", "")
        compuesto = l1[5:30] + l2[0:7] + l2[8:15] + l2[18:29]
        controles["general"] = digito_control(compuesto) == l2[29]
        r["apellidos"], r["nombres"] = _nombres(l3)
    r["controles"] = controles
    r["valida"] = all(controles.values())
    return r


# --------------------------------------------------------- votar entre lecturas

def lineas_de_lectura(lineas_ocr: list[str]) -> list[str]:
    """De todas las líneas de una lectura, las que parecen MRZ (el bloque de abajo)."""
    return [limpiar(t) for t in lineas_ocr if es_linea_mrz(t)]


def _mejor_linea_nombres(r: dict[str, Any], candidatas: list[dict[str, Any]]) -> dict[str, Any]:
    """TD3/TD2: la línea de los nombres no lleva dígito de control, así que no tiene por qué salir de la
    misma lectura que la línea 2. Se elige aparte: la más completa, que empiece por el tipo de documento
    y cuyo país coincida con la nacionalidad de la línea 2."""
    if r["formato"] not in ("TD3", "TD2"):
        return r
    largo = LARGOS[r["formato"]][0]
    nacionalidad = r["lineas"][1][10:13]
    def nota(c: dict[str, Any]) -> tuple[float, int]:
        crudo = c["_crudas"][-2]
        l1 = c["lineas"][0]
        n = crudo.count("?") + abs(len(crudo) - largo)
        n += 3 * (not crudo[:1].isalpha() or crudo[1:2] not in ("<",) and not crudo[1:2].isalpha())
        n += 2 * (l1[2:5] != nacionalidad)
        return n, -sum(1 for o in candidatas if o["lineas"][0] == l1)
    mejor = min(candidatas, key=nota)
    if mejor["lineas"][0] == r["lineas"][0] or nota(mejor) >= nota(r):
        return r
    nueva = interpretar([mejor["_crudas"][-2], r["lineas"][1]])
    return nueva if nueva and nueva["valida"] else r


def votar(lecturas: list[list[str]]) -> dict[str, Any] | None:
    """Junta las MRZ de varias lecturas. Primero, si alguna lectura sola ya cuadra
    entera, esa; si no, voto carácter a carácter."""
    candidatas = []
    for ls in lecturas:
        r = interpretar(ls) if ls else None
        if r:
            # lo que hubo que inventar: caracteres sin leer y casillas de más o de menos
            r["_dudas"] = sum(l.count("?") + abs(len(l) - LARGOS[r["formato"]][0]) for l in ls)
            r["_crudas"] = ls
            candidatas.append(r)
    if not candidatas:
        return None
    formato = Counter(c["formato"] for c in candidatas).most_common(1)[0][0]
    del_formato = [c for c in candidatas if c["formato"] == formato]
    buenas = [c for c in del_formato if c["valida"]]
    if buenas:
        # la que más lecturas repiten; a igualdad, la que menos hubo que completar
        conteo = Counter("".join(c["lineas"]) for c in buenas)
        dudas = {}
        for c in buenas:
            k = "".join(c["lineas"])
            dudas[k] = min(dudas.get(k, 999), c["_dudas"])
        mejor = max(conteo, key=lambda k: (conteo[k], -dudas[k]))
        r = next(c for c in buenas if "".join(c["lineas"]) == mejor)
        r = _mejor_linea_nombres(r, del_formato)
        r["votos"] = sum(1 for c in del_formato if "".join(c["lineas"][1:]) == "".join(r["lineas"][1:]))
        r["lecturas"] = len(del_formato)
        return r
    largo, n = LARGOS[formato]
    # una lectura casi en blanco (foto borrosa: todo «?») no vota: taparía a las que sí leyeron algo
    menos = min(c["_dudas"] for c in del_formato)
    del_formato = [c for c in del_formato if c["_dudas"] <= menos + largo // 4] or del_formato
    votadas = []
    for i in range(n):
        columnas = [c["lineas"][i] for c in del_formato]
        votadas.append("".join(Counter(col[k] for col in columnas).most_common(1)[0][0] for k in range(largo)))
    r = interpretar(votadas) or del_formato[0]
    r["votos"] = 0
    r["lecturas"] = len(del_formato)
    return r
