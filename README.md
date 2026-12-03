# Eve Big Brother

Herramienta de **monitoreo pasivo** para emuladores Android. Vigila la lista de jugadores
de cada emulador por ADB, compara la imagen y el texto (OCR) y manda una captura a un
canal de Discord cuando algo cambia.

> **Modo solo lectura.** Este programa **no envia input al juego**: no hay taps, ni
> teclado, ni automatizacion de acciones. Solo observa la pantalla y notifica.
> La version anterior enviaba mensajes in-game con `adb shell input tap`; esa parte se
> elimino a proposito.

## Que hace

Por cada dispositivo definido en `devices.txt`:

1. Captura la pantalla con `adb exec-out screencap`.
2. Recorta la zona de la lista de jugadores.
3. Compara contra la captura anterior (OpenCV) y, en paralelo, lee el texto con OCR.
4. Si el texto cambio y no pertenece a una corporacion conocida, manda la captura a Discord.
5. Si la lista de naves cambio, manda la captura a Discord.

## Requisitos

- **Windows** con Python 3.10+
- **Tesseract-OCR 5.x** instalado y en el `PATH`
  ([instalador oficial](https://github.com/UB-Mannheim/tesseract/wiki))
- **Android Platform-Tools** (`adb.exe`) instalado y en el `PATH`
  ([descarga oficial](https://developer.android.com/studio/releases/platform-tools))
- Un emulador Android en modo **movil a 540x960** (las coordenadas de recorte asumen esa
  resolucion)

## Instalacion

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
```

## Configuracion

### 1. Webhook de Discord

Copia `.env.example` a `.env` y rellena la URL:

```ini
DISCORD_WEBHOOK=https://discord.com/api/webhooks/XXXX/YYYY
LOG_LEVEL=INFO
```

> `.env` esta en `.gitignore`. **Nunca** subas el webhook al repositorio.

### 2. Dispositivos

`devices.txt`, un dispositivo por linea con el formato `Nombre serial_adb`:

```
Jita 127.0.0.1:16384
Amarr 127.0.0.1:16386
```

El puerto ADB se ve con `adb devices`.

### 3. Corporaciones conocidas

`corporation_names.txt`, un ticker por linea. Si un ticker aparece en el texto OCR,
la alerta se ignora (se considera aliado/conocido):

```
CRB
PAND
REAS
```

## Uso

```powershell
python bigbrothereve.py
```

- **Start Monitoring**: arranca un hilo por dispositivo.
- **Stop Monitoring**: detiene los hilos y cierra la app de forma limpia.

Los logs van a consola y a `evebb.log` (rotativo, 2 MB x 3).

## Estructura

```
bigbrothereve.py         programa principal (monolito, en refactor)
devices.txt              emuladores y sus puertos ADB
corporation_names.txt    tickers conocidos
list.png / playerList.png  plantillas de referencia del estado "vacio"
icon.png / icon.ico      iconos de la app
pyproject.toml           dependencias y configuracion de ruff/pytest
```

## Limitaciones conocidas

- Las coordenadas de recorte estan fijas en el codigo (`728,43,956,212` y `774,502,956,537`),
  pensadas para 540x960. Si cambias de resolucion o la UI del juego cambia, hay que ajustarlas.
- Se compara el bloque de texto completo: un cambio de cualquier fila dispara la alerta.
- Sin limite de tasa en Discord: con muchos emuladores puedes recibir un `429`.

Estas limitaciones se abordan en las siguientes fases del refactor (motor de filas,
dashboard, captura sin disco, rate limiting).

## Aviso

Automatizar el juego puede violar sus terminos de servicio. Este proyecto se limita a
leer la pantalla, pero el riesgo de sancion existe y es responsabilidad del usuario.
