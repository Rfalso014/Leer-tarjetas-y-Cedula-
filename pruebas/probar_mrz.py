"""Pruebas de la MRZ con los datos de ejemplo de la norma ICAO 9303 (dígitos de control conocidos).

1) Texto con errores típicos del OCR → se tiene que recuperar.
2) Imágenes sintéticas (pasaporte TD3 y reverso de tarjeta TD1) → lector completo.

    python pruebas\\probar_mrz.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "servidor"))
sys.stdout.reconfigure(encoding="utf-8")

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

import mrz  # noqa: E402
from lector import leer_documento  # noqa: E402

TD3 = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
       "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
TD1 = ["I<UTOD231458907<<<<<<<<<<<<<<<",
       "7408122F1204159UTO<<<<<<<<<<<6",
       "ERIKSSON<<ANNA<MARIA<<<<<<<<<<"]

fallos = 0


def comprobar(nombre, cond):
    global fallos
    print(("  ✓ " if cond else "  ✗ ") + nombre)
    fallos += 0 if cond else 1


print("1) Texto con errores de OCR")
r = mrz.interpretar([mrz.limpiar(x) for x in TD3])
comprobar("TD3 limpia es válida", r and r["valida"])
comprobar("TD3 datos", r["numero_documento"] == "L898902C3" and r["apellidos"] == "ERIKSSON"
          and r["nombres"] == "ANNA MARIA" and r["fecha_nacimiento"] == "1974-08-12" and r["sexo"] == "F")
sucia = ["P<UTOERIKSSON«ANNA<MARIA<<<<<<<KKK<<<<<<<<<", "L898902C36UT07408122F12O4159ZE184226B<<<<<1O"]
r = mrz.interpretar([mrz.limpiar(x) for x in sucia])
comprobar("TD3 con «, KKK, O por 0 y un < de menos → válida", r and r["valida"])
r = mrz.interpretar([mrz.limpiar(x) for x in TD1])
comprobar("TD1 limpia es válida", r and r["valida"] and r["numero_documento"] == "D23145890")
r = mrz.votar([[mrz.limpiar(x) for x in TD1],
               [mrz.limpiar(TD1[0].replace("D2314", "D2Z14")), TD1[1], TD1[2]],
               [TD1[0], TD1[1].replace("7408", "74O8"), TD1[2]]])
comprobar("TD1 votada entre lecturas con errores → válida", r and r["valida"])

# pasaporte INVENTADO con número todo de cifras y número personal lleno (la línea 2 lleva un solo «<»)
cd = mrz.digito_control
num, nac, ven, personal = "482917365", "800101", "290616", "123456789<0123"
l2 = num + cd(num) + "UTO" + nac + cd(nac) + "M" + ven + cd(ven) + personal + cd(personal)
l2 += cd(l2[0:10] + l2[13:20] + l2[21:43])
l1 = "P<UTOPEREZ<<JUAN<<<<<<<<<<<<<<<<<<<<<<<<<<<<"
r = mrz.interpretar([l1, l2])
comprobar("TD3 inventada (línea 2 con un solo «<») es válida", r and r["valida"])
# una cifra del número sin leer («?») y un 6 leído como 0 en el vencimiento: los dígitos de control lo arreglan
mala = l2[:1] + "?" + l2[2:21] + "290610" + l2[27:]
r = mrz.interpretar([l1, mala])
comprobar("cifra sin leer en el número y 6→0 en la fecha → se recuperan",
          r and r["valida"] and r["numero_documento"] == num and r["fecha_vencimiento"] == "2029-06-16")

print("\n2) Imágenes sintéticas por el lector completo")
fuente = ImageFont.truetype(r"C:\Windows\Fonts\consola.ttf", 46)
fuente_t = ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", 40)


def tarjeta(lineas, titulo, tam):
    img = Image.new("RGB", tam, (236, 232, 222))
    d = ImageDraw.Draw(img)
    d.text((60, 40), titulo, font=fuente_t, fill=(30, 30, 60))
    y = tam[1] - 70 * len(lineas) - 40
    for l in lineas:
        d.text((50, y), l, font=fuente, fill=(10, 10, 10))
        y += 70
    fondo = Image.new("RGB", (tam[0] + 200, tam[1] + 200), (40, 40, 45))
    fondo.paste(img, (100, 100))
    return fondo


with tempfile.TemporaryDirectory() as t:
    for nombre, lineas, titulo, tam, esperado in [
        ("pasaporte", TD3, "PASAPORTE / PASSPORT", (1290, 900), "pasaporte"),
        ("reverso", TD1, "REVERSO", (900, 570), "cedula_reverso"),
    ]:
        ruta = Path(t) / f"{nombre}.png"
        tarjeta(lineas, titulo, tam).save(ruta)
        res, _ = leer_documento(ruta.read_bytes(), "auto")
        c = res["campos"]
        print(f"  [{nombre}] tipo={res['tipo']} mrz válida={res['mrz'] and res['mrz']['valida']} "
              f"nº={c.get('numero_documento', {}).get('valor')} {c.get('apellidos', {}).get('valor')}, "
              f"{c.get('nombres', {}).get('valor')} nac={c.get('fecha_nacimiento', {}).get('mostrar')} "
              f"venc={c.get('fecha_vencimiento', {}).get('mostrar')} ({res['segundos']} s)")
        comprobar(f"{nombre}: tipo {esperado}", res["tipo"] == esperado)
        comprobar(f"{nombre}: MRZ válida", bool(res["mrz"] and res["mrz"]["valida"]))

print("\nTODO BIEN" if not fallos else f"\n{fallos} FALLO(S)")
sys.exit(1 if fallos else 0)
