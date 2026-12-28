# CLAUDE.md — Escáner de documentos (registro de clientes)

Guía para Claude: qué es este proyecto, cómo se monta desde cero en un PC nuevo (incluida la base de datos),
cómo se trabaja en él y qué reglas no se pueden romper.

**Idioma:** responde siempre en **español**. La persona que lo usa no es programadora: explica las cosas de forma
sencilla, con los pasos que tiene que hacer ella, y los comandos en bloques `powershell`.

---

## 1. Qué es

Una app web para el **teléfono** de los representantes, servida por un **PC con Windows**:

1. El representante hace una foto de la **cédula dominicana** (modelo nuevo rosa/azul o modelo antiguo amarillo)
   o del **pasaporte** (de cualquier país), y otra foto de la **tarjeta SIM**.
2. El PC lee las fotos con el **OCR integrado de Windows** (`Windows.Media.Ocr`, vía PowerShell), más una lectura
   propia de la **MRZ** (las líneas `<<<` de los pasaportes) y del código de barras/ICCID de la SIM.
3. El representante revisa los datos («Revisar y enviar») y pulsa **«Enviar»**.
4. El PC crea **un PDF** (fotos + datos) y lo deja en la **carpeta de envío**, de donde lo recoge **un bot**
   (otro programa, fuera de este proyecto) que se lo lleva.
5. Además apunta una fila en el **registro** (`registro/registro.csv` + `registro.xlsx`), guarda una **copia del
   PDF** en `registro/pdf/` y copia la fila en **PostgreSQL** (base `escaner`).
6. El **panel del administrador** (`/admin`) permite ver, buscar y filtrar los registros, descargar los PDF,
   ver la actividad y cambiar los ajustes.

El teléfono **no se queda con nada**: al enviar o descartar se borran datos, fotos y vista previa.

## 2. Estructura

```
iniciar.bat            Arranca el servidor en una ventana (para probar).
iniciar_siempre.bat    Bucle: arranca servidor\app.py y lo rearranca si se cae (log en registro\servidor.log).
iniciar_oculto.vbs     Lanza iniciar_siempre.bat sin ventana (se pone en la carpeta Inicio de Windows).
detener.bat            Para el bucle y el servidor.
requirements.txt       Dependencias de Python.
servidor\
  app.py               FastAPI: API de la app, sirve web\, arranca los dos servidores (HTTPS 8443 y HTTP 8080).
  admin.py             API del panel (/api/admin/...): sesión, registros, PDF, actividad, ajustes.
  almacen.py           Config, fichas temporales, guardar (PDF + registro + copia), Excel.
  basedatos.py         Copia del CSV en PostgreSQL (tabla «registros», se crea sola).
  crear_base.py        Crea el usuario y la base «escaner» en PostgreSQL y guarda la conexión.
  lector.py            Lee documentos (usa documentos.py, mrz.py, mrz_imagen.py, pasaporte_contenido.py…).
  sim.py               Lee la tarjeta SIM.          pdf.py   Hace el PDF (pymupdf).
  ocr.py + ocr_servicio.ps1 / ocr.ps1   OCR de Windows (varios procesos PowerShell abiertos).
  aprendizaje.py       Aprende de cada envío revisado (dónde va cada dato, qué palabras lee mal). Nunca inventa datos.
  certificado.py       Crea el certificado HTTPS propio con el OpenSSL de Git para Windows.
  red.py               Sabe si una petición viene de este PC, de la red local o de internet (Tailscale).
  config.ejemplo.json  Cómo es config.json (el de verdad NO está en git).
web\
  index.html app.js estilos.css sw.js manifest.webmanifest   App del teléfono (PWA, sin compilar nada).
  admin.html admin.js admin.css                               Panel del administrador.
pruebas\
  panel_prueba.py      Servidor del panel con 48 registros INVENTADOS (puerto 8091).
  simulador.py         Inventa cédulas/pasaportes, los «fotografía» como un móvil y mide aciertos.
  probar_*.py          Pruebas sueltas del lector, la MRZ, la SIM, el guardado y el Excel de clientes.
```

Lo que **no** está en git (lo crea el programa o es privado): `servidor/config.json`, `servidor/certificado/`,
`registro/` (datos de clientes), los QR `*.png`. Ver `.gitignore`.

---

## 3. Montarlo en un PC nuevo (paso a paso)

### 3.1 Requisitos
- **Windows 10/11** con el idioma **español** instalado (el OCR usa `es-ES`; si falta, Configuración → Hora e
  idioma → Idioma → Agregar *Español (España)*; con eso viene el OCR). También usa `en-US`.
