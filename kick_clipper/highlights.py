"""
Deteccion de momentos "clipeables" combinando multiples senales:
  1. Picos de energia de audio (gritos, risas, hype).
  2. Transcripcion (faster-whisper) buscando:
     - Palabras de hype generales.
     - Terminologia de gaming (kills, clutches, clutches, headshots, etc.).
     - Patrones de habla excitada (repeticiones, titubeos, exclamaciones).
  3. Analisis de dinamica del audio (cambios repentinos de volumen).
  4. Deteccion de "momentos epicos" cuando multiples senales se alinean.

No usa chat: Kick no expone historial de chat por API, solo webhooks
en vivo. Si mas adelante queres sumar chat, habria que grabarlo
en tiempo real mientras el streamer esta en vivo.
"""
import logging
import re
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

try:
    from faster_whisper import WhisperModel
    HAS_FASTER_WHISPER = True
except ImportError:
    HAS_FASTER_WHISPER = False

log = logging.getLogger(__name__)

# ── Palabras de hype generales ──
HYPE_WORDS = [
    "no puede ser", "increible", "increíble", "wtf", "vamos",
    "que locura", "no lo puedo creer", "jaja", "jajaja", "dios mio",
    "dios mío", "wow", "que crack", "genial", "brutal", "tremendo",
    "insano", "gg", "no way", "de una", "que golazo", "nooo",
    "puta madre", "hijo de puta", "la concha", "carajo", "mira eso",
    "que pase", "dale", "dame", "encima", "asi no", "que es eso",
    "estoy muerto", "me muero", "noooo", "siii", "le meti",
    "bárbaro", "barbaro", "es un crack", "que pedazo",
]

# ── Eventos de gaming (alto valor) ──
GAME_EVENTS = [
    # Kills / eliminations
    "mato", "mató", "elimino", "eliminó", "bajo", "bajó", "kill",
    "kills", "muerto", "muertos", "headshot", "tiro a la cabeza",
    "destruyo", "destruyó", "aniquilo", "aniquiló", "pumpeo",
    # Clutch / ace / round wins
    "clutch", "ace", "ronda", "round", "ganamos", "ganaste", "ganó",
    "victoria", "victory", "win", "winner", "campeon", "campeón",
    # Plays epicas
    "play", "juegazo", "jugada", "jugadon", "jugadón", "genius",
    "genio", "maestro", "increíble jugada", "no puede ser",
    "para", "pará", "que jugada", "qué jugada",
    # Comebacks / remontadas
    "remontada", "comeback", "vuelta", "revés", "vuelven",
    # Skills / outplays
    "outplay", "skill", "timing", "perfecto", "perfecta", "limpio",
    "limpia", "aso", "god", "godlike", "dominó", "domino",
    # Frustración del rival (indica que hiciste algo épico)
    "rage", "tilt", "llorando", "llora", "lloró", "enojado",
    # Reacciones épicas
    "mirá eso", "mira eso", "qué hice", "que hice", "soy Dios",
    "soy dios", "no me lo creo", "estoy en shock",
]

# ── Patrones de habla excitada ──
EXCITED_PATTERNS = [
    r"(.)\1{2,}",           # Repeticiones: "nooo", "dameee", "siiii"
    r"(\b\w+\b)\s+\1\b",    # Palabras repetidas: "no no", "dame dame"
    r"[!]{2,}",              # Multiples exclamaciones: "!!!"
    r"[?]{2,}",              # Multiples preguntas: "???"
    r"\.{3,}",               # Ellipsis dramatica: "..."
]


def extract_audio(video_path: Path, audio_path: Path, sr: int = 16000):
    log.info(f"[AUDIO] Extrayendo audio: {video_path} -> {audio_path} (sr={sr})")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(video_path),
             "-vn", "-ac", "1", "-ar", str(sr), str(audio_path)],
            check=True, capture_output=True, text=True,
        )
        if audio_path.exists():
            size = audio_path.stat().st_size / 1024 / 1024
            log.info(f"[AUDIO] OK: {audio_path} ({size:.1f} MB)")
    except FileNotFoundError:
        log.error("[AUDIO] ffmpeg no encontrado en PATH")
        raise
    except subprocess.CalledProcessError as e:
        log.error(f"[AUDIO] ffmpeg fallo con codigo {e.returncode}")
        if e.stderr:
            log.error(f"[AUDIO] stderr: {e.stderr[-1000:]}")
        raise


