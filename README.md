# EveBigBrother

Vigilancia pasiva de emuladores Android: lee la pantalla por ADB, detecta cambios en
listas del juego y avisa a Discord con una captura.

> **Modo solo lectura.** No envía input al juego: no hay taps, ni teclado, ni
> automatización. Solo observa y notifica. La versión antigua enviaba mensajes in-game
> con `adb shell input tap`; esa parte se eliminó a propósito.

## Cómo funciona

```
emulador --ADB--> PNG --cv2--> recorte de la zona vigilada
                                   |
                            firma por fila (mascara de texto)
                                   |
                     ¿cambió? --no--> dormir (backoff)
                                   |
                                  sí
                                   |
                     OCR solo de las filas cambiadas (cache)
                                   |
                     ¿entraron/salieron nombres? --> Discord
```

Puntos clave del diseño:

- **Una captura por ciclo**, reutilizada para todas las zonas del dispositivo.
- **Motor de filas**: cada zona es una rejilla (y, pitch, filas). Se compara fila a fila,
  así se sabe *qué* cambió, no solo *que* algo cambió.
- **Máscara de texto**: se aísla el texto por saturación/brillo, de modo que los iconos de
  nave no ensucian la comparación ni el OCR.
- **OCR con caché**: cada fila se identifica por un hash de su firma. Si no cambió, no se
  llama a Tesseract. En reposo el coste de OCR es cero.
- **Tesseract in-process** (`tesserocr`), no un proceso por llamada.
- **Backoff adaptativo**: sondea rápido cuando hay movimiento y baja a 2 s cuando no.

Medido en un emulador 960x540: **~2.9 % de un core** y ~1.3 capturas/s.

## Requisitos

- Python **3.11+**
- **Android Platform-Tools** (`adb`) en el `PATH`, o `adb.exe` en la raíz del proyecto
- Emulador con depuración ADB activada. La resolución se lee de la propia captura: no hay
  que escribirla. Las coordenadas de ejemplo asumen un framebuffer 960x540, porque se
  midieron ahí.

Tesseract ya no se instala por separado: lo aporta la dependencia `tesserocr`. Solo hay que
descargar el modelo de idioma:

```powershell
mkdir tessdata
Invoke-WebRequest -Uri "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/eng.traineddata" -OutFile "tessdata\eng.traineddata"
```

## Instalación

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
```

## Configuración

### 1. Webhook

Copia `.env.example` a `.env`:

```ini
DISCORD_WEBHOOK=https://discord.com/api/webhooks/XXXX/YYYY
```

`.env` está en `.gitignore`. **Nunca** lo subas.

### 2. Dispositivos y zonas — `config/settings.toml`

La app rellena este fichero automáticamente al calibrar. Solo hace falta editarlo a mano si
quieres afinar algo o preparar una configuración antes de abrir el programa:

```toml
[[device]]
name = "Jita"
serial = "127.0.0.1:5585"
window_title = ""          # solo para el overlay

