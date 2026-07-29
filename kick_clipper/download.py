import logging
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)


def download_vod(url: str, out_path: Path) -> bool:
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if out_path.exists() and out_path.stat().st_size > 0:
        log.info(f"[DOWNLOAD] Ya existe: {out_path} ({out_path.stat().st_size / 1024 / 1024:.1f} MB), salteando.")
        return True

    if out_path.exists() and out_path.stat().st_size == 0:
        log.warning(f"[DOWNLOAD] Archivo vacio, eliminando: {out_path}")
        out_path.unlink(missing_ok=True)

    log.info(f"[DOWNLOAD] Descargando: {url}")
    log.info(f"[DOWNLOAD] Output: {out_path}")

    cmd = [
        "yt-dlp",
        "-o", str(out_path),
        "--no-overwrites",
        "--merge-output-format", "mp4",
        "--retries", "3",
        "--concurrent-fragments", "4",
        url,
    ]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, check=True,
        )
    except FileNotFoundError:
        log.error("[DOWNLOAD] yt-dlp no encontrado. Instala con: pip install yt-dlp")
        return False
    except subprocess.CalledProcessError as e:
        log.error(f"[DOWNLOAD] yt-dlp fallo con codigo {e.returncode}")
        if e.stderr:
            log.error(f"[DOWNLOAD] stderr: {e.stderr[-2000:]}")
        return False

    if not out_path.exists():
        log.error(f"[DOWNLOAD] Archivo no encontrado despues de descarga: {out_path}")
        return False

    file_size = out_path.stat().st_size
    if file_size == 0:
        log.error(f"[DOWNLOAD] Archivo de 0 bytes: {out_path}")
        return False

    log.info(f"[DOWNLOAD] OK: {out_path} ({file_size / 1024 / 1024:.1f} MB)")
    return True
