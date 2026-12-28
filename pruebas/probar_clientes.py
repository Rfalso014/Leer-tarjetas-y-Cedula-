"""Prueba del Excel de clientes: solo entran los que tienen nombre, número y SIM bien leídos. Datos INVENTADOS.

    python pruebas/probar_clientes.py

Todo se hace en una carpeta temporal que se borra al terminar; no toca registro/ ni la carpeta de envío."""
import io
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "servidor"))
sys.stdout.reconfigure(encoding="utf-8")

import almacen  # noqa: E402
import basedatos  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from PIL import Image  # noqa: E402

basedatos.sincronizar_aparte = lambda: None     # la prueba nunca escribe en la base de datos real
SIM = "8900000000000000011"
CEDULA = {"tipo": "Cédula (nueva)", "numero_cedula": "000-0000001-1", "nombres": "MARIA", "apellidos": "PEREZ PRUEBA", "iccid": SIM}
PASAPORTE = {"tipo": "Pasaporte", "numero_documento": "XX0000003", "nombres": "JEAN", "apellidos": "PRUEBA", "iccid": SIM}
CASOS = [   # (qué se prueba, cambios sobre el cliente, ¿tiene que salir?)
    ("cédula completa", CEDULA, {}, True),
    ("pasaporte completo", PASAPORTE, {}, True),
    ("cédula antigua, con el nombre entero", CEDULA, {"tipo": "Cédula (antigua)", "nombres": "", "apellidos": "",
                                                    "nombre_completo": "MARIA PEREZ PRUEBA"}, True),
    ("dudoso otro dato que no va en el Excel", CEDULA, {"dudosos": "lugar_nacimiento, puk"}, True),
    ("nombre dudoso", CEDULA, {"dudosos": "lugar_nacimiento, nombres"}, False),
    ("apellido dudoso", CEDULA, {"dudosos": "apellidos"}, False),
    ("cédula dudosa", CEDULA, {"dudosos": "numero_cedula"}, False),
    ("pasaporte dudoso", PASAPORTE, {"dudosos": "numero_documento"}, False),
    ("SIM dudosa", CEDULA, {"dudosos": "iccid"}, False),
    ("sin SIM", CEDULA, {"iccid": ""}, False),
    ("SIM a medias", CEDULA, {"iccid": "89000000"}, False),
    ("sin cédula", CEDULA, {"numero_cedula": ""}, False),
    ("cédula a medias", CEDULA, {"numero_cedula": "000-00001"}, False),
    ("sin apellidos", CEDULA, {"apellidos": ""}, False),
    ("sin número de pasaporte", PASAPORTE, {"numero_documento": ""}, False),
]
fallos = 0


def comprobar(que: str, bien: bool) -> None:
    global fallos
    fallos += not bien
    print("  bien " if bien else "  MAL  ", que)


def leer(datos: bytes) -> list[tuple]:
    return list(load_workbook(io.BytesIO(datos))["Clientes"].iter_rows(min_row=2, values_only=True))


vacia = {k: "" for k, _ in almacen.COLUMNAS} | {"fecha_registro": "28/12/2026 09:14:33"}
for que, base, cambios, sale in CASOS:
    comprobar(f"{que} → {'sale' if sale else 'no sale'}", (almacen._cliente(vacia | base | cambios) is not None) == sale)

with tempfile.TemporaryDirectory() as t:
    raiz = Path(t)
    almacen.CONFIG, almacen.REGISTRO, almacen.TEMPORAL = raiz / "config.json", raiz / "registro", raiz / "temporal"
    (raiz / "envios").mkdir()
    almacen.CONFIG.write_text(json.dumps({"carpeta": str(raiz / "envios")}), encoding="utf-8")
    comprobar("sin ningún envío, el Excel sale vacío", leer(almacen.excel_clientes(almacen.REGISTRO)) == [])

    def enviar(dudoso: str = "", **cambios: str) -> dict:
        datos = {k: v for k, v in (CEDULA | cambios).items() if k != "tipo"}
        b = io.BytesIO()
        Image.new("RGB", (600, 380), "white").save(b, "JPEG")
        fid = almacen.nueva_ficha()
        for lado, tipo in (("frente", "cedula_nueva"), ("sim", "sim")):
            campos = {k: {"valor": v, "confianza": 1, "dudoso": k == dudoso, "motivo": ""} for k, v in datos.items()
                      if (k == "iccid") == (lado == "sim")}
            almacen.guardar_lado(fid, lado, b.getvalue(), b.getvalue(), {"tipo": tipo, "tipo_nombre": tipo, "campos": campos})
        return almacen.guardar(fid, datos)

    enviar()
    enviar(dudoso="iccid", nombres="NO SALE")
    enviar(nombres="=1+1")
    archivo = almacen.REGISTRO / "clientes.xlsx"
    filas = leer(archivo.read_bytes())
    comprobar("3 envíos, uno con la SIM dudosa → 2 clientes", [f[1] for f in filas] == ["MARIA PEREZ PRUEBA", "=1+1 PEREZ PRUEBA"])
    comprobar("los 19 números de la SIM, enteros", filas[0][4] == SIM)
    celda = load_workbook(archivo)["Clientes"]["B3"]
    comprobar("un nombre que empieza por «=» no se convierte en fórmula", celda.data_type == "s")
    if sys.platform == "win32":                 # como si alguien lo tuviera abierto en Excel
        import ctypes
        abrir = ctypes.windll.kernel32.CreateFileW
        abrir.restype = ctypes.c_void_p
        h = abrir(str(archivo), 0x80000000, 1, None, 3, 0, None)
        r = enviar(nombres="ANA")
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))
        comprobar("con el Excel abierto, el envío llega igual", r["ok"] and len(list((raiz / "envios").glob("*.pdf"))) == 4)
        almacen.actualizar_clientes()
        comprobar("y al arrancar se pone al día", len(leer(archivo.read_bytes())) == 3)

print("TODO BIEN" if not fallos else f"{fallos} FALLOS")
sys.exit(bool(fallos))