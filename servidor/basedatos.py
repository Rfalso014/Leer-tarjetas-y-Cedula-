"""Copia del registro en PostgreSQL (base «escaner», tabla «registros»).

El CSV (registro/registro.csv) sigue siendo la fuente de verdad: así un envío nunca se pierde aunque PostgreSQL
esté apagado. Después de cada envío, y al arrancar, se pasan a PostgreSQL las filas del CSV que aún no están
(se reconocen por la ruta del PDF y la fecha). Si la base no responde, se reintenta en el siguiente envío.

Conexión: config.json → "postgres": {"host", "puerto", "base", "usuario", "contrasena"}."""

from __future__ import annotations

import csv
import datetime as dt
import threading
import time
from typing import Any

import almacen

COLUMNAS_FECHA = {"fecha_nacimiento", "fecha_vencimiento", "fecha_expedicion"}
_cerrojo = threading.Lock()
estado: dict[str, Any] = {"ok": None, "mensaje": "Aún no se ha comprobado.", "registros": None, "cuando": None}

TABLA = """
CREATE TABLE IF NOT EXISTS registros (
    id                 bigserial PRIMARY KEY,
    fecha_registro     timestamp NOT NULL,
    tipo               text NOT NULL DEFAULT '',
    numero_cedula      text NOT NULL DEFAULT '',
    numero_documento   text NOT NULL DEFAULT '',
    nombres            text NOT NULL DEFAULT '',
    apellidos          text NOT NULL DEFAULT '',
    nombre_completo    text NOT NULL DEFAULT '',
    sexo               text NOT NULL DEFAULT '',
    fecha_nacimiento   date,
    lugar_nacimiento   text NOT NULL DEFAULT '',
    nacionalidad       text NOT NULL DEFAULT '',
    estado_civil       text NOT NULL DEFAULT '',
    ocupacion          text NOT NULL DEFAULT '',
    sangre             text NOT NULL DEFAULT '',
    fecha_vencimiento  date,
    fecha_expedicion   date,
    pais_emisor        text NOT NULL DEFAULT '',
    autoridad          text NOT NULL DEFAULT '',
    iccid              text NOT NULL DEFAULT '',
    pin                text NOT NULL DEFAULT '',
    puk                text NOT NULL DEFAULT '',
    mrz_valida         text NOT NULL DEFAULT '',
    corregidos         text NOT NULL DEFAULT '',
    dudosos            text NOT NULL DEFAULT '',
    origen             text NOT NULL DEFAULT '',
    pdf                text NOT NULL DEFAULT '',
    copiado_en         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (fecha_registro, pdf)
);
CREATE INDEX IF NOT EXISTS registros_documento ON registros (numero_documento);
CREATE INDEX IF NOT EXISTS registros_cedula ON registros (numero_cedula);
CREATE INDEX IF NOT EXISTS registros_fecha ON registros (fecha_registro DESC);
"""


def configurado() -> dict[str, Any] | None:
    pg = almacen.leer_config().get("postgres")
    return pg if isinstance(pg, dict) and pg.get("contrasena") else None


def _conectar(pg: dict[str, Any]):
    import psycopg2  # noqa: PLC0415
    return psycopg2.connect(host=pg.get("host", "127.0.0.1"), port=int(pg.get("puerto", 5432)),
                            dbname=pg.get("base", "escaner"), user=pg.get("usuario", "escaner"),
                            password=pg["contrasena"], connect_timeout=5, application_name="escaner de documentos")


def _fecha(txt: str) -> dt.date | None:
    try:
        return dt.datetime.strptime(txt.strip(), "%d/%m/%Y").date()
    except (ValueError, AttributeError):
        return None


def _filas_csv() -> list[dict[str, str]]:
    ruta = almacen.REGISTRO / "registro.csv"
    if not ruta.exists():
        return []
    titulos = {t: k for k, t in almacen.COLUMNAS}
    with open(ruta, newline="", encoding="utf-8-sig") as f:
        return [{titulos.get(k, k): (v or "") for k, v in fila.items() if k} for fila in csv.DictReader(f)]


def sincronizar() -> dict[str, Any]:
    """Pasa a PostgreSQL las filas del CSV que faltan. Nunca lanza: deja el resultado en `estado`."""
    pg = configurado()
    if not pg:
        estado.update(ok=None, mensaje="PostgreSQL no está configurado.", registros=None)
        return dict(estado)
    with _cerrojo:
        try:
            con = _conectar(pg)
        except Exception as e:  # noqa: BLE001
            estado.update(ok=False, mensaje=f"No se pudo conectar: {str(e).strip().splitlines()[0][:200]}",
                          cuando=time.strftime("%d/%m %H:%M"))
            return dict(estado)
        try:
            with con, con.cursor() as cur:
                cur.execute(TABLA)
                cur.execute("SELECT fecha_registro, pdf FROM registros")
                hay = {(f, p) for f, p in cur.fetchall()}
                nuevas = 0
                claves = [k for k, _ in almacen.COLUMNAS]
                for fila in _filas_csv():
                    try:
                        cuando = dt.datetime.strptime(fila.get("fecha_registro", ""), "%d/%m/%Y %H:%M:%S")
                    except ValueError:
                        continue
                    if (cuando, fila.get("pdf", "")) in hay:
                        continue
                    valores = [cuando if k == "fecha_registro" else _fecha(fila.get(k, "")) if k in COLUMNAS_FECHA
                               else fila.get(k, "") for k in claves]
                    cur.execute(f"INSERT INTO registros ({', '.join(claves)}) VALUES ({', '.join(['%s'] * len(claves))}) "
                                "ON CONFLICT (fecha_registro, pdf) DO NOTHING", valores)
                    nuevas += cur.rowcount
                cur.execute("SELECT count(*) FROM registros")
                total = cur.fetchone()[0]
            estado.update(ok=True, registros=total, cuando=time.strftime("%d/%m %H:%M"),
                          mensaje=f"Conectada. {nuevas} registros copiados ahora." if nuevas else "Conectada y al día.")
        except Exception as e:  # noqa: BLE001
            estado.update(ok=False, mensaje=f"Error al copiar: {str(e).strip().splitlines()[0][:200]}",
                          cuando=time.strftime("%d/%m %H:%M"))
        finally:
            con.close()
    return dict(estado)


def sincronizar_aparte() -> None:
    """Después de un envío: en segundo plano, para que el teléfono no espere a la base de datos."""
    if configurado():
        threading.Thread(target=sincronizar, daemon=True, name="postgres").start()