def compute_energy_peaks(audio_path: Path, window_s: float = 2.0, hop_s: float = 1.0):
    log.info(f"[ENERGY] Leyendo audio: {audio_path}")
    data, sr = sf.read(str(audio_path))
    log.info(f"[ENERGY] Audio: {len(data)} samples, sr={sr}, duracion={len(data)/sr:.1f}s")
    if data.ndim > 1:
        data = data.mean(axis=1)

    win = int(window_s * sr)
    hop = int(hop_s * sr)
    n = len(data)

    times, rms = [], []
    for start in range(0, max(n - win, 1), hop):
        chunk = data[start:start + win]
        rms.append(np.sqrt(np.mean(chunk ** 2) + 1e-12))
        times.append(start / sr)

    rms = np.array(rms)
    mean, std = rms.mean(), rms.std() + 1e-9
    z = (rms - mean) / std

    # Deteccion de cambios dramaticos de volumen (subidas repentinas)
    volume_deltas = np.diff(z)
    spike_indices = np.where(volume_deltas > 1.5)[0]

    peaks = list(zip(times, z))

    # Agregar picos de cambios dramaticos (no solo valores absolutos)
    for idx in spike_indices:
        if idx < len(times):
            t = times[idx]
            z_val = z[idx]
            # Verificar que no este ya muy cerca de un pico existente
            already_near = any(abs(t - pt) < 2.0 for pt, _ in peaks)
            if not already_near:
                peaks.append((t, z_val * 0.8))  # Pico derivado, peso un poco menor

    peaks.sort(key=lambda x: x[0])
    high_peaks = [(t, zt) for t, zt in peaks if zt >= 1.5]
    log.info(f"[ENERGY] Picos: {len(peaks)} total, {len(high_peaks)} sobre umbral")
    return peaks


def _chunk_audio(audio_path: Path, chunk_dir: Path, chunk_sec: int = 600) -> list[tuple[Path, float]]:
    """Split audio into chunks of chunk_sec seconds. Returns list of (path, time_offset)."""
    data, sr = sf.read(str(audio_path))
    total_samples = len(data)
    chunk_samples = chunk_sec * sr
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunks = []
    offset = 0
    idx = 0
    while offset < total_samples:
        end = min(offset + chunk_samples, total_samples)
        chunk_path = chunk_dir / f"chunk_{idx:03d}.wav"
        sf.write(str(chunk_path), data[offset:end], sr)
        chunks.append((chunk_path, offset / sr))
        log.info(f"[CHUNK] {chunk_path.name}: {offset/sr:.0f}s - {end/sr:.0f}s")
        offset = end
        idx += 1
    return chunks


