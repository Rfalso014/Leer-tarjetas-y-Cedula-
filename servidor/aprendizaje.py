"""Lo que el programa aprende de cada documento enviado (registro/aprendizaje, solo en este PC).

Al pulsar «Enviar», los datos ya los ha revisado una persona. Con ellos se aprende:
  · dónde está cada dato en los documentos de cada país (posiciones.json): la próxima vez, si un dato
    no se lee por las vías normales, se busca en ese sitio y se comprueba que tenga la forma correcta
    (una fecha, un nombre…);
  · qué palabras lee mal el OCR y cómo se corrigieron (palabras.json): «JALLISCO» → «JALISCO»;
  · cuántas veces se leyó bien, se corrigió o faltó cada dato (estadisticas.json), para saber qué mejorar.

Nunca se inventa un dato: lo aprendido solo se usa sobre lo que el OCR leyó en ESTA foto, y siempre se
marca en amarillo para que la persona lo compruebe. Para olvidarlo todo basta con borrar la carpeta."""

from __future__ import annotations

import json
import re
import statistics
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import paises
from textos import estado_civil_de, fecha_de, nombre_de, normalizar, parecido, texto_de

CARPETA = Path(__file__).resolve().parent.parent / "registro" / "aprendizaje"
_cerrojo = threading.Lock()
_cache: dict[str, tuple[float, Any]] = {}

MUESTRAS = 25            # posiciones que se recuerdan por dato y documento (las más recientes)
MINIMO = 2               # envíos que hacen falta para usar una posición o una corrección

def _numero(t: str) -> str | None:
    t = re.sub(r"[^A-Z0-9]", "", normalizar(t))
    return t if 6 <= len(t) <= 12 and re.search(r"\d", t) else None


VALIDAR: dict[str, Callable[[str], str | None]] = {
    "fecha_nacimiento": fecha_de, "fecha_vencimiento": fecha_de, "fecha_expedicion": fecha_de,
    "nombres": nombre_de, "apellidos": nombre_de, "nombre_completo": nombre_de,
    "lugar_nacimiento": texto_de, "autoridad": texto_de, "ocupacion": texto_de, "nacionalidad": texto_de,
    "estado_civil": estado_civil_de, "numero_documento": _numero,
}
PALABRAS_DE = ("nombres", "apellidos", "nombre_completo", "lugar_nacimiento", "autoridad", "ocupacion")
NOMBRE_TIPO = {"pasaporte": "pasaportes", "cedula_nueva": "cédulas nuevas", "cedula_antigua": "cédulas antiguas"}


# ------------------------------------------------------------------ archivos

def _leer(nombre: str) -> dict[str, Any]:
    ruta = CARPETA / nombre
    try:
        marca = ruta.stat().st_mtime
    except OSError:
        return {}
    if nombre in _cache and _cache[nombre][0] == marca:
        return _cache[nombre][1]
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        datos = {}
    _cache[nombre] = (marca, datos)
    return datos


def _escribir(nombre: str, datos: dict[str, Any]) -> None:
    CARPETA.mkdir(parents=True, exist_ok=True)
    ruta = CARPETA / nombre
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(ruta)


# ------------------------------------------------------------------ qué documento es

def clave(tipo: str, campos: dict[str, Any], emisor_mrz: str | None = None) -> str | None:
    """«pasaporte|MEX», «cedula_nueva|DOM»… (None si no se sabe de qué país es)."""
    if tipo in ("cedula_nueva", "cedula_antigua"):
        return f"{tipo}|DOM"
    if tipo != "pasaporte":
        return None
    def valor(k: str) -> str:
        v = campos.get(k)
        return str(v.get("valor", "") if isinstance(v, dict) else v or "")
    cod = emisor_mrz or paises.codigo_de_texto(valor("pais_emisor")) or paises.codigo_de_texto(valor("nacionalidad"))
    return f"pasaporte|{cod}" if cod else None


def cajas(lectura: Any, ancho: int, alto: int) -> dict[str, Any] | None:
    """Las palabras de la lectura con su caja relativa a la zona del texto (sin las líneas «<<<»):
    así sirve igual una foto más cerca o más lejos. Se guarda con el escaneo (temporal) para aprender al enviar."""
    lineas = [l for l in lectura.lineas if l and not _es_mrz(" ".join(p.t for p in l))]
    ps = [p for l in lineas for p in l]
    if len(ps) < 5:
        return None
    x0, y0 = min(p.x for p in ps), min(p.y for p in ps)
    w, h = max(p.x1 for p in ps) - x0, max(p.y1 for p in ps) - y0
    if w < ancho * 0.2 or h < alto * 0.1:
        return None
    return {"zona": [round(x0), round(y0), round(w), round(h)],
            "lineas": [[[p.t, round((p.x - x0) / w, 4), round((p.y - y0) / h, 4), round(p.w / w, 4), round(p.h / h, 4)]
                        for p in l] for l in lineas]}