- **Python 3.13** (marcar «Add python.exe to PATH» al instalar).
- **Git para Windows** (además de git, trae el `openssl.exe` con el que se crea el certificado HTTPS).
- **PostgreSQL 18** (opcional pero recomendado; si no está, todo funciona solo con el CSV/Excel).
- **Tailscale** (opcional, para que la app se use desde fuera de la oficina).

### 3.2 Código y dependencias
```powershell
git clone <url del repositorio> "Proyecto de escaneo"
cd "Proyecto de escaneo"
python -m pip install -r requirements.txt
```

### 3.3 Primer arranque
```powershell
.\iniciar.bat
```
Al arrancar por primera vez se crean solos `servidor\config.json` (clave de 6 dígitos de la app, contraseña
cifrada del panel) y `servidor\certificado\` (HTTPS para las IP del PC). Luego:
1. Abrir `http://localhost:8080/admin` en el PC. Contraseña inicial del panel: **`123456789/admin`**.
   **Pedir a la persona que la cambie** en Ajustes → Seguridad del panel (se guarda cifrada, PBKDF2).
2. En Ajustes → «Dónde se guardan los envíos», elegir la **carpeta de donde el bot recoge los PDF**.
3. En el teléfono (misma red): `https://<IP del PC>:8443`. El aviso «la conexión no es privada» es normal
   (certificado propio): Configuración avanzada → Continuar.

**Cortafuegos** (para que el teléfono llegue al PC). Es un cambio del sistema: **dale el comando a la persona,
no lo ejecutes tú**. Se ejecuta en PowerShell *como administrador*:
```powershell
New-NetFirewallRule -DisplayName "Escaner de documentos" -Direction Inbound -Protocol TCP -LocalPort 8443 -Action Allow
```

### 3.4 Base de datos PostgreSQL
El CSV es la **fuente de verdad**; PostgreSQL es una copia (si la base está apagada no se pierde nada: se copia
en el siguiente envío o al arrancar). La tabla `registros` y sus índices **se crean solos** (`basedatos.TABLA`).
Solo hay que crear el usuario y la base, **con el script**:

```powershell
python servidor\crear_base.py
```

- Pide la contraseña del superusuario **`postgres`**. **La escribe la persona en su terminal. Tú nunca la pides,
  ni la escribes, ni la guardas, ni la pones en un comando.** Si no la recuerda, explícale cómo restablecerla,
  pero no lo hagas tú (ver reglas, §6).
- Crea el rol `escaner` (LOGIN, contraseña larga al azar) y la base `escaner` (dueña `escaner`, UTF8).
  Si ya existen no borra nada: solo le pone al rol una contraseña nueva.
- Escribe la conexión en `servidor\config.json` → `"postgres": {host, puerto, base, usuario, contrasena}`.
- Crea la tabla y copia todo el CSV. Debe terminar con «Listo».
- `pg_hba.conf` debe permitir `host all all 127.0.0.1/32 scram-sha-256` (es lo normal en una instalación nueva).

Comprobarlo: panel → Ajustes → «Base de datos PostgreSQL» (dice «Conectada» y el número de registros), o el
botón «Copiar ahora». En el mismo servidor PostgreSQL puede haber **otras bases de otras aplicaciones: no las toques**.

Equivalente manual (solo si el script no se puede usar; la contraseña la elige y escribe la persona):
```sql
CREATE ROLE escaner WITH LOGIN PASSWORD '<contraseña larga>';
CREATE DATABASE escaner OWNER escaner ENCODING 'UTF8' TEMPLATE template0;
```
y añadir el bloque `"postgres"` a `servidor\config.json` como en `config.ejemplo.json`.

### 3.5 Que arranque solo al encender el PC
Poner un acceso directo a `iniciar_oculto.vbs` en la carpeta Inicio (`shell:startup`). La carpeta Inicio está en
`%APPDATA%`: hazlo con la terminal de la persona (`run_in_terminal`), no con tus herramientas de archivos.
También conviene que el PC no se suspenda (Opciones de energía), **preguntando antes** (es un ajuste del sistema).
`detener.bat` lo para; `iniciar_oculto.vbs` lo vuelve a lanzar.