[[device.watch]]
name = "naves"
x = [794, 916]             # columnas del texto (sin iconos ni distancias)
y = 53                     # y del texto de la primera fila
pitch = 52.0               # alto de fila
rows = 6                   # huecos vigilados dentro del panel
```

Para añadir más emuladores, duplica el bloque `[[device]]` con otro `serial`
(`adb devices` lo muestra). Para vigilar también el panel "Local", añade otro
`[[device.watch]]` (hay un ejemplo comentado en el fichero).

### 3. Filtro

`corporation_names.txt` contiene tokens que **no** generan alerta (tus aliados, NPCs
conocidos). Un token por línea. También acepta el formato antiguo con comas y comillas.

## Uso

### App de escritorio

```powershell
python -m evebb
```

1. La pantalla de inicio **busca emuladores** por ADB y los añade sola. También puedes
   añadir uno a mano con su serial (`adb devices`).
2. Pulsa **Calibrar** en cada emulador: verás su pantalla y solo tienes que **dibujar un
   recuadro** sobre la lista de nombres (incluidos los huecos vacíos). El programa deduce
   solo el paso de fila, recorta los iconos y las distancias, y muestra las filas que va a
   vigilar. También puedes **copiar la zona** de otro emulador ya calibrado.
3. Pega tu **webhook de Discord** y pulsa **Probar** si quieres comprobarlo.
4. **START CAMERAS**.

La pantalla en vivo muestra por dispositivo:

- preview en vivo con la zona vigilada marcada y un **borde que late**,
- filas detectadas por OCR,
- capturas, fps, errores y última alerta,
- log en vivo.

**Detener cámaras** vuelve a la pantalla de configuración sin cerrar el programa, para
poder recalibrar o añadir otro emulador.

### Sin interfaz

```powershell
python -m evebb --headless      # solo log + alertas
python -m evebb --overlay       # marco flotante sobre el emulador
```

Log rotativo en `evebb.log` (2 MB x 3).

### Ejecutable distribuible

```powershell
pyinstaller EveBigBrother.spec
```

Genera `dist/EveBigBrother/EveBigBrother.exe` (onedir). Los datos de usuario
(configuración y filtro) se guardan en `%APPDATA%\EveBigBrother`; no hace falta Python ni
`adb` aparte: el ejecutable lleva lo necesario.

### Actualizaciones automáticas

Al arrancar, el `.exe` consulta la última release de GitHub. Si hay una versión más nueva
muestra un aviso con las notas y un único botón **Actualizar**:

1. descarga el `.zip` de la release,
2. la app se cierra,
3. un script reemplaza los archivos y
4. vuelve a abrirse ya en la versión nueva.

No hay que borrar nada ni volver a instalar. La configuración, el webhook y los emuladores
calibrados se conservan porque viven en `%APPDATA%\EveBigBrother`.

> Instala la app en una carpeta donde puedas escribir (por ejemplo
> `C:\Users\tu_usuario\EveBigBrother`). En `Archivos de programa` Windows bloquea el
> reemplazo y la actualización no podrá aplicarse.

#### Publicar una actualización (mantenedor)

1. Sube `__version__` en `evebb/__init__.py` y la versión de `pyproject.toml`.
2. Compila con `pyinstaller EveBigBrother.spec`.
3. Comprime **el contenido** de `dist/EveBigBrother` (el `.exe` y `_internal/`) en un zip
   llamado por ejemplo `EveBigBrother-win64.zip`.
4. Crea una release en GitHub con tag `vX.Y.Z` (por ejemplo `v3.2.0`) y adjunta ese zip.
   El tag es la versión que verán los usuarios.

La app elige el primer `.zip` cuyo nombre contenga `EveBigBrother`. Para probar sin publicar
nada puedes apuntar a un manifiesto propio:

```powershell
$env:EVEBB_UPDATE_URL = "https://tu-servidor/manifest.json"
```

```json
{"version": "9.9.9", "url": "https://tu-servidor/EveBigBrother.zip", "notes": "prueba"}
```

### Overlay (opcional)

Dibuja un marco que brilla sobre la zona analizada, encima de la ventana del emulador.
Requiere poner en `window_title` parte del título de esa ventana (por ejemplo
`"BlueStacks"`). La ventana es click-through: el juego sigue recibiendo el ratón.

## Calibrar la geometría

Desde la app: **Calibrar** → dibuja un recuadro sobre la lista de nombres. El programa
detecta las bandas de texto, calcula el paso de fila, descarta cabeceras y filas a medias,
recorta los iconos y las distancias, y te muestra el resultado antes de guardar. No hay que
teclear resolución ni coordenadas.

Si cambias de resolución o la UI del juego se mueve, vuelve a calibrar. Para depurar a mano
puedes grabar muestras con:

```powershell
python tools/collect_samples.py --device Jita --seconds 120
```

Guarda frames y recortes en `samples/Jita/`.

## Estructura

```
evebb/
  __main__.py    entrada, argumentos, logging
  app.py         controlador GUI: arrancar/parar camaras
  setup.py       pantalla de inicio, añadir emuladores y calibracion
  updatedialog.py  aviso y aplicacion de actualizaciones
  updater.py     comprobacion, descarga y reemplazo del .exe
  config.py      carga/guardado de TOML y dataclasses
  devices.py     descubrimiento ADB y captura de un frame
  probe.py       autodeteccion de la rejilla al dibujar la zona
  paths.py       rutas en desarrollo y en el .exe
  envfile.py     lectura/escritura del webhook en .env
  theme.py       paleta y botones compartidos
  capture.py     captura ADB sin disco
  vision.py      mascara de texto y firmas por fila
  ocr.py         tesserocr + pool + cache
  engine.py      hilos por dispositivo y deteccion
  notify.py      Discord con cooldown y rate limit
  ui.py          pantalla en vivo
  overlay.py     marco flotante (opcional)
config/settings.toml
corporation_names.txt
EveBigBrother.spec
tools/
tests/
```

## Migración desde la versión 2.x

- `devices.txt` desaparece: los dispositivos viven en `config/settings.toml`.
- `discord_webhook.txt` desaparece: el webhook va en `.env`.
- Ya no se envían mensajes al juego.
- Las coordenadas de `bigbrothereve.py` se sustituyen por zonas configurables.

`bigbrothereve.py` sigue existiendo como lanzador compatible.

## Problemas conocidos

- El comando `screencap` del emulador tarda ~180 ms: eso limita a ~5 capturas/s por
  dispositivo. Es del emulador, no del programa.
- Si el panel se agranda en el juego, sube `rows` en la configuración; si no, las filas
  nuevas no se leen.
- OCR sobre fuentes muy estilizadas puede confundir caracteres (`[STCA]Chonk` →
  `ISTCAIChoank`). Para nombres concretos, añádelos a `corporation_names.txt`.

## Aviso

Automatizar un juego puede violar sus términos de servicio. Este proyecto solo lee la
pantalla, pero el riesgo existe y es responsabilidad del usuario.