def _es_mrz(t: str) -> bool:
    return "<<" in t or bool(re.fullmatch(r"[A-Z0-9<]{30,}", t.replace(" ", "")))


# ------------------------------------------------------------------ aprender (al enviar)

def _igual(a: str, b: str) -> bool:
    """Igual salvo mayúsculas, espacios y puntuación (una tilde corregida SÍ cuenta como corrección)."""
    limpia = lambda t: re.sub(r"[\s.,;:]+", " ", t.upper()).strip()  # noqa: E731
    return limpia(a) == limpia(b)


def _donde(lineas: list[list[list[Any]]], campo: str, valor: str) -> list[float] | None:
    """La caja (izquierda, centro vertical, derecha, alto) del trozo de línea que dice «valor»."""
    if campo.startswith("fecha_"):
        def puntua(t: str) -> float:
            return 1.0 if fecha_de(t) == valor else 0.0
    elif campo in ("numero_documento", "numero_cedula"):
        objetivo = re.sub(r"[^A-Z0-9]", "", normalizar(valor))
        def puntua(t: str) -> float:
            return parecido(re.sub(r"[^A-Z0-9]", "", normalizar(t)), objetivo)
    else:
        objetivo = normalizar(valor)
        def puntua(t: str) -> float:
            n = normalizar(t)
            return parecido(n, objetivo) if abs(len(n) - len(objetivo)) <= max(3, len(objetivo) * 0.4) else 0.0
    mejores: list[tuple[float, int, list[float]]] = []
    for l in lineas:
        for i in range(len(l)):
            for j in range(i + 1, min(len(l), i + 8) + 1):
                trozo = l[i:j]
                p = puntua(" ".join(w[0] for w in trozo))
                if p >= 0.8:
                    caja = [min(w[1] for w in trozo), statistics.mean(w[2] + w[4] / 2 for w in trozo),
                            max(w[1] + w[3] for w in trozo), max(w[4] for w in trozo)]
                    mejores.append((p, j - i, caja))
    if not mejores:
        return None
    mejores.sort(key=lambda m: (-m[0], m[1]))
    p, _, caja = mejores[0]
    # si el mismo texto aparece igual de bien en otro sitio (p. ej. «DOMINICANA» en el título), no se aprende
    otros = [c for q, _, c in mejores[1:] if q >= p - 0.02 and abs(c[1] - caja[1]) > 0.05]
    return None if otros else [round(v, 4) for v in caja]


def aprender(lados: dict[str, dict[str, Any]], finales: dict[str, str], tipo: str,
             leidos: dict[str, dict[str, Any]]) -> None:
    """Se llama al enviar, con los datos ya revisados por la persona."""
    principal = lados.get("pagina") or lados.get("frente") or {}
    k = clave(tipo, finales) or tipo
    with _cerrojo:
        # 1) estadísticas: qué se leyó bien, qué hubo que corregir y qué faltaba
        est = _leer("estadisticas.json")
        e = est.setdefault(k, {"envios": 0, "campos": {}})
        e["envios"] += 1
        for campo, final in finales.items():
            if not final or campo.startswith("_"):
                continue
            leido = str((leidos.get(campo) or {}).get("valor", "") or "")
            mostrado = str((leidos.get(campo) or {}).get("mostrar", "") or "")
            c = e["campos"].setdefault(campo, {"bien": 0, "corregido": 0, "faltaba": 0})
            if not leido:
                c["faltaba"] += 1
            elif _igual(leido, final) or _igual(mostrado, final):
                c["bien"] += 1
            else:
                c["corregido"] += 1
        _escribir("estadisticas.json", est)

        # 2) dónde está cada dato en este documento
        cj = principal.get("_cajas")
        if cj and "|" in k:
            pos = _leer("posiciones.json")
            p = pos.setdefault(k, {})
            for campo, final in finales.items():
                if campo in VALIDAR and final:
                    caja = _donde(cj["lineas"], campo, final)
                    if caja:
                        p[campo] = (p.get(campo, []) + [caja])[-MUESTRAS:]
            _escribir("posiciones.json", pos)

        # 3) palabras mal leídas y su corrección
        pal = _leer("palabras.json")
        cambio = False
        for campo in PALABRAS_DE:
            leido, final = str((leidos.get(campo) or {}).get("valor", "") or ""), finales.get(campo, "")
            if not leido or not final:
                continue
            lw, fw = re.findall(r"[^\s,]+", leido.upper()), re.findall(r"[^\s,]+", final.upper())
            if len(lw) != len(fw):
                continue
            for a, b in zip(lw, fw):
                solo_letras = lambda w: re.sub(r"[^\wÁÉÍÓÚÜÑ]", "", w)  # noqa: E731 (un punto o una coma no es corrección)
                if solo_letras(a) != solo_letras(b) and len(a) >= 3 and len(b) >= 3 and parecido(a, b) >= 0.6:
                    pal.setdefault(a, {})
                    pal[a][b] = pal[a].get(b, 0) + 1
                    cambio = True
        if cambio:
            _escribir("palabras.json", pal)


