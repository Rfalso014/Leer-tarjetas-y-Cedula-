"""Prueba del lector de SIM:  python pruebas\\probar_sim.py <foto de la SIM>
Lee la foto tal cual, girada 90° y con el código que leería el móvil."""

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "servidor"))
sys.stdout.reconfigure(encoding="utf-8")

from PIL import Image  # noqa: E402

from sim import leer_sim  # noqa: E402

crudo = Path(sys.argv[1]).read_bytes()


def resumen(nombre, r):
    datos = {k: f"{v['valor']} ({v['votos']} votos{', DUDOSO' if v['dudoso'] else ''})" for k, v in r["campos"].items()}
    print(f"== {nombre}: {r['calidad']['nivel'].upper()}  giro {r['giro']}°  {r['segundos']} s")
    for k, v in datos.items():
        print(f"   {k:6} {v}")
    for t in r["calidad"]["errores"] + r["calidad"]["avisos"]:
        print("   ·", t)


resumen("normal", leer_sim(crudo)[0])
im = Image.open(io.BytesIO(crudo)).rotate(90, expand=True)
b = io.BytesIO()
im.save(b, "JPEG", quality=90)
resumen("girada 90°", leer_sim(b.getvalue())[0])
resumen("con código del móvil", leer_sim(crudo, codigos_movil=["89010200126649835554"])[0])
