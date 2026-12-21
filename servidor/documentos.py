"""Sacar los campos de cada documento a partir de una lectura del OCR.

La idea: se buscan las etiquetas impresas («Fecha de nacimiento», «SEXO:»…) y el
valor es lo que hay debajo (cédula nueva, pasaporte) o a la derecha (cédula
antigua). Se trabaja con las cajas de las palabras, no con las líneas del OCR,
porque el OCR a veces junta dos columnas en una línea.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from statistics import median
from typing import Callable

import mrz
from ocr import Lectura, Palabra
from textos import (cedulas_en, estado_civil_de, fecha_de, nombre_de, normalizar, parecido,
                    sangre_de, sexo_de, texto_de)


@dataclass
class Campo:
    clave: str
    variantes: list[str]
    modo: str            # "debajo" | "derecha"
    tipo: str            # nombre | texto | fecha | sexo | estado_civil | sangre | cedula
    lineas: int = 1


CEDULA_NUEVA = [
    Campo("numero_cedula", ["NUMERO DE CEDULA"], "debajo", "cedula"),
    Campo("nombres", ["NOMBRE", "NOMBRES"], "debajo", "nombre", 3),
    Campo("apellidos", ["APELLIDO", "APELLIDOS"], "debajo", "nombre", 3),
    Campo("nacionalidad", ["NACIONALIDAD"], "debajo", "texto"),
    Campo("fecha_nacimiento", ["FECHA DE NACIMIENTO"], "debajo", "fecha"),
    Campo("lugar_nacimiento", ["LUGAR DE NACIMIENTO"], "debajo", "texto"),
    Campo("ocupacion", ["OCUPACION U OFICIO"], "debajo", "texto"),
    Campo("estado_civil", ["ESTADO CIVIL"], "debajo", "estado_civil"),
    Campo("sexo", ["SEXO"], "debajo", "sexo"),
    Campo("fecha_vencimiento", ["VIGENCIA HASTA"], "derecha", "fecha"),
]

CEDULA_ANTIGUA = [
    Campo("lugar_nacimiento", ["LUGAR DE NACIMIENTO"], "debajo", "texto"),
    Campo("fecha_nacimiento", ["FECHA DE NACIMIENTO"], "debajo", "fecha"),
    Campo("nacionalidad", ["NACIONALIDAD"], "derecha", "texto"),
    Campo("sexo", ["SEXO"], "derecha", "sexo"),
    Campo("sangre", ["SANGRE"], "derecha", "sangre"),
    Campo("estado_civil", ["ESTADO CIVIL"], "derecha", "estado_civil"),
    Campo("ocupacion", ["OCUPACION"], "derecha", "texto"),
    Campo("fecha_vencimiento", ["FECHA DE EXPIRACION"], "debajo", "fecha"),
]

# Las etiquetas del pasaporte cambian con el país: español, portugués, francés, italiano, alemán e inglés
# (casi todos las traen dobles: «NATURALIDADE / PLACE OF BIRTH»)
PASAPORTE = [
    Campo("lugar_nacimiento", ["LUGAR DE NACIMIENTO", "NATURALIDADE", "LOCAL DE NASCIMENTO", "LIEU DE NAISSANCE",
                               "LUOGO DI NASCITA", "GEBURTSORT", "PLACE OF BIRTH"], "debajo", "texto"),
    Campo("fecha_expedicion", ["FECHA DE EXPEDICION", "FECHA DE EMISION", "DATA DE EXPEDICAO", "DATA DE EMISSAO",
                               "DATE DE DELIVRANCE", "DATA DI RILASCIO", "AUSSTELLUNGSDATUM", "DATE OF ISSUE"],
          "debajo", "fecha"),
    Campo("autoridad", ["AUTORIDAD", "AUTORIDADE", "AUTORITE", "AUTORITA", "BEHORDE", "ISSUING AUTHORITY",
                        "AUTHORITY"], "debajo", "texto"),
]

# otras etiquetas de pasaporte en esos idiomas: no son de ningún campo de aquí, pero sus palabras nunca son
# un valor (y así «NACIONALIDADE» no se confunde con «NATURALIDADE»)
# (sin palabras cortas como «NOM» o «NAME»: un nombre que empiece así se tomaría por etiqueta)
OTRAS_PASAPORTE = ["NACIONALIDADE", "NATIONALITE", "NAZIONALITA", "STAATSANGEHORIGKEIT", "SOBRENOME",
                   "PRENOMS", "COGNOME", "VORNAMEN", "DATA DE NASCIMENTO", "DATE DE NAISSANCE",
                   "DATA DI NASCITA", "GEBURTSTAG", "VALIDO ATE", "DATE D EXPIRATION", "SCADENZA", "GULTIG BIS",
                   "PAIS EMISSOR", "PAYS EMETTEUR", "ISSUING COUNTRY", "COUNTRY CODE", "IDENTIDADE NO", "PERSONAL NO",
                   "SEXE", "SESSO", "GESCHLECHT", "TIPO", "TYPE"]

ESPECIFICACIONES = {"cedula_nueva": CEDULA_NUEVA, "cedula_antigua": CEDULA_ANTIGUA, "pasaporte": PASAPORTE}

# Etiquetas que solo trae un modelo (para distinguir la cédula nueva de la antigua)
SOLO_NUEVA = {"numero_cedula", "nombres", "apellidos", "ocupacion_u_oficio", "vigencia"}
SOLO_ANTIGUA = {"sangre", "fecha_expiracion"}

ENCABEZADOS = ["REPUBLICA DOMINICANA", "REPUBLICA", "DOMINICANA", "JUNTA CENTRAL ELECTORAL",
               "CEDULA DE IDENTIDAD Y ELECTORAL", "CEDULA DE IDENTIDAD", "Y ELECTORAL", "FIRMA",
               "PASAPORTE", "PASSPORT", "JCE"]

# Todas las etiquetas conocidas (de cualquier documento): sus palabras nunca son un valor
TODAS = sorted({v for spec in ESPECIFICACIONES.values() for c in spec for v in c.variantes} | set(OTRAS_PASAPORTE) |
               {"FECHA DE EXPIRACION", "OCUPACION", "VIGENCIA HASTA", "FIRMA", "TIPO", "TYPE",
                "CODIGO", "CODE", "NACIONALIDAD NATIONALITY", "APELLIDOS SURNAME", "NOMBRES GIVEN NAMES",
                "SEXO SEX", "SURNAME", "GIVEN NAMES", "NATIONALITY", "DATE OF BIRTH", "DATE OF EXPIRY",
                "FECHA DE VENCIMIENTO", "NO DE PASAPORTE", "PASSPORT NO"})


@dataclass
class Etiqueta:
    variante: str
    palabras: list[Palabra]
    puntuacion: float
    pegado: str = ""     # «SEXOF»: el valor viene pegado a la etiqueta

    @property
    def x(self) -> float: return min(p.x for p in self.palabras)
    @property
    def y(self) -> float: return min(p.y for p in self.palabras)
    @property
    def x1(self) -> float: return max(p.x1 for p in self.palabras)
    @property
    def y1(self) -> float: return max(p.y1 for p in self.palabras)
    @property
    def h(self) -> float: return median(p.h for p in self.palabras)
    @property
    def cy(self) -> float: return (self.y + self.y1) / 2


@dataclass
class Extraccion:
    valores: dict[str, str] = field(default_factory=dict)      # clave → valor ya validado
    crudos: dict[str, str] = field(default_factory=dict)       # clave → texto leído (aunque no valide)
    etiquetas: set[str] = field(default_factory=set)           # variantes de etiqueta encontradas
    mrz: list[str] = field(default_factory=list)
    ids_etiquetas: set[int] = field(default_factory=set)       # palabras que son etiqueta


# ------------------------------------------------------------------ etiquetas

def _umbral(variante: str) -> float:
    return 0.9 if len(variante) <= 6 else 0.82


def buscar_etiquetas(lectura: Lectura) -> tuple[dict[str, Etiqueta], set[int]]:
    """Cada variante de etiqueta → dónde está (la mejor). Y los ids de todas las palabras
    que son parte de alguna etiqueta."""
    mejores: dict[str, Etiqueta] = {}
    ids: set[int] = set()
    for linea in lectura.lineas:
        for i in range(len(linea)):
            for k in range(1, 6):
                if i + k > len(linea):
                    break
                ps = linea[i:i + k]
                texto = normalizar(" ".join(p.t for p in ps))
                if not texto:
                    continue
                junto = texto.replace(" ", "")
                # la etiqueta que mejor encaja con esta ventana
                mejor_v, mejor_r, pegado = None, 0.0, ""
                lt = len(texto)
                for v in TODAS:
                    # el parecido nunca pasa de 2·min/(suma de largos): si ni así gana, no se calcula
                    tope = 2 * min(lt, len(v)) / (lt + len(v))
                    if tope <= mejor_r and not (k == 1 and junto.startswith(v.replace(" ", ""))):
                        continue
                    r = parecido(texto, v)
                    if r < _umbral(v) and k == 1:
                        vj = v.replace(" ", "")
                        resto = junto[len(vj):]
                        if junto.startswith(vj) and 1 <= len(resto) <= 3:
                            r, pegado_v = 0.95, resto
                        else:
                            pegado_v = ""
                    else:
                        pegado_v = ""
                    if r > mejor_r:
                        mejor_v, mejor_r, pegado = v, r, pegado_v
                if mejor_v and mejor_r >= _umbral(mejor_v):
                    ids.update(p.id for p in ps)
                    e = Etiqueta(mejor_v, ps, mejor_r, pegado)
                    actual = mejores.get(mejor_v)
                    if actual is None or mejor_r > actual.puntuacion + 1e-6:
                        mejores[mejor_v] = e
    return mejores, ids


# ------------------------------------------------------------------ valores

def _misma_fila(a: Palabra, b: Palabra) -> bool:
    return abs(a.cy - b.cy) < 0.55 * max(a.h, b.h)


def _etiqueta_entre(ids_et: set[int], palabras: list[Palabra], izq: Palabra, der: Palabra) -> bool:
    return any(p.id in ids_et and _misma_fila(p, izq) and izq.x1 - 2 <= p.x <= der.x for p in palabras)


def _extender(primera: Palabra, palabras: list[Palabra], ids_et: set[int], hueco: float = 2.2) -> list[Palabra]:
    fila = [primera]
    usados = {primera.id}
    while True:
        a = fila[-1]
        sig = [p for p in palabras if p.id not in usados and p.id not in ids_et and p.x > a.x + a.w * 0.5
               and _misma_fila(p, a) and p.x - a.x1 < hueco * max(a.h, p.h)]
        if not sig:
            break
        n = min(sig, key=lambda p: p.x)
        if _etiqueta_entre(ids_et, palabras, a, n):
            break
        fila.append(n)
        usados.add(n.id)
    return fila


def _hacia_la_izquierda(fila: list[Palabra], palabras: list[Palabra], ids_et: set[int]) -> list[Palabra]:
    """Si el OCR no leyó la primera parte de una etiqueta doble («AUTORITÉ / AUTHORITY»), el dato empieza a la
    izquierda de lo que sí leyó: se añaden las palabras pegadas (a distancia de un espacio) por la izquierda."""
    fila = list(fila)
    while True:
        a = fila[0]
        prev = [p for p in palabras if p.id not in ids_et and p not in fila and _misma_fila(p, a) and not re.search(r"\d", p.t)
                and p.x1 <= a.x + 0.2 * a.h and a.x - p.x1 < 0.8 * max(a.h, p.h) and abs(p.h - a.h) < 0.35 * a.h]
        if not prev:
            return fila
        fila.insert(0, max(prev, key=lambda p: p.x1))


def valor_derecha(et: Etiqueta, palabras: list[Palabra], ids_et: set[int]) -> str:
    ultima = max(et.palabras, key=lambda p: p.x1)
    cand = [p for p in palabras if p.id not in ids_et and _misma_fila(p, ultima)
            and p.x >= et.x1 - 0.3 * et.h and p.x - et.x1 < 8 * et.h]
    cand = [p for p in cand if not _etiqueta_entre(ids_et, palabras, ultima, p) or p.x < ultima.x1]
    texto = et.pegado
    if cand:
        primera = min(cand, key=lambda p: p.x)
        if not _etiqueta_entre(ids_et, palabras, ultima, primera):
            texto = (texto + " " + " ".join(p.t for p in _extender(primera, palabras, ids_et, 3.0))).strip()
    return texto


def valor_debajo(et: Etiqueta, palabras: list[Palabra], ids_et: set[int], lineas: int, izquierda: bool = False) -> list[str]:
    filas: list[str] = []
    ref_x, ref_y1, ref_h = et.x, et.y1, et.h
    for k in range(lineas):
        alto_busqueda = (1.9 if k == 0 else 0.9) * ref_h
        cand = [p for p in palabras if p.id not in ids_et
                and ref_y1 - 0.35 * ref_h <= p.y <= ref_y1 + alto_busqueda
                and ref_x - 1.6 * ref_h <= p.x <= ref_x + (5.0 if k == 0 else 2.5) * ref_h]
        if not cand:
            break
        primera = min(cand, key=lambda p: (p.y, p.x))
        # si entre medias hay otra etiqueta, ya es otro campo
        if any(p.id in ids_et and ref_y1 - 0.2 * ref_h <= p.y < primera.y and p.x < ref_x + 6 * ref_h and p.x1 > ref_x - ref_h
                for p in palabras):
            break
        fila = _extender(primera, palabras, ids_et)
        if izquierda:
            fila = _hacia_la_izquierda(fila, palabras, ids_et)
        filas.append(" ".join(p.t for p in fila))
        ref_x = min(p.x for p in fila)
        ref_y1 = max(p.y1 for p in fila)
        ref_h = median(p.h for p in fila)
    return filas


VALIDADORES: dict[str, Callable[[str], str | None]] = {
    "nombre": nombre_de, "texto": texto_de, "fecha": fecha_de, "sexo": sexo_de,
    "estado_civil": estado_civil_de, "sangre": sangre_de,
    "cedula": lambda t: (cedulas_en(t) or [None])[0],
}


def _es_encabezado(t: str) -> bool:
    n = normalizar(t)
    return any(parecido(n, e) >= 0.8 for e in ENCABEZADOS)


# ------------------------------------------------------------------ por documento

def extraer(tipo: str, lectura: Lectura) -> Extraccion:
    ex = Extraccion()
    etiquetas, ids_et = buscar_etiquetas(lectura)
    ex.etiquetas = set(etiquetas)
    ex.ids_etiquetas = ids_et
    palabras = lectura.palabras
    lineas_txt = [" ".join(p.t for p in l) for l in lectura.lineas]
    ex.mrz = mrz.lineas_de_lectura(lineas_txt)

    for campo in ESPECIFICACIONES.get(tipo, []):
        et = next((etiquetas[v] for v in campo.variantes if v in etiquetas), None)
        if et is None:
            continue
        if campo.modo == "derecha":
            crudo = valor_derecha(et, palabras, ids_et)
            partes = [crudo] if crudo else []
        else:
            ids_valor = ids_et
            if tipo == "pasaporte":
                et = _con_traduccion(et, lectura)
                ids_valor = _solo_letra_de_etiqueta(ids_et, palabras, et)
            partes = valor_debajo(et, palabras, ids_valor, campo.lineas, izquierda=tipo == "pasaporte")
            if campo.tipo == "nombre":
                partes = [p for p in partes if not _es_encabezado(p)]
        if not partes:
            continue
        crudo = " ".join(partes)
        ex.crudos[campo.clave] = crudo
        valor = VALIDADORES[campo.tipo](crudo)
        if valor is None and campo.tipo in ("sexo", "estado_civil", "sangre", "fecha"):
            # a veces el valor de al lado se cuela («SOLTERA B-»): se prueba palabra a palabra
            for trozo in crudo.split():
                valor = VALIDADORES[campo.tipo](trozo)
                if valor:
                    break
        if valor:
            ex.valores[campo.clave] = valor

    if tipo == "cedula_nueva":
        tipos = {c.clave: c.tipo for c in CEDULA_NUEVA}
        for clave, crudo in columna_nueva(lectura, ids_et).items():
            if clave in ex.valores:
                continue
            valor = VALIDADORES[tipos[clave]](crudo)
            if valor:
                ex.valores[clave] = valor
                ex.crudos.setdefault(clave, crudo)
        _columna_derecha(ex, lectura, ids_et)
    if tipo in ("cedula_nueva", "cedula_antigua"):
        _complementar_cedula(tipo, ex, lectura, etiquetas, ids_et, lineas_txt)
    if tipo == "pasaporte" and "autoridad" not in ex.valores:
        autoridad = _autoridad_junto_a_fecha(etiquetas, lectura, ids_et)
        if autoridad:
            ex.valores["autoridad"] = autoridad
            ex.crudos.setdefault("autoridad", autoridad)
    return ex


def _solo_letra_de_etiqueta(ids_et: set[int], palabras: list[Palabra], et: Etiqueta) -> set[int]:
    """En el pasaporte las etiquetas van en letra pequeña y los datos en grande. Una palabra grande que se
    parece a una etiqueta («DE PASAPORTES» en «DIRECCION GENERAL DE PASAPORTES») es parte del dato."""
    return {p.id for p in palabras if p.id in ids_et and p.h < 1.25 * et.h}


def _con_traduccion(et: Etiqueta, lectura: Lectura) -> Etiqueta:
    """Etiqueta doble («NATURALIDADE / PLACE OF BIRTH»): si se reconoció la parte de después de la barra, la
    etiqueta entera empieza en la de antes. El valor va debajo de toda ella; si se buscara debajo de la
    segunda parte, se cortaría por la izquierda («CE, BRASIL» en vez de «CANINDÉ, CE, BRASIL»)."""
    primera = min(et.palabras, key=lambda p: p.x)
    for linea in lectura.lineas:
        ids = [p.id for p in linea]
        if primera.id not in ids:
            continue
        i, izq, anterior = ids.index(primera.id), [], primera
        k = i - 1
        if not primera.t.startswith("/"):
            # justo antes tiene que estar la barra («/» suelta o pegada: «NATURALIDADE/»)
            if k < 0 or not linea[k].t.endswith("/") or primera.x - linea[k].x1 > 1.5 * primera.h:
                return et
            if linea[k].t.strip("/"):
                izq.append(linea[k])
            anterior, k = linea[k], k - 1
        while k >= 0:
            p = linea[k]
            if anterior.x - p.x1 > 1.2 * max(p.h, anterior.h) or "/" in p.t:
                break
            # «SEXO / SEX NATURALIDADE»: «SEX» es la segunda parte de otra etiqueta doble
            if k >= 1 and linea[k - 1].t.endswith("/"):
                break
            izq.append(p)
            anterior, k = p, k - 1
        if not izq:
            return et
        return Etiqueta(et.variante, izq[::-1] + et.palabras, et.puntuacion, et.pegado)
    return et


def _autoridad_junto_a_fecha(etiquetas: dict[str, Etiqueta], lectura: Lectura, ids_et: set[int]) -> str | None:
    """Si la etiqueta de la autoridad no se lee (sale «AUTHGUTY»), en muchos pasaportes la autoridad va a la
    derecha de la fecha de expedición, en el mismo renglón: se toma lo que hay allí, si no es otra fecha."""
    variantes = next(c.variantes for c in PASAPORTE if c.clave == "fecha_expedicion")
    et = next((etiquetas[v] for v in variantes if v in etiquetas), None)
    if et is None:
        return None
    et = _con_traduccion(et, lectura)
    palabras, h = lectura.palabras, et.h
    ids_et = _solo_letra_de_etiqueta(ids_et, palabras, et)
    cand = [p for p in palabras if p.id not in ids_et and et.y1 - 0.35 * h <= p.y <= et.y1 + 1.9 * h
            and et.x - 1.6 * h <= p.x <= et.x + 5 * h]
    if not cand:
        return None
    fila = _extender(min(cand, key=lambda p: (p.y, p.x)), palabras, ids_et)
    # la fecha acaba donde ya se entiende entera («16 GIU/JUN 2025»); si la autoridad va muy pegada, el
    # renglón la trae detrás («… 2025 MINISTRO AFFARI ESTERI»)
    corte = next((k for k in range(1, len(fila) + 1) if fecha_de(" ".join(p.t for p in fila[:k]))), None)
    if corte is None:
        return None
    if corte < len(fila):
        texto = " ".join(p.t for p in fila[corte:])
        if not fecha_de(texto) and re.search(r"[A-Za-zÀ-ÿ]{3}", texto):
            return texto_de(texto)
    fecha = fila[:corte]
    ultima = max(fecha, key=lambda p: p.x1)
    derecha = [p for p in palabras if p.id not in ids_et and _misma_fila(p, ultima)
               and ultima.x1 + 1.5 * ultima.h < p.x < ultima.x1 + 25 * ultima.h]
    if not derecha:
        return None
    texto = " ".join(p.t for p in _extender(min(derecha, key=lambda p: p.x), palabras, ids_et))
    if fecha_de(texto) or not re.search(r"[A-Za-zÀ-ÿ]{3}", texto):
        return None
    return texto_de(texto)


def _columna_derecha(ex: Extraccion, lectura: Lectura, ids_et: set[int]) -> None:
    """Estado civil y sexo de la cédula nueva aunque no se lean sus etiquetas:
    el estado civil es una palabra conocida y el sexo, una M o F sola justo debajo."""
    estado = None
    for linea in lectura.lineas:
        for i, p in enumerate(linea):
            if p.id in ids_et or len(p.t) < 4:
                continue
            # «UNIÓN LIBRE» son dos palabras
            textos = [p.t] + ([f"{p.t} {linea[i + 1].t}"] if i + 1 < len(linea) else [])
            for t in reversed(textos):
                e = estado_civil_de(t)
                if e and parecido(normalizar(t), e) >= 0.8:
                    estado = p
                    ex.valores.setdefault("estado_civil", e)
                    break
            if estado:
                break
        if estado:
            break
    if estado is None or "sexo" in ex.valores:
        return
    for p in sorted(lectura.palabras, key=lambda p: p.y):
        if p.y > estado.y1 and p.y < estado.y1 + 4 * estado.h and abs(p.x - estado.x) < 3 * estado.h:
            s = sexo_de(p.t) if len(p.t) == 1 else None
            if s:
                ex.valores["sexo"] = s
                break


def _complementar_cedula(tipo: str, ex: Extraccion, lectura: Lectura, etiquetas: dict[str, Etiqueta],
                         ids_et: set[int], lineas_txt: list[str]) -> None:
    texto = "\n".join(lineas_txt)
    # número de cédula: donde esté (es lo más grande de la tarjeta)
    numeros = cedulas_en(texto) or cedulas_en(texto.replace(" ", ""))
    if numeros:
        ex.valores["numero_cedula"] = numeros[0]
        ex.crudos.setdefault("numero_cedula", numeros[0])

    # sexo pegado o en la misma línea («SEXOF SANGRE.», «Sexo F»)
    if "sexo" not in ex.valores:
        m = re.search(r"SEXO\W{0,3}([MF])\b", normalizar(texto.replace("\n", " ")))
        if m:
            ex.valores["sexo"] = m.group(1)

    # tipo de sangre: un «B-», «O+»… suelto en cualquier parte
    if "sangre" not in ex.valores:
        for l in lectura.lineas:
            for i, p in enumerate(l):
                cand = p.t + (l[i + 1].t if i + 1 < len(l) and len(p.t) <= 2 else "")
                s = sangre_de(p.t) or (sangre_de(cand) if len(p.t) <= 2 else None)
                if s:
                    ex.valores["sangre"] = s
                    break
            if "sangre" in ex.valores:
                break

    # fechas sin etiqueta: la más antigua es el nacimiento; la cédula antigua trae la de expiración
    fechas = []
    for l in lineas_txt:
        f = fecha_de(l)
        if f and not re.search(r"VIGENCIA", normalizar(l)):
            fechas.append(f)
    if fechas:
        if "fecha_nacimiento" not in ex.valores:
            ex.valores["fecha_nacimiento"] = min(fechas)
        if tipo == "cedula_antigua" and "fecha_vencimiento" not in ex.valores and len(set(fechas)) >= 2:
            ex.valores["fecha_vencimiento"] = max(fechas)
    if tipo == "cedula_nueva" and "fecha_vencimiento" not in ex.valores:
        m = re.search(r"VIGENCIA\s*HASTA\W*([0-9OIl]{1,2}\s?[-/.]\s?[0-9OIl]{1,2}\s?[-/.]\s?[0-9OIl]{4})", texto, re.I)
        if m:
            f = fecha_de(m.group(1))
            if f:
                ex.valores["fecha_vencimiento"] = f

    if tipo == "cedula_antigua":
        filas = _nombre_antigua(lectura, etiquetas, ids_et)
        if filas:
            ex.valores["nombre_completo"] = " ".join(filas)
            ex.crudos["nombre_completo"] = " / ".join(filas)
            ex.valores["_filas_nombre"] = "|".join(filas)
            if "FECHA DE EXPIRACION" not in etiquetas:
                ex.valores["_nombre_sin_ancla"] = "1"


def agrupar_filas(palabras: list[Palabra]) -> list[list[Palabra]]:
    """Las palabras en renglones (de arriba abajo), cada renglón de izquierda a derecha."""
    filas: list[list[Palabra]] = []
    for p in sorted(palabras, key=lambda p: p.cy):
        for f in filas:
            cy = sum(q.cy for q in f) / len(f)
            h = median(q.h for q in f)
            if abs(p.cy - cy) < 0.5 * max(h, p.h):
                f.append(p)
                break
        else:
            filas.append([p])
    return [sorted(f, key=lambda p: p.x) for f in sorted(filas, key=lambda f: min(q.y for q in f))]


def _tramos(fila: list[Palabra], hueco: float = 2.2) -> list[list[Palabra]]:
    """Un renglón partido donde hay mucho espacio (dos columnas)."""
    tramos: list[list[Palabra]] = []
    for p in fila:
        if tramos and p.x - tramos[-1][-1].x1 < hueco * max(p.h, tramos[-1][-1].h):
            tramos[-1].append(p)
        else:
            tramos.append([p])
    return tramos


def _es_etiqueta_texto(t: str) -> bool:
    """Las etiquetas de la cédula nueva van en minúsculas («Fecha de nacimiento»)."""
    letras = [c for c in t if c.isalpha()]
    return bool(letras) and sum(c.islower() for c in letras) >= 0.4 * len(letras)


ORDEN_NUEVA = [("nombres", ["NOMBRE"]), ("apellidos", ["APELLIDO"]), ("nacionalidad", ["NACIONALIDAD"]),
               ("fecha_nacimiento", ["FECHA DE NACIMIENTO"]), ("lugar_nacimiento", ["LUGAR DE NACIMIENTO"]),
               ("ocupacion", ["OCUPACION U OFICIO"])]


def columna_nueva(lectura: Lectura, ids_et: set[int]) -> dict[str, str]:
    """Cédula nueva: la columna de datos va siempre en el mismo orden (nombre, apellido,
    nacionalidad, fecha y lugar de nacimiento, ocupación), alternando etiqueta pequeña
    en minúsculas y valor grande en MAYÚSCULAS. Sirve aunque el OCR destroce las etiquetas."""
    filas = agrupar_filas(lectura.palabras)
    # el ancla: el número de cédula
    ancla = None
    for f in filas:
        for t in _tramos(f):
            if cedulas_en(" ".join(p.t for p in t)):
                ancla = t
                break
        if ancla:
            break
    if not ancla:
        return {}
    x_col = ancla[0].x
    h_num = median(p.h for p in ancla)
    y_desde = max(p.y1 for p in ancla)
    columna: list[tuple[str, list[Palabra]]] = []   # (etiqueta|valor, palabras)
    for f in filas:
        if min(p.y for p in f) <= y_desde:
            continue
        cerca = [t for t in _tramos(f) if abs(t[0].x - x_col) < 2.2 * h_num]
        if not cerca:
            continue
        t = min(cerca, key=lambda t: abs(t[0].x - x_col))
        x_col = t[0].x   # la columna puede venir algo inclinada (perspectiva)
        texto = " ".join(p.t for p in t)
        es_et = any(p.id in ids_et for p in t) or _es_etiqueta_texto(texto)
        columna.append(("e" if es_et else "v", t))
    # grupos de valores entre etiquetas
    valores: dict[str, str] = {}
    paso = -1
    actual: list[str] = []
    def cerrar() -> None:
        if 0 <= paso < len(ORDEN_NUEVA) and actual:
            valores.setdefault(ORDEN_NUEVA[paso][0], " ".join(actual))
    previo: list[Palabra] | None = None
    for tipo, t in columna:
        texto = " ".join(p.t for p in t)
        # un hueco grande entre dos valores es una etiqueta que el OCR no leyó: es otro campo
        if tipo == "v" and previo is not None and actual:
            alto = median(p.h for p in previo)
            if min(p.y for p in t) - max(p.y1 for p in previo) > 1.3 * alto:
                cerrar()
                actual = []
                paso += 1
        previo = t if tipo == "v" else None
        if tipo == "e":
            cerrar()
            actual = []
            n = normalizar(texto)
            # si la etiqueta se entiende, se salta a su campo; si no, al siguiente
            mejor = max(range(len(ORDEN_NUEVA)), key=lambda i: max(parecido(n, v) for v in ORDEN_NUEVA[i][1]))
            if max(parecido(n, v) for v in ORDEN_NUEVA[mejor][1]) >= 0.6 and mejor > paso:
                paso = mejor
            else:
                paso += 1
        else:
            if paso < 0:
                paso = 0
            actual.append(texto)
    cerrar()
    return valores


def _nombre_antigua(lectura: Lectura, etiquetas: dict[str, Etiqueta], ids_et: set[int]) -> list[str]:
    """En la cédula antigua el nombre va abajo del todo, sin etiqueta, en letra grande:
    1ª línea los nombres, 2ª los apellidos (si caben)."""
    palabras = lectura.palabras
    et = etiquetas.get("FECHA DE EXPIRACION")
    if et:
        # debajo de la etiqueta está la fecha; el nombre debajo de la fecha
        debajo = valor_debajo(et, palabras, ids_et, 1)
        fecha_y1 = et.y1 + 1.9 * et.h
        if debajo:
            cerca = [p for p in palabras if et.y1 - 0.3 * et.h <= p.y <= et.y1 + 1.9 * et.h and p.x >= et.x - 2 * et.h]
            if cerca:
                fecha_y1 = max(p.y1 for p in cerca)
        desde, h_ref = fecha_y1, et.h
    else:
        alturas = [p.h for p in palabras] or [10]
        h_ref = median(alturas)
        alto_total = max((p.y1 for p in palabras), default=0)
        desde = alto_total * 0.6
    candidatas = [p for p in palabras if p.id not in ids_et and p.y >= desde - 0.2 * h_ref
                  and p.y <= desde + 10 * h_ref and re.fullmatch(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ'\-]+", p.t)]
    filas: list[str] = []
    ultima_y1 = None
    for renglon in agrupar_filas(candidatas):
        fila = _tramos(renglon, 2.0)[0]
        texto = " ".join(q.t for q in fila)
        alto = median(q.h for q in fila)
        if ultima_y1 is not None and min(q.y for q in fila) - ultima_y1 > 1.2 * alto:
            break
        valor = nombre_de(texto)
        if not valor or _es_encabezado(texto) or len(valor.replace(" ", "")) < 3:
            if filas:
                break
            continue
        filas.append(valor)
        ultima_y1 = max(q.y1 for q in fila)
        if len(filas) == 3:
            break
    return filas


# ------------------------------------------------------------------ qué documento es

def clasificar(lectura: Lectura) -> tuple[str, float]:
    """(tipo, puntuación) de una lectura: cedula_nueva, cedula_antigua, cedula_reverso, pasaporte, sim o desconocido."""
    lineas_txt = [" ".join(p.t for p in l) for l in lectura.lineas]
    texto = normalizar(" ".join(lineas_txt))
    mrzs = mrz.lineas_de_lectura(lineas_txt)
    if len(mrzs) >= 2:
        primera = mrzs[-3] if len(mrzs) >= 3 and len(mrzs[-1]) <= 34 else mrzs[-2]
        if primera.startswith("P"):
            return "pasaporte", 10
        return "cedula_reverso", 8
    if re.search(r"PASAPORTE|PASSPORT", texto):
        return "pasaporte", 6
    if re.search(r"\b89\d{16,18}\b", texto.replace(" ", "")) or re.search(r"\bICCID\b|\bSIM\b", texto):
        return "sim", 4
    etiquetas, _ = buscar_etiquetas(lectura)
    nueva = sum(1 for v in ("NUMERO DE CEDULA", "NOMBRE", "APELLIDO", "OCUPACION U OFICIO", "VIGENCIA HASTA") if v in etiquetas)
    antigua = sum(1 for v in ("FECHA DE EXPIRACION", "SANGRE") if v in etiquetas)
    # la nueva escribe las etiquetas en minúsculas («Fecha de nacimiento»); la antigua en MAYÚSCULAS
    minus = sum(1 for e in etiquetas.values() for p in e.palabras if re.search(r"[a-zá-ú]{3}", p.t))
    mayus = sum(1 for e in etiquetas.values() for p in e.palabras if re.fullmatch(r"[A-ZÁÉÍÓÚÑ.:]{4,}", p.t))
    nueva += 0.5 if minus > mayus else 0
    antigua += 0.5 if mayus > minus else 0
    es_cedula = bool(re.search(r"JUNTA|CENTRAL ELECTORAL|CEDULA|IDENTIDAD", texto)) or cedulas_en(" ".join(lineas_txt))
    if nueva or antigua or es_cedula:
        if nueva > antigua:
            return "cedula_nueva", 2 + nueva
        if antigua > nueva:
            return "cedula_antigua", 2 + antigua
        return "cedula_nueva" if minus >= mayus else "cedula_antigua", 1
    return "desconocido", 0


def puntuacion_orientacion(lectura: Lectura) -> float:
    """Cuánto «se entiende» una lectura: para elegir hacia dónde girar la foto."""
    texto = normalizar(lectura.texto)
    claves = ["REPUBLICA", "DOMINICANA", "JUNTA", "CENTRAL", "ELECTORAL", "CEDULA", "IDENTIDAD", "NACIMIENTO",
              "NACIONALIDAD", "SEXO", "FECHA", "NOMBRE", "APELLIDO", "PASAPORTE", "PASSPORT", "OCUPACION",
              "ESTADO", "CIVIL", "LUGAR", "VIGENCIA", "SIM", "ICCID",
              # todos los pasaportes traen las etiquetas también en inglés (y muchos en francés)
              "SURNAME", "GIVEN", "NATIONALITY", "BIRTH", "EXPIRY", "ISSUE", "AUTHORITY", "PASSEPORT", "NAISSANCE"]
    p = sum(2 for c in claves if c in texto)
    # fechas que se entienden («16 GIU/JUN 2025»): con la foto al revés no sale ninguna
    p += min(6, 2 * sum(1 for l in lectura.texto.split("\n") if fecha_de(l)))
    if cedulas_en(lectura.texto):
        p += 4
    if len(mrz.lineas_de_lectura(lectura.texto.split("\n"))) >= 2:
        p += 6
    else:
        # el OCR de Windows se come los «<<» y la MRZ no sale entera, pero su comienzo y sus tiras
        # de letras y números sí: bastan para saber que la foto está derecha
        junto = re.sub(r"\s", "", lectura.texto.upper())
        if re.search(r"I[DO0]D[O0]M|P<?D[O0]M", junto):
            p += 6
        # la 2ª línea de la MRZ de cualquier país: … nacionalidad (3 letras), nacimiento + control, sexo,
        # vencimiento + control (pasaporte) o nacimiento, sexo, vencimiento, nacionalidad (reverso de la cédula).
        # Es igual en todos los idiomas: al revés no sale nunca
        elif re.search(r"\d[A-Z<]{3}\d{7}[MF<]\d{7}|\d{7}[MF<]\d{7}[A-Z<]{3}", junto):
            p += 6
        tiras = [t for l in lectura.texto.upper().split("\n") for t in re.findall(r"[A-Z0-9<]{14,}", l.replace(" ", ""))
                 if sum(c.isdigit() for c in t) >= 5]
        p += min(4, 2 * len(tiras))
    p += sum(1 for w in lectura.palabras if re.fullmatch(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{4,}", w.t)) / 10
    return p