def transcribe(audio_path: Path, model_size: str = "small", language: str = "es"):
    if not HAS_FASTER_WHISPER:
        raise ImportError("faster-whisper no instalado. Ejecuta: pip install faster-whisper")
    log.info(f"[WHISPER] Cargando modelo: {model_size}")
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    lang = None if language == "auto" else language

    data, sr = sf.read(str(audio_path))
    duration_s = len(data) / sr
    del data
    log.info(f"[WHISPER] Audio: {duration_s:.0f}s ({duration_s/60:.1f}min)")

    CHUNK_SEC = 600
    if duration_s <= CHUNK_SEC * 1.5:
        log.info(f"[WHISPER] Audio corto, transcribiendo directo: {audio_path} (lang={language})")
        segments, info = model.transcribe(
            str(audio_path),
            language=lang,
            vad_filter=True,
            vad_parameters=dict(
                min_speech_duration_ms=250,
                min_silence_duration_ms=2000,
                speech_pad_ms=400,
                threshold=0.35,
            ),
            beam_size=1,
            chunk_length=30,
        )
        result = [
            {"start": s.start, "end": s.end, "text": s.text.strip()}
            for s in segments
        ]
        log.info(f"[WHISPER] OK: {len(result)} segmentos (lang={info.language}, prob={info.language_probability:.2f})")
        return result

    chunk_dir = audio_path.parent / "audio_chunks"
    chunks = _chunk_audio(audio_path, chunk_dir, chunk_sec=CHUNK_SEC)
    log.info(f"[WHISPER] Audio dividido en {len(chunks)} chunks de {CHUNK_SEC}s")

    result = []
    info = None
    for chunk_path, time_offset in chunks:
        log.info(f"[WHISPER] Transcribiendo chunk {chunk_path.name} (offset={time_offset:.0f}s)")
        segments, info = model.transcribe(
            str(chunk_path),
            language=lang,
            vad_filter=True,
            vad_parameters=dict(
                min_speech_duration_ms=250,
                min_silence_duration_ms=2000,
                speech_pad_ms=400,
                threshold=0.35,
            ),
            beam_size=1,
            chunk_length=30,
        )
        for s in segments:
            result.append({
                "start": s.start + time_offset,
                "end": s.end + time_offset,
                "text": s.text.strip(),
            })
        log.info(f"[WHISPER] Chunk {chunk_path.name} listo")

    log.info(f"[WHISPER] OK: {len(result)} segmentos total (lang={info.language}, prob={info.language_probability:.2f})")
    return result


def _analyze_segment(seg_text: str) -> dict:
    """Analiza un segmento de transcripcion y retorna multiples senales."""
    text_low = seg_text.lower()
    words = text_low.split()
    word_count = len(words)

    # 1. Hype words (general)
    hype_hits = sum(1 for w in HYPE_WORDS if w in text_low)

    # 2. Game events (alto valor)
    game_hits = sum(1 for w in GAME_EVENTS if w in text_low)

    # 3. Exclamaciones y preguntas
    exclam = seg_text.count("!") + seg_text.count("?")

    # 4. Patrones de habla excitada
    excited_score = 0
    for pattern in EXCITED_PATTERNS:
        matches = re.findall(pattern, seg_text)
        excited_score += len(matches)

    # 5. Densidad de palabras por segundo (rapidez del habla)
    duration = max(seg_text.count(" ") * 0.3, 1)  # Estimacion basica
    words_per_second = word_count / duration if duration > 0 else 0
    speed_bonus = 1.0 if words_per_second > 3.0 else 0.0  # Habla rapida = emocion

    # 6. Longitud del segmento (segmentos cortos suelen ser punchlines)
    is_punchline = word_count <= 6 and exclam >= 1

    return {
        "hype_hits": hype_hits,
        "game_hits": game_hits,
        "exclam": exclam,
        "excited_score": excited_score,
        "speed_bonus": speed_bonus,
        "is_punchline": is_punchline,
        "word_count": word_count,
        "words_per_second": words_per_second,
    }


