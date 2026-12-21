"""The PDF of each record: photo(s) of the document, its data and the SIM card's data, on one A4 sheet."""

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
        self.pagina = self.doc.new_page(width=ANCHO, height=ALTO)
        self.fuentes = {}
        for nombre, ruta in FUENTES.items():
            if ruta.exists():
                self.pagina.insert_font(fontname=nombre, fontfile=str(ruta))
                self.fuentes[nombre] = pymupdf.Font(fontfile=str(ruta))
        if len(self.fuentes) < 2:   # sin Arial: las fuentes que trae el PDF
            self.fuentes = {"normal": pymupdf.Font("helv"), "negrita": pymupdf.Font("hebo")}
            self.nombres = {"normal": "helv", "negrita": "hebo"}
        else:
            self.nombres = {"normal": "normal", "negrita": "negrita"}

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

    def fotos(self, y: float, fotos: list[tuple[str, Path]], alto_max: float, x0: float = MARGEN,
              ancho_total: float = ANCHO - 2 * MARGEN) -> float:
        """Las fotos en fila, del mismo alto, sin pasarse del ancho. Devuelve la y de debajo."""
        if not fotos:
            return y
        imagenes = [_reducida(ruta) for _, ruta in fotos]
        medidas = [ancho / alto for _, ancho, alto in imagenes]
        hueco = 10
        alto = min(alto_max, (ancho_total - hueco * (len(fotos) - 1)) / sum(medidas))
        x = x0
        for (nombre, _), (datos, _, _), prop in zip(fotos, imagenes, medidas):
            rect = pymupdf.Rect(x, y, x + alto * prop, y + alto)
            self.pagina.insert_image(rect, stream=datos)
            self.pagina.draw_rect(rect, color=LINEA, width=0.5)
            self.texto(x, y + alto + 11, nombre, 8, color=GRIS)
            x += alto * prop + hueco
        return y + alto + 18


def _reducida(ruta: Path, lado_max: int = 1400) -> tuple[bytes, int, int]:
    """La foto en JPEG de como mucho 1400 px (de sobra para imprimir a ese tamaño)."""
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
    p = h.pagina

    # cabecera
    p.draw_rect(pymupdf.Rect(0, 0, ANCHO, 74), color=None, fill=AZUL)
    h.texto(MARGEN, 37, "Registro de cliente", 19, True, (1, 1, 1))
    h.texto(MARGEN, 57, f"{datos.get('tipo_nombre', '')}  +  Tarjeta SIM", 10.5, color=(0.85, 0.9, 0.97))
    f = datos["fecha_registro"]
    fecha = f"{fecha_legible(f[:10])}  {f[11:16]}"
    h.texto(ANCHO - MARGEN - h.largo(fecha, 10.5), 37, fecha, 10.5, color=(1, 1, 1))
    nombre = finales.get("nombre_completo") or " ".join(x for x in (finales.get("nombres"), finales.get("apellidos")) if x)
    if nombre:
        h.texto(ANCHO - MARGEN - min(h.largo(nombre, 10.5, True), 260), 57, nombre, 10.5, True, (1, 1, 1), ancho_max=260)
    y = 92

    # documento: fotos y datos
    y = h.titulo(y, "Documento de identidad")
    fotos = [(NOMBRE_LADO[l], carpeta / f"{l}.jpg") for l in ("frente", "pagina", "reverso") if (carpeta / f"{l}.jpg").exists()]
    y = h.fotos(y, fotos, 175)
    filas = [(t, _valor(k, finales[k]), k in dudosos) for k, t in ETIQUETAS if finales.get(k)]
    if datos.get("tipo") != "cedula_antigua":
        filas = [fila for fila in filas if fila[0] != "Nombre completo"]
    y = h.filas(y, filas) + 18

    # SIM: datos a la izquierda, foto a la derecha
    y = h.titulo(y, "Tarjeta SIM")
    foto_sim = carpeta / "sim.jpg"
    hueco_foto = 0
    abajo_foto = y
    if foto_sim.exists():
        alto_max = max(80, ALTO - 70 - y)
        _, w_sim, h_sim = _reducida(foto_sim, 200)
        prop = w_sim / h_sim
        ancho_foto = min(190, alto_max * prop)
        hueco_foto = ancho_foto + 18
        abajo_foto = h.fotos(y, [("Foto de la SIM", foto_sim)], alto_max, x0=ANCHO - MARGEN - ancho_foto, ancho_total=ancho_foto)
    filas_sim = [(t, finales.get(k, ""), k in dudosos) for k, t in ETIQUETAS_SIM]
    y_tabla = h.filas(y, filas_sim, x1=ANCHO - MARGEN - hueco_foto, col=150) + 14

    # notas, debajo de la tabla de la SIM
    notas = []
    if dudosos:
        nombres = dict(ETIQUETAS + ETIQUETAS_SIM)
        notas.append("En amarillo: datos que el lector no leyó con seguridad y no se corrigieron a mano")
        notas.append("(" + ", ".join(nombres.get(k, k).lower() for k in sorted(dudosos)) + ").")
    if datos.get("corregidos_a_mano"):
        notas.append(f"Datos corregidos a mano al escanear: {len(datos['corregidos_a_mano'])}.")
    for nota in notas:
        h.texto(MARGEN, y_tabla, nota, 8.5, color=GRIS, ancho_max=ANCHO - 2 * MARGEN - hueco_foto)
        y_tabla += 12
    del abajo_foto

    h.texto(MARGEN, ALTO - 24, f"Generado por el Escáner de documentos · {archivo or destino.stem}", 7.5, color=GRIS,
            ancho_max=ANCHO - 2 * MARGEN)
    h.doc.set_metadata({"title": f"Registro {nombre}".strip(), "creator": "Escáner de documentos"})
    h.doc.subset_fonts()
    h.doc.save(destino, garbage=3, deflate=True)
    h.doc.close()
    return destino