### 3.6 Acceso desde internet (Tailscale Funnel, opcional)
Con Tailscale instalado y la sesión iniciada:
```powershell
& "C:\Program Files\Tailscale\tailscale.exe" funnel --bg http://127.0.0.1:8080
& "C:\Program Files\Tailscale\tailscale.exe" funnel status
```
Para cerrarlo: `... funnel --https=443 off`. Desde internet la app no pide clave (se puede activar en el panel)
y el **panel del administrador está bloqueado** salvo que se active «Entrar al panel desde internet».
`red.origen()` distingue «este PC» / «red local» / «internet» por las cabeceras `X-Forwarded-For` del túnel.

---

## 4. Cómo trabajar en el proyecto

- **Servidor real**: lo lanza el bucle oculto de `iniciar_siempre.bat`. Para aplicar cambios de Python, mata el
  proceso `python servidor\app.py` (el bucle lo rearranca en 5 s) y comprueba `http://127.0.0.1:8080/` y `/admin`.
  Cambios de `web\` no necesitan reinicio. **Para solo los procesos que tú arrancaste**; en este PC puede haber
  otros `python` (p. ej. un `servidor.py` en el puerto 3000) que no son de este proyecto.
- **Probar el panel**: `python pruebas\panel_prueba.py` → `http://127.0.0.1:8091/admin` con datos inventados.
  Comprueba siempre en un navegador (escritorio y 375 px de ancho, modo claro y oscuro, estados de carga, vacío
  y error). Al terminar, para el servidor de prueba y borra `%TEMP%\escaner_panel_prueba`.
- **Probar el lector**: `python pruebas\simulador.py` (documentos inventados) y `pruebas\probar_mrz.py`.
- **Caché del teléfono**: al cambiar `web\index.html`, `app.js` o `estilos.css`, sube la versión `CACHE` en
  `web\sw.js` (`escaner-vNN`). Al cambiar `admin.css`/`admin.js`, sube el `?v=NN` de sus enlaces en `admin.html`.
- Comprobación rápida de Python: `python -m pyflakes servidor pruebas`.
- Estilo: código y comentarios en español, nombres en español (`guardar`, `leer_config`, `registros`…).
  Panel: HTML semántico, accesible con teclado, `aria-*`, sin librerías externas.

## 5. Datos y privacidad (lo que hay que saber)

- Al **«Enviar»** van a la carpeta de envío **solo el PDF**. Fotos y datos temporales se borran del PC
  (`almacen.descartar`); las fichas no enviadas se borran a las `horas_fotos` horas.
- En `registro\` (solo este PC): `registro.csv` (fuente de verdad), `registro.xlsx`, `clientes.xlsx` (solo los clientes con nombre, número de cédula/pasaporte y SIM bien leídos; se rehace del CSV en cada envío y al arrancar), `pdf\` (copias de los PDF
  para el panel; **se acumulan**, no se borran solas), `aprendizaje\`, `actividad.log`, `servidor.log`.
- El panel identifica registros **por número de fila** en el cuerpo de un POST; **nunca** pone rutas, nombres ni
  términos de búsqueda en la URL.
- Contraseña del panel: solo el hash PBKDF2 (`admin_sal`, `admin_hash`) en `config.json`. Sesión en cookie
  httponly, 30 min, bloqueo tras 5 fallos.

## 6. Reglas que no se pueden romper

1. **Nunca subir a git** `servidor/config.json`, `servidor/certificado/`, `registro/`, QR, fotos, PDF, CSV o
   Excel. Antes de cada commit revisa `git status` y el diff: ni nombres, ni números de cédula/pasaporte,
   ni IP, ni la dirección de Tailscale, ni contraseñas. Los ejemplos en código y documentación, siempre inventados.
2. **Pruebas solo con datos inventados**, en carpetas temporales. Nunca crear registros de prueba en la carpeta
   de envío real ni en `registro\` real; nunca pulsar «Enviar» en pruebas con el navegador.
3. **Nunca borrar nada** de la carpeta de envío ni de `registro\`. Las fotos reales de clientes no se copian al
   proyecto.
4. **Contraseñas**: no conoces la del superusuario `postgres` ni la pides; no la escribes tú. No abras acceso sin
   contraseña en `pg_hba.conf` (`trust`) sin que la persona lo autorice expresamente. No muestres la contraseña
   del usuario `escaner` (vive solo en `config.json`).
5. **Cambios del sistema** (cortafuegos, energía, servicios, carpeta Inicio): pide permiso o da el comando para
   que lo ejecute la persona.
6. No leer archivos de claves o secretos que haya por el PC (p. ej. en Descargas) aunque parezcan relacionados.
7. Antes de publicar algo fuera del PC (GitHub, artefactos, mensajes), pregunta.
