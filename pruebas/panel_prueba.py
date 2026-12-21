"""Servidor de prueba del panel del administrador, con 48 registros INVENTADOS (nunca datos reales).

    python pruebas/panel_prueba.py            → http://127.0.0.1:8091/admin   (contraseña: 123456789/admin)

Todo (config, registro, PDF de prueba) va a una carpeta temporal; no toca servidor/config.json, registro/ ni la
carpeta de envíos reales. Para empezar de cero, borra la carpeta que se indica al arrancar."""
import csv
import datetime as dt
import json
import random
import sys
import tempfile
from pathlib import Path

AQUI = Path(tempfile.gettempdir()) / "escaner_panel_prueba"
AQUI.mkdir(exist_ok=True)
print("Datos de prueba en", AQUI)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "servidor"))

import almacen  # noqa: E402

almacen.CONFIG = AQUI / "config.json"
almacen.REGISTRO = AQUI / "registro"
ENVIOS = AQUI / "envios"
ENVIOS.mkdir(exist_ok=True)
almacen.REGISTRO.mkdir(exist_ok=True)
if not almacen.CONFIG.exists():
    almacen.CONFIG.write_text(json.dumps({"carpeta": str(ENVIOS), "clave": "123456"}), encoding="utf-8")

import pymupdf  # noqa: E402

NOMBRES = [("MARÍA ELENA", "TORRES DÍAZ", "F", "MÉXICO", "MEXICANA"), ("JUAN CARLOS", "PÉREZ SOTO", "M", "", "DOMINICANA"),
           ("JEAN PIERRE", "LOUIS", "M", "HAITÍ", "HAITIANO"), ("ANNA", "MÜLLER", "F", "ALEMANIA", "ALEMANA"),
           ("MARÍA DE LOS ÁNGELES GUADALUPE", "FERNÁNDEZ DE LA CRUZ MONTENEGRO", "F", "", "DOMINICANA"),
           ("LUIS", "GÓMEZ", "M", "VENEZUELA", "VENEZOLANA"), ("ROSA", "MARTÍNEZ", "F", "", "DOMINICANA"),
           ("WILNER", "JOSEPH", "M", "HAITÍ", "HAITIANO"), ("ISABEL", "REYES", "F", "COLOMBIA", "COLOMBIANA")]
csv_ruta = almacen.REGISTRO / "registro.csv"
if not csv_ruta.exists():
    random.seed(4)
    ahora = dt.datetime(2026, 12, 21, 11, 30)
    with open(csv_ruta, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([t for _, t in almacen.COLUMNAS])
        filas = []
        for i in range(48):
            nom, ape, sexo, pais, nacio = NOMBRES[i % len(NOMBRES)]
            cuando = ahora - dt.timedelta(hours=i * 7 + random.randint(0, 5), minutes=random.randint(0, 59))
            tipo = "Pasaporte" if pais else random.choice(["Cédula (nueva)", "Cédula (nueva)", "Cédula (antigua)"])
            if i % 11 == 5:
                tipo, nom, ape = "SIM", "", ""
            pdf = ENVIOS / f"prueba_{i}.pdf"
            if i % 13 != 7:                      # alguno sin PDF, para ver ese caso
                doc = pymupdf.open()
                p = doc.new_page()
                p.insert_text((72, 100), f"PRUEBA {tipo}: {nom} {ape}", fontsize=16)
                doc.save(pdf)
            fila = {k: "" for k, _ in almacen.COLUMNAS}
            ced = f"00{i % 9}-00000{i:02d}-{i % 10}" if tipo.startswith("Cédula") else ""
            fila.update(fecha_registro=cuando.strftime("%d/%m/%Y %H:%M:%S"), tipo=tipo, numero_cedula=ced,
                        numero_documento=ced or (f"P{i:08d}" if tipo == "Pasaporte" else ""), nombres=nom, apellidos=ape,
                        nombre_completo=f"{nom} {ape}".strip(), sexo=sexo if nom else "", fecha_nacimiento="14/03/1988" if nom else "",
                        nacionalidad=nacio if nom else "", fecha_vencimiento="02/05/2031" if nom else "",
                        pais_emisor=pais if tipo == "Pasaporte" else "", corregidos="apellidos" if i % 5 == 2 else "",
                        dudosos="fecha_vencimiento" if i % 7 == 3 else "", origen=random.choice(["internet", "red local", "este PC"]),
                        pdf=str(pdf), iccid=f"89180000000000{i:05d}" if tipo == "SIM" else "")
            filas.append(fila)
        for fila in reversed(filas):
            w.writerow([fila[k] for k, _ in almacen.COLUMNAS])
    (almacen.REGISTRO / "actividad.log").write_text(
        "2026-12-21 09:10:01  escanear  200    2.1 s  internet  pasaporte · repetir · MEX · La foto tiene muy poca resolución\n"
        "2026-12-21 09:11:30  escanear  200    1.8 s  internet  pasaporte · buena · MEX\n"
        "2026-12-21 09:12:40  guardar   200    0.9 s  internet  \n"
        "2026-12-21 10:02:00  escanear  200    1.5 s  red local cedula_nueva · dudosa · faltan: sangre\n"
        "2026-12-21 10:20:00  escanear  200    1.5 s  red local pasaporte · repetir · HTI · Hay un reflejo de luz\n", encoding="utf-8")
    apr = almacen.REGISTRO / "aprendizaje"
    apr.mkdir(exist_ok=True)
    (apr / "estadisticas.json").write_text(json.dumps({
        "pasaporte|HTI": {"envios": 6, "campos": {"fecha_vencimiento": {"bien": 4, "corregido": 2, "faltaba": 0}, "apellidos": {"bien": 6}}},
        "cedula_nueva|DOM": {"envios": 21, "campos": {"sangre": {"bien": 15, "corregido": 1, "faltaba": 5}, "nombres": {"bien": 21}}},
        "pasaporte|MEX": {"envios": 1, "campos": {"nombres": {"bien": 1}}}}), encoding="utf-8")
    (apr / "posiciones.json").write_text(json.dumps({"pasaporte|HTI": {"a": [1, 2], "b": [1, 2], "c": [1, 2]}}), encoding="utf-8")

import basedatos  # noqa: E402

basedatos.sincronizar_aparte = lambda: None     # la prueba nunca escribe en la base de datos real

import uvicorn  # noqa: E402

import app  # noqa: E402

uvicorn.run(app.app, host="127.0.0.1", port=8091, log_level="warning")
