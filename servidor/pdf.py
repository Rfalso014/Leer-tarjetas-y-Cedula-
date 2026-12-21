"""El PDF de cada registro, en 3 hojas A4 con las fotos lo más grandes posible:
  1. el documento (cédula o pasaporte): sus fotos y debajo sus datos;
  2. la foto de la tarjeta SIM, ocupando la hoja;
  3. los datos de la SIM (ICCID, PIN, PUK) y las notas."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pymupdf

from textos import fecha_legible

ANCHO, ALTO = pymupdf.paper_size("a4")
MARGEN = 40
AZUL = (0.12, 0.23, 0.37)
GRIS = (0.36, 0.39, 0.45)
LINEA = (0.84, 0.86, 0.89)
AMARILLO = (1, 0.95, 0.77)
FUENTES = {"normal": Path(r"C:\Windows\Fonts\arial.ttf"), "negrita": Path(r"C:\Windows\Fonts\arialbd.ttf")}

ETIQUETAS = [
    ("numero_cedula", "Número de cédula"), ("numero_documento", "Número de documento"),
    ("nombres", "Nombres"), ("apellidos", "Apellidos"), ("nombre_completo", "Nombre completo"),
    ("nacionalidad", "Nacionalidad"), ("fecha_nacimiento", "Fecha de nacimiento"),
    ("lugar_nacimiento", "Lugar de nacimiento"), ("sexo", "Sexo"), ("estado_civil", "Estado civil"),
    ("ocupacion", "Ocupación"), ("sangre", "Tipo de sangre"), ("fecha_expedicion", "Fecha de expedición"),
    ("fecha_vencimiento", "Fecha de vencimiento"), ("pais_emisor", "País emisor"), ("autoridad", "Autoridad"),
]
ETIQUETAS_SIM = [("iccid", "ICCID (número de la SIM)"), ("pin", "PIN"), ("puk", "PUK")]
NOMBRE_LADO = {"frente": "Frente", "reverso": "Reverso", "pagina": "Página de datos"}


class Hoja:
    def __init__(self) -> None:
        self.doc = pymupdf.open()
        self.fuentes = {}
        for nombre, ruta in FUENTES.items():
            if ruta.exists():
                self.fuentes[nombre] = pymupdf.Font(fontfile=str(ruta))
        if len(self.fuentes) < 2:   # sin Arial: las fuentes que trae el PDF
            self.fuentes = {"normal": pymupdf.Font("helv"), "negrita": pymupdf.Font("hebo")}
            self.nombres = {"normal": "helv", "negrita": "hebo"}
        else:
            self.nombres = {"normal": "normal", "negrita": "negrita"}
        self.nueva()

    def nueva(self) -> None:
        """Empieza una hoja nueva (lo que se dibuja después va en ella)."""
        self.pagina = self.doc.new_page(width=ANCHO, height=ALTO)
        if self.nombres["normal"] == "normal":
            for nombre, ruta in FUENTES.items():
                self.pagina.insert_font(fontname=nombre, fontfile=str(ruta))

    def texto(self, x: float, y: float, t: str, tam: float = 10, negrita: bool = False, color=(0, 0, 0),
              ancho_max: float | None = None) -> None:
        estilo = "negrita" if negrita else "normal"
        if ancho_max:
            # si no cabe, se reduce la letra (hasta 7 pt) y, si aun así no cabe, se corta
            while tam > 7 and self.fuentes[estilo].text_length(t, tam) > ancho_max:
                tam -= 0.5
            while t and self.fuentes[estilo].text_length(t, tam) > ancho_max:
                t = t[:-2] + "…"
        self.pagina.insert_text((x, y), t, fontsize=tam, fontname=self.nombres[estilo], color=color)

    def largo(self, t: str, tam: float, negrita: bool = False) -> float:
        return self.fuentes["negrita" if negrita else "normal"].text_length(t, tam)

    def titulo(self, y: float, t: str) -> float:
        self.texto(MARGEN, y + 13, t, 12.5, True, AZUL)
        self.pagina.draw_line((MARGEN, y + 19), (ANCHO - MARGEN, y + 19), color=AZUL, width=0.8)
        return y + 28

    def filas(self, y: float, filas: list[tuple[str, str, bool]], x0: float = MARGEN,
              x1: float = ANCHO - MARGEN, col: float = 165) -> float:
        alto = 18
        for etiqueta, valor, dudoso in filas:
            if dudoso:
                self.pagina.draw_rect(pymupdf.Rect(x0 + col - 4, y, x1, y + alto), color=None, fill=AMARILLO)
            self.texto(x0 + 4, y + 12.5, etiqueta, 9.5, color=GRIS, ancho_max=col - 10)
            self.texto(x0 + col, y + 12.5, valor or "—", 10, True, ancho_max=x1 - x0 - col - 4)
            self.pagina.draw_line((x0, y + alto), (x1, y + alto), color=LINEA, width=0.5)
            y += alto
        return y

    def fotos_grandes(self, y: float, fotos: list[tuple[str, Path]], y_max: float) -> float:
        """Las fotos una debajo de otra, cada una lo más grande que quepa (a lo ancho de la hoja o hasta
        llenar el alto que hay), centradas. Devuelve la y de debajo."""
        if not fotos:
            return y
        imagenes = [_reducida(ruta, 2000) for _, ruta in fotos]
        ancho_total = ANCHO - 2 * MARGEN
        pie, hueco = 14, 12
        alto_cada = (y_max - y - (pie + hueco) * len(fotos)) / len(fotos)
        for (nombre, _), (datos, w, h) in zip(fotos, imagenes):
            prop = w / h
            alto = min(alto_cada, ancho_total / prop)
            ancho = alto * prop
            x = MARGEN + (ancho_total - ancho) / 2
            rect = pymupdf.Rect(x, y, x + ancho, y + alto)
            self.pagina.insert_image(rect, stream=datos)
            self.pagina.draw_rect(rect, color=LINEA, width=0.5)
            self.texto(x, y + alto + 11, nombre, 8.5, color=GRIS)
            y += alto + pie + hueco
        return y

    def cabecera(self, titulo: str, subtitulo: str, fecha: str, nombre: str) -> float:
        p = self.pagina
        p.draw_rect(pymupdf.Rect(0, 0, ANCHO, 74), color=None, fill=AZUL)
        self.texto(MARGEN, 37, titulo, 19, True, (1, 1, 1))
        self.texto(MARGEN, 57, subtitulo, 10.5, color=(0.85, 0.9, 0.97))
        self.texto(ANCHO - MARGEN - self.largo(fecha, 10.5), 37, fecha, 10.5, color=(1, 1, 1))
        if nombre:
            self.texto(ANCHO - MARGEN - min(self.largo(nombre, 10.5, True), 260), 57, nombre, 10.5, True, (1, 1, 1),
                       ancho_max=260)
        return 92

    def pie(self, t: str) -> None:
        self.texto(MARGEN, ALTO - 24, t, 7.5, color=GRIS, ancho_max=ANCHO - 2 * MARGEN)


def _reducida(ruta: Path, lado_max: int = 1400) -> tuple[bytes, int, int]:
    """La foto en JPEG de como mucho 1400 px (2000 para las fotos a hoja entera)."""
    from PIL import Image
    with Image.open(ruta) as im:
        im = im.convert("RGB")
        im.thumbnail((lado_max, lado_max), Image.LANCZOS)
        b = io.BytesIO()
        im.save(b, "JPEG", quality=85)
        return b.getvalue(), im.width, im.height


def _valor(clave: str, valor: str) -> str:
    if clave.startswith("fecha_") and len(valor) == 10 and valor[4] == "-":
        return fecha_legible(valor)
    return valor


def crear(destino: Path, datos: dict[str, Any], carpeta: Path, archivo: str = "") -> Path:
    """datos: los datos del registro. carpeta: donde están frente.jpg, reverso.jpg, sim.jpg…
    archivo: el nombre del PDF, para el pie de página."""
    finales: dict[str, str] = datos["datos"]
    dudosos = set(datos.get("dudosos_sin_corregir") or {})
    h = Hoja()
    f = datos["fecha_registro"]
    fecha = f"{fecha_legible(f[:10])}  {f[11:16]}"
    nombre = finales.get("nombre_completo") or " ".join(x for x in (finales.get("nombres"), finales.get("apellidos")) if x)
    tipo_nombre = datos.get("tipo_nombre", "") or "Documento"
    pie = f"Generado por el Escáner de documentos · {archivo or destino.stem}"
    fin_fotos = ALTO - 46                     # hasta dónde pueden llegar las fotos (debajo va el pie)

    # ---- hoja 1: el documento, sus fotos en grande y debajo los datos
    y = h.cabecera("Registro de cliente", f"{tipo_nombre}  +  Tarjeta SIM", fecha, nombre)
    y = h.titulo(y, f"Documento de identidad · {tipo_nombre}")
    filas = [(t, _valor(k, finales[k]), k in dudosos) for k, t in ETIQUETAS if finales.get(k)]
    if datos.get("tipo") != "cedula_antigua":
        filas = [fila for fila in filas if fila[0] != "Nombre completo"]
    fotos = [(NOMBRE_LADO[l], carpeta / f"{l}.jpg") for l in ("frente", "pagina", "reverso") if (carpeta / f"{l}.jpg").exists()]
    y = h.fotos_grandes(y, fotos, fin_fotos - 18 * len(filas) - 8)
    h.filas(y, filas)
    h.pie(f"Hoja 1 de 3 · {pie}")

    # ---- hoja 2: la foto de la SIM, ocupando la hoja
    h.nueva()
    y = h.cabecera("Tarjeta SIM", "Foto de la tarjeta", fecha, nombre)
    foto_sim = carpeta / "sim.jpg"
    if foto_sim.exists():
        h.fotos_grandes(y, [("Foto de la SIM", foto_sim)], fin_fotos)
    else:
        h.texto(MARGEN, y + 20, "No hay foto de la SIM.", 11, color=GRIS)
    h.pie(f"Hoja 2 de 3 · {pie}")

    # ---- hoja 3: los datos de la SIM y las notas
    h.nueva()
    y = h.cabecera("Tarjeta SIM", "Datos de la tarjeta", fecha, nombre)
    y = h.titulo(y, "Datos de la SIM")
    filas_sim = [(t, finales.get(k, ""), k in dudosos) for k, t in ETIQUETAS_SIM]
    y = h.filas(y, filas_sim, col=150) + 18
    notas = []
    if dudosos:
        nombres = dict(ETIQUETAS + ETIQUETAS_SIM)
        notas.append("En amarillo: datos que el lector no leyó con seguridad y no se corrigieron a mano")
        notas.append("(" + ", ".join(nombres.get(k, k).lower() for k in sorted(dudosos)) + ").")
    if datos.get("corregidos_a_mano"):
        notas.append(f"Datos corregidos a mano al escanear: {len(datos['corregidos_a_mano'])}.")
    for nota in notas:
        h.texto(MARGEN, y, nota, 8.5, color=GRIS, ancho_max=ANCHO - 2 * MARGEN)
        y += 12
    h.pie(f"Hoja 3 de 3 · {pie}")

    h.doc.set_metadata({"title": f"Registro {nombre}".strip(), "creator": "Escáner de documentos"})
    h.doc.subset_fonts()
    h.doc.save(destino, garbage=3, deflate=True)
    h.doc.close()
    return destino
