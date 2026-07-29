# kick-clipper

Saca clips candidatos de VODs de Kick, sin formato ni edicion — vos
lo terminas en tu editor. Corre 100% local.

## Por que no usa tus API keys de Kick

La API oficial (`api.kick.com/public/v1`) da canales/streams/categorias/
moderacion, pero **no expone listado ni descarga de VODs**. Para eso
esta herramienta usa `yt-dlp` (scrapea la pagina publica de videos),
no hace falta ninguna key. Si el dia de mañana Kick suma VODs a su
API oficial, se puede migrar `vods.py` sin tocar el resto.

Tampoco usa el chat: no hay historial de chat por API, solo webhooks
en vivo. La deteccion es 100% audio + transcripcion sobre el VOD.

## Requisitos

- Python 3.10+
- ffmpeg instalado y en el PATH
- ~2-4GB libres para el modelo de whisper (segun tamaño elegido)

## Instalacion

```bash
cd kick_clipper
python -m venv venv
source venv/bin/activate      # en Windows: venv\Scripts\activate
pip install -r requirements.txt
```

## Uso

### 1. Listar VODs de un canal

```bash
python -m kick_clipper list nombre_del_canal
```

Te tira algo asi:

```
[0] Titulo del stream (2h15m0s)
[1] Otro stream (3h40m0s)
```

### 2. Procesar los VODs que elijas

```bash
python -m kick_clipper process nombre_del_canal --vods 0,2 --clip-count 10
```

Esto por cada VOD:
1. Lo descarga (`output/vod_N/vod.mp4`)
2. Saca el audio
3. Detecta picos de energia (gritos, risas, hype)
4. Transcribe con whisper y busca palabras de hype / exclamaciones
5. Combina ambas señales, arma ventanas de clip y saca las top N
6. Extrae los clips con `ffmpeg -c copy` (sin recodificar, rapido,
   sin perdida de calidad) a `output/vod_N/clips/clip_00.mp4`, etc.

También deja `output/vod_N/candidates.json` con start/end/score/texto
de cada clip, por si queres revisar antes de editar.

### Parametros utiles

| Flag | Default | Que hace |
|---|---|---|
| `--clip-count` | 8 | Cuantos clips por VOD |
| `--min-len` / `--max-len` | 20 / 90 | Duracion del clip en segundos |
| `--model` | small | Modelo whisper: tiny/base/small/medium (mas grande = mas preciso y mas lento) |
| `--out` | output | Carpeta de salida |

## Notas / limitaciones

- `-c copy` en la extraccion ajusta el inicio al keyframe mas cercano,
  puede arrancar 0-2s antes/despues de lo pedido. Si te molesta,
  cambiar `extract.py` para recodificar (`-c:v libx264`), pero tarda
  mas.
- La deteccion es heuristica (picos de volumen + palabras de hype en
  español). Va a tener falsos positivos/negativos, es un punto de
  partida para no mirar el VOD entero, no un editor automatico.
- Si yt-dlp deja de soportar Kick por un cambio del sitio, hay que
  actualizar yt-dlp (`pip install -U yt-dlp`) — suele arreglarse
  rapido porque lo mantiene la comunidad.
