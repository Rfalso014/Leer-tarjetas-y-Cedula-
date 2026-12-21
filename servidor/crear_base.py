"""Crea la base de datos PostgreSQL del escáner y la deja conectada.

Uso (en una terminal, desde la carpeta del proyecto):

    python servidor\\crear_base.py

Qué hace:
  1. Pide la contraseña del superusuario «postgres» (la escribe la persona; no se guarda en ningún sitio).
  2. Crea el usuario «escaner» con una contraseña larga al azar, y la base «escaner» (dueña: escaner).
     Si ya existen, no los borra: solo le pone al usuario la contraseña nueva.
  3. Guarda la conexión en servidor/config.json → "postgres" (ese archivo nunca se sube a GitHub).
  4. Crea la tabla «registros» y copia en ella todo lo que ya hay en registro/registro.csv.

No toca ninguna otra base ni ningún otro usuario del servidor PostgreSQL.
Opciones: --host 127.0.0.1  --puerto 5432  --superusuario postgres
"""

from __future__ import annotations

import argparse
import getpass
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import almacen  # noqa: E402
import basedatos  # noqa: E402

BASE = "escaner"
USUARIO = "escaner"


def main() -> int:
    ap = argparse.ArgumentParser(description="Crea la base de datos PostgreSQL del escáner.")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--puerto", type=int, default=5432)
    ap.add_argument("--superusuario", default="postgres")
    args = ap.parse_args()

    try:
        import psycopg2  # noqa: PLC0415
        from psycopg2 import sql  # noqa: PLC0415
    except ImportError:
        print("Falta psycopg2. Instálalo con:  python -m pip install -r requirements.txt")
        return 1

    print(f"PostgreSQL en {args.host}:{args.puerto}")
    clave_super = getpass.getpass(f"Contraseña del usuario «{args.superusuario}» de PostgreSQL (no se ve al escribir): ")
    try:
        con = psycopg2.connect(host=args.host, port=args.puerto, user=args.superusuario, password=clave_super,
                               dbname="postgres", connect_timeout=8)
    except psycopg2.OperationalError as e:
        print("No se pudo entrar:", str(e).strip().splitlines()[0])
        print("¿Está encendido el servicio de PostgreSQL? ¿La contraseña es la correcta?")
        return 1
    con.autocommit = True                              # CREATE DATABASE no puede ir dentro de una transacción
    clave_nueva = secrets.token_urlsafe(24)
    with con.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (USUARIO,))
        if cur.fetchone():
            cur.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(USUARIO), sql.Literal(clave_nueva)))
            print(f"El usuario «{USUARIO}» ya existía: se le ha puesto una contraseña nueva.")
        else:
            cur.execute(sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(USUARIO), sql.Literal(clave_nueva)))
            print(f"Usuario «{USUARIO}» creado.")
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (BASE,))
        if cur.fetchone():
            print(f"La base «{BASE}» ya existía: se usa tal cual.")
        else:
            cur.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0")
                        .format(sql.Identifier(BASE), sql.Identifier(USUARIO)))
            print(f"Base «{BASE}» creada.")
    con.close()

    cfg = almacen.leer_config()
    cfg["postgres"] = {"host": args.host, "puerto": args.puerto, "base": BASE, "usuario": USUARIO, "contrasena": clave_nueva}
    almacen.guardar_config(cfg)
    print("Conexión guardada en servidor/config.json.")

    r = basedatos.sincronizar()
    print("Tabla «registros»:", r["mensaje"], f"(total: {r['registros']})" if r.get("registros") is not None else "")
    if not r.get("ok"):
        print("Revisa que pg_hba.conf permita entrar desde 127.0.0.1 con contraseña (scram-sha-256).")
        return 1
    print("Listo. Reinicia el servidor del escáner para que lo use (detener.bat y luego iniciar_oculto.vbs).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