def score_segments(energy_peaks, transcript_segments, min_len=20, max_len=90,
                    pad_before=10, pad_after=20, z_threshold=1.5):
    log.info(f"[SCORE] Scoring avanzado: {len(energy_peaks)} picos, {len(transcript_segments)} segmentos")
    candidates = []

    # ── Fase 1: Generar candidatos desde picos de audio ──
    for t, z in energy_peaks:
        if z < z_threshold:
            continue
        candidates.append({
            "start": max(0, t - pad_before),
            "end": t + pad_after,
            "audio_score": float(z),
            "keyword_score": 0.0,
            "game_score": 0.0,
            "speech_score": 0.0,
            "text": "",
            "signals": [],
        })

    # ── Fase 2: Analizar transcripcion con multiples senales ──
    for seg in transcript_segments:
        analysis = _analyze_segment(seg["text"])

        # Solo crear candidato si hay algo interesante
        total_text_score = (
            analysis["hype_hits"] * 1.0 +
            analysis["game_hits"] * 2.5 +  # Game events valen mas
            analysis["exclam"] * 0.5 +
            analysis["excited_score"] * 1.5 +
            analysis["speed_bonus"] * 1.0 +
            (2.0 if analysis["is_punchline"] else 0.0)
        )

        if total_text_score < 0.5:
            continue

        signals = []
        if analysis["hype_hits"] > 0:
            signals.append(f"hype({analysis['hype_hits']})")
        if analysis["game_hits"] > 0:
            signals.append(f"game({analysis['game_hits']})")
        if analysis["exclam"] > 0:
            signals.append(f"!({analysis['exclam']})")
        if analysis["excited_score"] > 0:
            signals.append(f"excited({analysis['excited_score']})")
        if analysis["speed_bonus"] > 0:
            signals.append("fast")
        if analysis["is_punchline"]:
            signals.append("punchline")

        mid = (seg["start"] + seg["end"]) / 2
        candidates.append({
            "start": max(0, mid - pad_before),
            "end": mid + pad_after,
            "audio_score": 0.0,
            "keyword_score": analysis["hype_hits"] * 1.0 + analysis["exclam"] * 0.5,
            "game_score": analysis["game_hits"] * 2.5,
            "speech_score": analysis["excited_score"] * 1.5 + analysis["speed_bonus"] * 1.0,
            "text": seg["text"],
            "signals": signals,
        })

    # ── Fase 3: Merge de candidatos solapados ──
    candidates.sort(key=lambda c: c["start"])
    merged = []
    for c in candidates:
        if merged and c["start"] <= merged[-1]["end"]:
            last = merged[-1]
            last["end"] = max(last["end"], c["end"])
            last["audio_score"] = max(last["audio_score"], c["audio_score"])
            last["keyword_score"] += c["keyword_score"]
            last["game_score"] = max(last["game_score"], c["game_score"])
            last["speech_score"] = max(last["speech_score"], c["speech_score"])
            if c["text"]:
                last["text"] = (last["text"] + " " + c["text"]).strip()
            # Merge signals
            new_signals = [s for s in c["signals"] if s not in last["signals"]]
            last["signals"].extend(new_signals)
        else:
            merged.append(dict(c))

    # ── Fase 4: Calcular score final con multiples senales ──
    for c in merged:
        length = c["end"] - c["start"]
        if length < min_len:
            c["end"] = c["start"] + min_len
        elif length > max_len:
            c["end"] = c["start"] + max_len

        # Score base
        base = (
            c["audio_score"] * 1.0 +
            c["keyword_score"] * 1.5 +
            c["game_score"] * 2.0 +
            c["speech_score"] * 1.5
        )

        # Bonus por multiples senales alineadas
        active_signals = 0
        if c["audio_score"] > 1.8:
            active_signals += 1
        if c["keyword_score"] > 0:
            active_signals += 1
        if c["game_score"] > 0:
            active_signals += 1
        if c["speech_score"] > 0:
            active_signals += 1

        combo_bonus = 0
        if active_signals >= 2:
            combo_bonus = 2.0
        if active_signals >= 3:
            combo_bonus = 5.0  # Momento epico: audio + keywords + game event
        if active_signals >= 4:
            combo_bonus = 8.0  # Momento legendario

        # Bonus por game events especificos
        game_bonus = c["game_score"] * 0.5

        c["score"] = base + combo_bonus + game_bonus
        c["signals"].append(f"signals={active_signals}")

    merged.sort(key=lambda c: c["score"], reverse=True)

    # Log top candidatos
    for i, c in enumerate(merged[:5]):
        signals_str = ", ".join(c["signals"]) if c["signals"] else "none"
        log.info(
            f"[SCORE] Top {i+1}: score={c['score']:.1f} "
            f"({c['start']:.0f}s-{c['end']:.0f}s) "
            f"[{signals_str}] {c['text'][:50]}"
        )

    log.info(f"[SCORE] Resultado: {len(merged)} candidatos, top score={merged[0]['score']:.1f}" if merged else "[SCORE] Sin candidatos")
    return merged
