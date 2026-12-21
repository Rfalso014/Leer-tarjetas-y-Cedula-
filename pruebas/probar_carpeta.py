"""Pasa el lector por todas las fotos de una carpeta y muestra un resumen.

    python pruebas\\probar_carpeta.py "C:\\ruta\\a\\las\\fotos" [auto|cedula|pasaporte|sim]
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "servidor"))
sys.stdout.reconfigure(encoding="utf-8")

from lector import leer_documento  # noqa: E402

carpeta = Path(sys.argv[1])
tipo = sys.argv[2] if len(sys.argv) > 2 else "auto"
for f in sorted(os.listdir(carpeta)):
    if not f.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp", ".heic")):
        continue
    r, _ = leer_documento((carpeta / f).read_bytes(), tipo)
    c = r["calidad"]
    print(f"\n=== {f}  →  {r['tipo_nombre']}  [{c['nivel'].upper()}]  {r['segundos']} s  "
          f"(giro {r['giro']}°, doc. detectado: {c['documento_detectado']}, ancho {c['ancho_px']} px, "
          f"nitidez {c['nitidez']}, brillo {c['brillo']}, reflejo {c['reflejo_zona']})")
    for k, v in r["campos"].items():
        marca = "⚠" if v["dudoso"] else "✓"
        print(f"   {marca} {v['etiqueta']:<22} {v['mostrar']!s:<35} {v['votos']}/{v['lecturas']} {v['motivo']}")
    for e in c["errores"]:
        print("   ✗", e)
    for a in c["avisos"]:
        print("   ·", a)
    if r["mrz"]:
        print("   MRZ:", r["mrz"]["lineas"], "válida" if r["mrz"]["valida"] else "NO válida")
