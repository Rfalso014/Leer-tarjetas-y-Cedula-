"""Prueba del guardado completo (documento + SIM → carpeta, PDF, CSV y Excel) en una carpeta de prueba.

    python pruebas\\probar_guardado.py <foto documento> <foto SIM> <carpeta de prueba>

No toca la configuración: la carpeta de prueba solo se usa aquí. Deja una vista del PDF en <carpeta>\\vista_pdf.png
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "servidor"))
sys.stdout.reconfigure(encoding="utf-8")

import pymupdf  # noqa: E402

import almacen  # noqa: E402
import imagen  # noqa: E402
from lector import leer_documento  # noqa: E402
from sim import leer_sim  # noqa: E402

foto_doc, foto_sim, carpeta = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
carpeta.mkdir(parents=True, exist_ok=True)
config_real = almacen.leer_config
almacen.leer_config = lambda: {**config_real(), "carpeta": str(carpeta)}

fid = almacen.nueva_ficha()
r, base = leer_documento(foto_doc.read_bytes(), "cedula")
almacen.guardar_lado(fid, "frente", foto_doc.read_bytes(), imagen.jpeg(base, 90), r)
s, base_s = leer_sim(foto_sim.read_bytes())
almacen.guardar_lado(fid, "sim", foto_sim.read_bytes(), imagen.jpeg(base_s, 90), s)

combinado = almacen.combinar(fid)
campos = {k: c.get("valor", "") for k, c in combinado["campos"].items() if c.get("valor")}
print("Campos a guardar:", campos)
res = almacen.guardar(fid, campos)
print("Guardado en:", res)
with pymupdf.open(res["pdf"]) as d:
    print("Páginas del PDF:", d.page_count)
    d[0].get_pixmap(dpi=90).save(carpeta / "vista_pdf.png")
print((carpeta / "registro.csv").read_text(encoding="utf-8-sig"))