# ------------------------------------------------------------------ usar lo aprendido (al leer)

def completar(tipo: str, k: str | None, campos: dict[str, dict[str, Any]], lecturas: list[Any],
              ancho: int, alto: int, total: int, requeridos: list[str]) -> list[str]:
    """Los datos que faltan, buscados donde suelen estar en este documento. Devuelve los que se rellenaron."""
    if not k:
        return []
    aprendido = _leer("posiciones.json").get(k) or {}
    hechos = []
    for campo in list(dict.fromkeys(requeridos + list(aprendido))):
        if campo not in VALIDAR or (campos.get(campo) or {}).get("valor"):
            continue
        muestras = aprendido.get(campo) or []
        if len(muestras) < MINIMO:
            continue
        cy = statistics.median(m[1] for m in muestras)
        if statistics.median(abs(m[1] - cy) for m in muestras) > 0.04:
            continue                                   # no está siempre en el mismo sitio: no fiable
        izq = statistics.median(m[0] for m in muestras)
        der = statistics.median(m[2] for m in muestras)
        h = statistics.median(m[3] for m in muestras)
        zona = (izq - 0.04, cy - max(h * 0.7, 0.012), min(1.0, der + 0.25), cy + max(h * 0.7, 0.012))
        votos: Counter[str] = Counter()
        for l in lecturas:
            cj = cajas(l, ancho, alto)
            if not cj:
                continue
            filas = []
            for linea in cj["lineas"]:
                dentro = [w for w in linea if zona[0] <= w[1] + w[3] / 2 <= zona[2] and zona[1] <= w[2] + w[4] / 2 <= zona[3]]
                if dentro:
                    filas.append((abs(statistics.mean(w[2] + w[4] / 2 for w in dentro) - cy), dentro))
            if not filas:
                continue
            texto = " ".join(w[0] for w in min(filas, key=lambda f: f[0])[1])
            v = VALIDAR[campo](texto)
            if v:
                votos[v] += 1
        if not votos:
            continue
        valor, n = votos.most_common(1)[0]
        if n < max(2, len(lecturas) // 4):
            continue
        # una fecha que ya es otro dato (p. ej. la de nacimiento) no se repite en otro campo
        if campo.startswith("fecha_") and any((c or {}).get("valor") == valor for kk, c in campos.items() if kk.startswith("fecha_")):
            continue
        doc = NOMBRE_TIPO.get(tipo, "documentos")
        pais = paises.pais(k.split("|")[1]) if tipo == "pasaporte" else ""
        donde = f"los {doc} de {pais.title()}" if pais else f"las {doc}" if doc.startswith("cédulas") else f"los {doc}"
        campos[campo] = {"valor": valor, "votos": n, "lecturas": total, "dudoso": True,
                         "motivo": f"leído donde suele estar en {donde} (aprendido de envíos anteriores): compruébalo"}
        hechos.append(campo)
    return hechos


def corregir_palabras(campos: dict[str, dict[str, Any]]) -> None:
    """Palabras que el OCR suele leer mal, corregidas como las corrigió la persona otras veces."""
    pal = _leer("palabras.json")
    if not pal:
        return
    for campo in PALABRAS_DE:
        c = campos.get(campo)
        if not c or not c.get("valor"):
            continue
        cambios = []
        def cambiar(m: re.Match[str]) -> str:
            w = m.group(0)
            opciones = pal.get(w.upper())
            if not opciones:
                return w
            mejor, n = max(opciones.items(), key=lambda o: o[1])
            if n >= MINIMO and n >= sum(opciones.values()) * 2 / 3:
                cambios.append(w)
                return mejor
            return w
        nuevo = re.sub(r"[^\s,]+", cambiar, str(c["valor"]))
        if cambios:
            c["valor"] = nuevo
            c["dudoso"] = True
            c["motivo"] = (f"corregido como en envíos anteriores (se leyó «{' '.join(cambios)}»): compruébalo")
