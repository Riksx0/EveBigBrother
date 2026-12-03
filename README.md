# Eve Big Brother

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
- Emulador en **960x540 landscape** (las coordenadas por defecto asumen ese framebuffer)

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
rows = 6                   # filas visibles dentro del panel
```

Para añadir más emuladores, duplica el bloque `[[device]]` con otro `serial`
(`adb devices` lo muestra). Para vigilar también el panel "Local", añade otro
`[[device.watch]]` (hay un ejemplo comentado en el fichero).

### 3. Filtro

`corporation_names.txt` contiene tokens que **no** generan alerta (tus aliados, NPCs
conocidos). Un token por línea. También acepta el formato antiguo con comas y comillas.

## Uso

```powershell
python -m evebb                 # dashboard
python -m evebb --headless      # solo log + alertas
python -m evebb --overlay       # marco flotante sobre el emulador
```

El dashboard muestra por dispositivo:

- preview en vivo con la zona vigilada marcada y un **borde que late**,
- filas detectadas por OCR,
- capturas, fps, errores y última alerta,
- log en vivo.

Log rotativo en `evebb.log` (2 MB x 3).

### Overlay (opcional)

Dibuja un marco que brilla sobre la zona analizada, encima de la ventana del emulador.
Requiere poner en `window_title` parte del título de esa ventana (por ejemplo
`"BlueStacks"`). La ventana es click-through: el juego sigue recibiendo el ratón.

## Calibrar la geometría

Si cambias de resolución o la UI del juego se mueve:

```powershell
python tools/collect_samples.py --device Jita --seconds 120
```

Guarda frames y recortes en `samples/Jita/`. Ajusta `x`, `y`, `pitch` y `rows` en
`config/settings.toml` mirando los recortes.

## Estructura

```
evebb/
  __main__.py    entrada, argumentos, logging
  config.py      carga de TOML y dataclasses
  capture.py     captura ADB sin disco
  vision.py      mascara de texto y firmas por fila
  ocr.py         tesserocr + pool + cache
  engine.py      hilos por dispositivo y deteccion
  notify.py      Discord con cooldown y rate limit
  ui.py          dashboard
  overlay.py     marco flotante (opcional)
config/settings.toml
corporation_names.txt
tools/collect_samples.py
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
