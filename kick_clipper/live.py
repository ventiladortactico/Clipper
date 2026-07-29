"""
Monitoreo de canales en vivo en Kick + captura en tiempo real.

Flujo:
  1. Polling cada N segundos para detectar si el canal esta en vivo
  2. Cuando detecta live, captura el stream con ffmpeg en segmentos
  3. Procesa audio de cada segmento en busca de highlights
  4. Extrae clips cuando detecta momentos "clipeables"

Requiere: ffmpeg en PATH, curl_cffi, numpy, soundfile
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from curl_cffi import requests


def check_live(channel: str) -> dict:
    """
    Checkea si un canal esta en vivo usando la API interna de Kick.
    Retorna dict con info del stream o None si no esta live.
    """
    url = f"https://kick.com/api/v2/channels/{channel}"
    try:
        resp = requests.get(url, impersonate="chrome", timeout=10)
        resp.raise_for_status()
        data = resp.json()
        livestream = data.get("livestream")
        if not livestream:
            return None
        if not livestream.get("is_live"):
            return None
        return {
            "is_live": True,
            "title": livestream.get("session_title", ""),
            "url": f"https://kick.com/{channel}",
            "viewer_count": livestream.get("viewer_count", 0),
            "started_at": livestream.get("start_time", ""),
            "thumbnail": livestream.get("thumbnail", ""),
        }
    except Exception:
        return None


def _get_stream_hls_url(channel: str) -> str | None:
    """
    Obtiene la URL HLS del stream en vivo para un canal.
    Usa yt-dlp para extraer la URL del stream.
    """
    try:
        result = subprocess.run(
            ["yt-dlp", "-g", "--no-warnings",
             f"https://kick.com/{channel}"],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip().split("\n")[0]
    except Exception:
        pass
    return None


class LiveCapture:
    """
    Captura y procesa un stream en vivo de Kick en tiempo real.
    """

    def __init__(self, channel: str, output_dir: Path,
                 on_clip=None, on_log=None,
                 poll_interval: int = 30,
                 segment_duration: int = 120,
                 clip_count: int = 5,
                 max_clips: int = 0,
                 min_len: float = 15,
                 max_len: float = 60,
                 model: str = "tiny",
                 language: str = "es"):
        self.channel = channel
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.on_clip = on_clip or (lambda clip: None)
        self.on_log = on_log or (lambda msg: None)
        self.poll_interval = poll_interval
        self.segment_duration = segment_duration
        self.clip_count = clip_count
        self.max_clips = max_clips
        self.min_len = min_len
        self.max_len = max_len
        self.model = model
        self.language = language

        self._running = False
        self._thread = None
        self._capture_process = None
        self._total_clips = 0
        self._stats = {
            "status": "idle",
            "segments": 0,
            "clips": 0,
            "total_clips": 0,
            "started_at": None,
            "viewer_count": 0,
        }

    @property
    def stats(self):
        return dict(self._stats)

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._capture_process:
            try:
                self._capture_process.terminate()
            except Exception:
                pass
        self._stats["status"] = "stopped"

    def _log(self, msg):
        ts = time.strftime("%H:%M:%S")
        full = f"{ts} {msg}"
        self.on_log(full)

    def _run_loop(self):
        self._log(f"Monitoreando {self.channel} cada {self.poll_interval}s...")
        self._stats["status"] = "monitoring"

        while self._running:
            info = check_live(self.channel)
            if info:
                self._log(f"LIVE detectado! ({info['viewer_count']} viewers)")
                self._stats["viewer_count"] = info["viewer_count"]
                self._stats["started_at"] = info["started_at"]
                self._stats["status"] = "live"
                self._capture_live(info)
                if self._running:
                    self._log("Stream terminado, volviendo a monitorear...")
                    self._stats["status"] = "monitoring"
            else:
                self._log(f"Offline. Próximo check en {self.poll_interval}s")
            time.sleep(self.poll_interval)

    def _capture_live(self, info: dict):
        hls_url = _get_stream_hls_url(self.channel)
        if not hls_url:
            self._log("No se pudo obtener URL HLS, reintentando...")
            time.sleep(10)
            return

        self._log("URL HLS obtenida, iniciando captura...")

        ts_dir = self.output_dir / "segments"
        ts_dir.mkdir(exist_ok=True)

        segment_file = ts_dir / "current.ts"

        try:
            self._capture_process = subprocess.Popen(
                [
                    "ffmpeg", "-y",
                    "-reconnect", "1",
                    "-reconnect_streamed", "1",
                    "-reconnect_delay_max", "5",
                    "-i", hls_url,
                    "-c", "copy",
                    "-f", "segment",
                    "-segment_time", str(self.segment_duration),
                    "-segment_format", "mpegts",
                    str(ts_dir / "seg_%04d.ts"),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            segment_idx = 0
            last_processed = -1

            while self._running and self._capture_process.poll() is None:
                time.sleep(5)

                segments = sorted(ts_dir.glob("seg_*.ts"))
                for seg in segments:
                    seg_num = int(seg.stem.split("_")[1])
                    if seg_num <= last_processed:
                        continue

                    self._stats["segments"] += 1
                    self._log(f"Procesando segmento {seg_num}...")

                    self._process_segment(seg, seg_num)
                    last_processed = seg_num

        except Exception as e:
            self._log(f"Error en captura: {e}")
        finally:
            if self._capture_process:
                try:
                    self._capture_process.terminate()
                    self._capture_process.wait(timeout=5)
                except Exception:
                    pass
            self._capture_process = None

    def _process_segment(self, segment_path: Path, seg_num: int):
        from .highlights import extract_audio, compute_energy_peaks, transcribe, score_segments
        from .extract import extract_clip

        audio_path = segment_path.with_suffix(".wav")
        try:
            extract_audio(segment_path, audio_path, sr=16000)
        except Exception as e:
            self._log(f"Error extrayendo audio: {e}")
            return

        try:
            peaks = compute_energy_peaks(audio_path)
        except Exception as e:
            self._log(f"Error calculando energía: {e}")
            return

        try:
            transcript = transcribe(
                audio_path, model_size=self.model, language=self.language
            )
        except Exception as e:
            self._log(f"Error transcribiendo: {e}")
            return

        # En vivo, ser mas agresivo: menor umbral de score y menor z_threshold
        candidates = score_segments(
            peaks, transcript,
            min_len=self.min_len, max_len=self.max_len,
            z_threshold=1.2,  # Mas sensible en vivo
        )
        top = candidates[:self.clip_count]

        clips_dir = self.output_dir / "clips"
        clips_dir.mkdir(exist_ok=True)

        for i, c in enumerate(top):
            if c["score"] < 1.5:  # Umbral mas bajo en vivo
                continue
            if self.max_clips > 0 and self._total_clips >= self.max_clips:
                self._log(f"Límite de {self.max_clips} clips alcanzado, dejando de procesar.")
                self.stop()
                return
            clip_name = f"seg{seg_num:04d}_clip{i:02d}.mp4"
            out_clip = clips_dir / clip_name
            try:
                extract_clip(segment_path, out_clip, c["start"], c["end"])
                self._stats["clips"] += 1
                self._total_clips += 1
                clip_info = {
                    "segment": seg_num,
                    "index": i,
                    "name": clip_name,
                    "start": round(c["start"], 1),
                    "end": round(c["end"], 1),
                    "score": round(c["score"], 2),
                    "text": c["text"][:120],
                    "signals": c.get("signals", []),
                    "path": str(out_clip),
                }
                self.on_clip(clip_info)
                signals_str = ", ".join(c.get("signals", [])[:3])
                self._log(
                    f"Clip {self._total_clips}/{self.max_clips or '∞'}: {clip_name} "
                    f"({c['start']:.0f}s-{c['end']:.0f}s, "
                    f"score={c['score']:.1f}) [{signals_str}] {c['text'][:60]}"
                )
            except Exception as e:
                self._log(f"Error extrayendo clip: {e}")

        try:
            audio_path.unlink(missing_ok=True)
        except Exception:
            pass


class LiveMonitor:
    """
    Monitoreo simple de canales: checkea periodicamente si estan en vivo
    y notifica cuando cambian de estado.
    """

    def __init__(self, poll_interval: int = 30):
        self.poll_interval = poll_interval
        self._channels: dict[str, bool] = {}
        self._callbacks: dict[str, list] = {}
        self._running = False
        self._thread = None

    def watch(self, channel: str, on_live=None, on_offline=None):
        channel = channel.lower()
        if channel not in self._callbacks:
            self._callbacks[channel] = []
        cbs = self._callbacks[channel]
        if on_live:
            cbs.append(("live", on_live))
        if on_offline:
            cbs.append(("offline", on_offline))

        self._channels.setdefault(channel, False)

        if not self._running:
            self._running = True
            self._thread = threading.Thread(target=self._poll_loop, daemon=True)
            self._thread.start()

    def stop(self):
        self._running = False

    def _poll_loop(self):
        while self._running:
            for channel in list(self._channels.keys()):
                info = check_live(channel)
                was_live = self._channels[channel]
                is_live = info is not None

                if is_live and not was_live:
                    self._channels[channel] = True
                    for event, cb in self._callbacks.get(channel, []):
                        if event == "live":
                            cb(channel, info)
                elif not is_live and was_live:
                    self._channels[channel] = False
                    for event, cb in self._callbacks.get(channel, []):
                        if event == "offline":
                            cb(channel, None)

            time.sleep(self.poll_interval)
