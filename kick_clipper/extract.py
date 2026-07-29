import logging
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)


def extract_clip(video_path: Path, out_path: Path, start: float, end: float):
    duration = max(end - start, 1)
    log.debug(f"[CLIP] Extrayendo: {start:.1f}s - {end:.1f}s ({duration:.1f}s) -> {out_path}")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-ss", str(start), "-i", str(video_path),
             "-t", str(duration), "-c", "copy", str(out_path)],
            check=True, capture_output=True, text=True,
        )
    except FileNotFoundError:
        log.error("[CLIP] ffmpeg no encontrado en PATH")
        raise
    except subprocess.CalledProcessError as e:
        log.error(f"[CLIP] ffmpeg fallo con codigo {e.returncode}")
        if e.stderr:
            log.error(f"[CLIP] stderr: {e.stderr[-500:]}")
        raise
