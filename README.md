# Registro de clientes (documento + tarjeta SIM → PDF)

App web para el móvil: foto de la **cédula o el pasaporte** del cliente, luego foto de su **tarjeta SIM**,
y el PC lo lee todo con el **OCR integrado de Windows** (el mismo método que el sistema Jackson) y guarda un
**PDF** con la foto del documento y todos los datos, más un registro en **Excel y CSV**.

## Cómo arrancarlo

1. Doble clic en **`iniciar.bat`** y deja la ventana abierta. Muestra:
   - la dirección para el móvil (`https://<IP del PC>:8443`),
   - la **clave de acceso** de 6 dígitos,
   - un **código QR**: escanéalo con el móvil y entra directo con la clave puesta.
2. En el móvil saldrá «la conexión no es privada»: es normal (el certificado lo crea este PC).
   Toca *Configuración avanzada → Continuar*.
3. La primera vez, entra en **Ajustes** (rueda dentada) y elige la carpeta donde guardar.

> **Cortafuegos:** si el móvil no llega al PC, en PowerShell **como administrador**:
> `New-NetFirewallRule -DisplayName "Escaner de documentos" -Direction Inbound -Protocol TCP -LocalPort 8443 -Action Allow`

## Cómo se usa

1. Elige **Cédula** o **Pasaporte**.
2. **Paso 1 – documento.** Colócalo dentro del marco. La cámara guía en vivo:
   - cada borde del marco se pone **verde** cuando el borde del documento está en su sitio (amarillo = se ve pequeño);
   - mensajes: «Acerca más el teléfono», «Ajusta el borde izquierdo al marco», «Hay un reflejo…», «Enfocando…»,
     «No logra enfocar: aleja un poco el teléfono»;
   - el marco es algo más pequeño que la pantalla a propósito: con el documento demasiado cerca (menos de
     ~15 cm) el teléfono no puede enfocar, y la foto sale borrosa aunque en pantalla parezca bien;
   - la nitidez se mide a resolución real sobre el texto del documento, no sobre la vista previa;
   - en la **posición perfecta** todo el marco se pone verde con un ✓, el teléfono vibra y, con *Auto*,
     el anillo del disparador se llena y la foto se hace sola;
   - al disparar se toma una ráfaga y se queda la foto más nítida. Si aun así sale borrosa, **no se envía**:
     la app avisa y se sigue en la cámara. Si un teléfono no logra enfocar, el botón de la galería permite
     usar la cámara normal del teléfono.
3. Revisa los datos (amarillo = dudoso, rojo = no se leyó; todo se puede corregir) → **Siguiente: la SIM**.
   El reverso de la cédula es opcional. Las fechas se escriben con números (las barras salen solas) y debajo
   se lee la fecha en palabras. **Sexo** (M/F), **tipo de sangre** y **estado civil** se eligen de una lista con buscador.
4. **Paso 2 – SIM.** Foto del carné de la SIM. El móvil intenta leer el código de barras en vivo (chip «Código»).
   Se leen **ICCID** (comprobado con su dígito verificador), **PIN** y **PUK**.
5. **Revisar y enviar.** Se ven todos los datos y el PDF tal como quedará; «Corregir» vuelve atrás y
   «Enviar» manda el PDF a la dirección de envío (la carpeta que se pone en el PC, en Ajustes).

La lectura tarda 1–2 s: el OCR de Windows queda abierto en varios procesos (`ocr_servicio.ps1`) que se reparten
las lecturas. Si la foto es de una **pantalla** (monitor u otro teléfono), se detecta por el moiré de colores y
se lee con un gris que lo anula; aun así, lo mejor es fotografiar el documento de verdad.

## Qué se guarda

```
<dirección de envío>\
  2026-12-18_082828_Cedula_nueva_PEREZ_JUAN_001-1234567-8.pdf   ← solo el PDF: fotos + datos
<proyecto>\registro\
  registro.xlsx / registro.csv   ← una fila por cliente (solo en este PC)
  clientes.xlsx                  ← solo nombre, cédula/pasaporte y SIM de los que se leyeron bien
```

El teléfono no se queda con nada: al enviar (o descartar) se borran de la pantalla los datos, las fotos y la
vista previa, y las fotos temporales del PC. Los teléfonos no ven los registros anteriores ni pueden abrir
PDFs enviados; eso solo se hace en el PC («Últimos registros»). Las fotos se hacen con la cámara de la app y no
van a la galería; si se usa el botón de galería, esa foto sí sigue en el teléfono.
## Probar desde fuera (Tailscale Funnel)

Para que otras personas lo prueben desde cualquier red, la app se publica con Tailscale Funnel en
la dirección `https://<nombre-del-pc>.<tu-red>.ts.net` que da Tailscale (QR: `codigo_qr_internet.png`). Hace falta que el servidor
(`iniciar.bat`) y la aplicación de Tailscale estén abiertos. No pide clave (en `servidor\config.json`,
`"pedir_clave": true` la vuelve a pedir) y cada persona tiene un tope de 60 fotos cada 10 minutos.
La primera vez que alguien entra ve una guía corta de 5 pantallas; se vuelve a ver con el botón «?».
Quien entra por ahí cuenta siempre como teléfono:
no ve registros ni PDFs y no puede cambiar la dirección de envío. Para cerrarlo:

```powershell
& "C:\Program Files\Tailscale\tailscale.exe" funnel --https=443 off
```
## Pruebas

```powershell
python pruebas\probar_carpeta.py "C:\ruta\con\fotos"                         # lector de documentos
python pruebas\probar_mrz.py                                                  # MRZ (ejemplos ICAO)
python pruebas\probar_sim.py "C:\ruta\foto_sim.jpg"                           # lector de SIM
python pruebas\probar_guardado.py <foto documento> <foto SIM> <carpeta de prueba>   # PDF + Excel
python pruebas\probar_clientes.py                                             # Excel de clientes
python pruebas\simulador.py [carpeta de salida] [--rapido] [--tipos=cedula_nueva,pasaporte]
```

`simulador.py` inventa cédulas (modelo nuevo y antiguo, con número válido), reversos y pasaportes (MRZ válida),
los «fotografía» como un móvil (mano, fondo, inclinación, poca luz, reflejo, desenfoque, movimiento, distintas
resoluciones, fotos de una pantalla con su moiré) y mide los aciertos campo por campo. También dice qué fotos no enviaría la app por borrosas.

## Archivos

- `servidor\` — Python (FastAPI). `lector.py` lee documentos; `sim.py` lee la SIM; `pdf.py` hace el PDF;
  `ocr_servicio.ps1` es el OCR de Windows (abierto, varios a la vez; `ocr.ps1` de respaldo); `mrz_imagen.py` lee la MRZ (el OCR de Windows ignora los `<<<`);
  `almacen.py` guarda; `config.json` tiene la carpeta y la clave (bórrala para generar otra).
- `web\` — la app del móvil (HTML/CSS/JS, sin instalar nada).
