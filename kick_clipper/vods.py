"""
Listado de VODs de un canal de Kick.

La API oficial de Kick (api.kick.com/public/v1) NO expone VODs.
La API interna v2 (kick.com/api/v2/channels/{channel}/videos) si,
pero requiere impersonation para no ser bloqueada.
"""
import logging
from curl_cffi import requests

log = logging.getLogger(__name__)


def list_vods(channel: str) -> list[dict]:
    url = f"https://kick.com/api/v2/channels/{channel}/videos"
    log.info(f"[VODS] Fetching: {url}")

    try:
        resp = requests.get(url, impersonate="chrome", timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except requests.exceptions.HTTPError as e:
        log.error(f"[VODS] HTTP error {e.response.status_code}: {e}")
        raise
    except requests.exceptions.ConnectionError as e:
        log.error(f"[VODS] Error de conexion: {e}")
        raise
    except Exception as e:
        log.error(f"[VODS] Error inesperado: {e}")
        raise

    vods = []
    for e in data:
        duration_ms = e.get("duration") or 0
        duration_s = duration_ms / 1000 if duration_ms else 0

        vods.append({
            "id": e.get("id"),
            "title": e.get("session_title") or "(sin titulo)",
            "url": e.get("source"),
            "duration": duration_s,
        })

    log.info(f"[VODS] Encontrados: {len(vods)} VODs")
    return vods
