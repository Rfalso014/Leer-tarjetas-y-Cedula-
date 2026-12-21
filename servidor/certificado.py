"""Certificado HTTPS propio para la red local (el navegador del móvil solo deja usar
la cámara en páginas HTTPS). Se crea con el OpenSSL que trae Git para Windows y se
rehace si cambian las IP del PC."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

CARPETA = Path(__file__).resolve().parent / "certificado"
CERT = CARPETA / "cert.pem"
LLAVE = CARPETA / "llave.pem"
INFO = CARPETA / "info.json"

OPENSSL = [
    r"C:\Program Files\Git\usr\bin\openssl.exe",
    r"C:\Program Files\Git\mingw64\bin\openssl.exe",
]


def _openssl() -> str:
    for ruta in OPENSSL:
        if Path(ruta).exists():
            return ruta
    encontrado = shutil.which("openssl")
    if encontrado:
        return encontrado
    raise RuntimeError("No encuentro OpenSSL (viene con Git para Windows). Instala Git o pon openssl en el PATH.")


def asegurar(ips: list[str]) -> tuple[Path, Path]:
    CARPETA.mkdir(exist_ok=True)
    nombres = sorted(set(ips) | {"127.0.0.1"})
    if CERT.exists() and LLAVE.exists() and INFO.exists():
        try:
            if json.loads(INFO.read_text(encoding="utf-8")).get("ips") == nombres:
                return CERT, LLAVE
        except ValueError:
            pass
    san = ",".join([f"IP:{ip}" for ip in nombres] + ["DNS:localhost"])
    # configuración mínima propia (la variable OPENSSL_CONF del sistema puede apuntar a otro programa)
    conf = CARPETA / "openssl.cnf"
    conf.write_text("[req]\ndistinguished_name = dn\nprompt = no\n[dn]\nCN = Escaner\n", encoding="utf-8")
    entorno = dict(os.environ, MSYS2_ARG_CONV_EXCL="*", MSYS_NO_PATHCONV="1",  # que Git no toque "/CN=…"
                   OPENSSL_CONF=str(conf))
    hecho = subprocess.run(
        [_openssl(), "req", "-x509", "-config", str(conf), "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "800",
         "-keyout", str(LLAVE), "-out", str(CERT), "-subj", "/CN=Escaner de documentos (red local)",
         "-addext", f"subjectAltName={san}", "-addext", "basicConstraints=critical,CA:FALSE",
         "-addext", "extendedKeyUsage=serverAuth", "-addext", "keyUsage=digitalSignature,keyEncipherment"],
        capture_output=True, env=entorno, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if hecho.returncode != 0:
        raise RuntimeError("No se pudo crear el certificado HTTPS: " + hecho.stderr.decode(errors="ignore")[:300])
    INFO.write_text(json.dumps({"ips": nombres}), encoding="utf-8")
    return CERT, LLAVE
