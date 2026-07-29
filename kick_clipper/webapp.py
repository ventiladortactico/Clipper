"""
Webapp local para kick-clipper. Corre con:
    python -m kick_clipper.webapp
Abre http://127.0.0.1:5000
"""
import logging
import threading
from pathlib import Path

from flask import Flask, jsonify, request, render_template, send_file

from .vods import list_vods
from .download import download_vod
from .highlights import extract_audio, compute_energy_peaks, transcribe, score_segments
from .extract import extract_clip
from .live import LiveCapture, check_live
from . import jobs

log = logging.getLogger(__name__)

app = Flask(__name__)
OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output"

_live_captures: dict[str, LiveCapture] = {}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/vods")
def api_vods():
    channel = request.args.get("channel", "").strip()
    if not channel:
        return jsonify({"error": "falta channel"}), 400
    try:
        vods = list_vods(channel)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify({"vods": vods})


@app.route("/api/process", methods=["POST"])
def api_process():
    data = request.get_json(force=True)
    channel = data.get("channel", "").strip()
    indices = data.get("indices", [])
    clip_count = int(data.get("clip_count", 8))
    min_len = float(data.get("min_len", 20))
    max_len = float(data.get("max_len", 90))
    model = data.get("model", "small")
    language = data.get("language", "es")

    if not channel or not indices:
        return jsonify({"error": "falta channel o indices"}), 400

    job_id = jobs.new_job()
    t = threading.Thread(
        target=_run_job,
        args=(job_id, channel, indices, clip_count, min_len, max_len, model, language),
        daemon=True,
    )
    t.start()
    return jsonify({"job_id": job_id})


def _run_job(job_id, channel, indices, clip_count, min_len, max_len, model, language):
    jobs.set_status(job_id, "running")
    try:
        vod_list = list_vods(channel)
        work_dir = OUTPUT_DIR / job_id
        work_dir.mkdir(parents=True, exist_ok=True)

        for idx in indices:
            idx = int(idx)
            if idx < 0 or idx >= len(vod_list):
                jobs.log(job_id, f"ERROR: índice {idx} fuera de rango (0-{len(vod_list)-1})")
                jobs.set_status(job_id, "error")
                return
            vod = vod_list[idx]
            jobs.log(job_id, f"VOD [{idx}] {vod['title']} - descargando...")

            vod_dir = work_dir / f"vod_{idx}"
            vod_dir.mkdir(exist_ok=True)
            video_path = vod_dir / "vod.mp4"
            audio_path = vod_dir / "audio.wav"

            if not video_path.exists():
                download_vod(vod["url"], video_path)
            jobs.log(job_id, f"VOD [{idx}] descargado, extrayendo audio...")

            extract_audio(video_path, audio_path)
            jobs.log(job_id, f"VOD [{idx}] analizando energia de audio...")
            peaks = compute_energy_peaks(audio_path)

            jobs.log(job_id, f"VOD [{idx}] transcribiendo (modelo={model})...")
            transcript = transcribe(audio_path, model_size=model, language=language)

            jobs.log(job_id, f"VOD [{idx}] calculando candidatos...")
            candidates = score_segments(peaks, transcript, min_len=min_len, max_len=max_len)
            top = candidates[:clip_count]

            clips_dir = vod_dir / "clips"
            clips_dir.mkdir(exist_ok=True)
            for i, c in enumerate(top):
                out_clip = clips_dir / f"clip_{i:02d}.mp4"
                extract_clip(video_path, out_clip, c["start"], c["end"])
                jobs.add_clip(job_id, {
                    "vod_idx": idx,
                    "index": i,
                    "path": str(out_clip),
                    "start": round(c["start"], 1),
                    "end": round(c["end"], 1),
                    "score": round(c["score"], 2),
                    "text": c["text"][:120],
                    "signals": c.get("signals", []),
                })
                signals_str = ", ".join(c.get("signals", [])[:3])
                jobs.log(job_id, f"VOD [{idx}] clip_{i:02d} listo ({c['start']:.0f}s-{c['end']:.0f}s) [{signals_str}]")

        jobs.set_status(job_id, "done")
        jobs.log(job_id, "Terminado.")
    except Exception as e:
        jobs.log(job_id, f"ERROR: {e}")
        jobs.set_status(job_id, "error")


@app.route("/api/status/<job_id>")
def api_status(job_id):
    job = jobs.get_job(job_id)
    if not job:
        return jsonify({"error": "job no existe"}), 404
    return jsonify(job)


@app.route("/clip/<job_id>/<vod_idx>/<filename>")
def get_clip(job_id, vod_idx, filename):
    path = OUTPUT_DIR / job_id / f"vod_{vod_idx}" / "clips" / filename
    if not path.exists():
        return "no encontrado", 404
    return send_file(path)


@app.route("/api/live/check")
def api_live_check():
    channel = request.args.get("channel", "").strip()
    if not channel:
        return jsonify({"error": "falta channel"}), 400
    info = check_live(channel)
    if info:
        return jsonify({"live": True, **info})
    return jsonify({"live": False})


@app.route("/api/live/start", methods=["POST"])
def api_live_start():
    data = request.get_json(force=True)
    channel = data.get("channel", "").strip()
    if not channel:
        return jsonify({"error": "falta channel"}), 400

    if channel in _live_captures and _live_captures[channel]._running:
        return jsonify({"error": f"Ya hay una captura activa para {channel}"}), 400

    job_id = jobs.new_job()
    live_dir = OUTPUT_DIR / f"live_{channel}"
    live_dir.mkdir(parents=True, exist_ok=True)

    clip_count = int(data.get("clip_count", 5))
    max_clips = int(data.get("max_clips", 0))
    min_len = float(data.get("min_len", 15))
    max_len = float(data.get("max_len", 60))
    model = data.get("model", "tiny")
    language = data.get("language", "es")
    poll_interval = int(data.get("poll_interval", 30))
    segment_duration = int(data.get("segment_duration", 120))

    def on_log(msg):
        jobs.log(job_id, msg)

    def on_clip(clip):
        jobs.add_clip(job_id, {
            "segment": clip["segment"],
            "index": clip["index"],
            "path": clip["path"],
            "start": clip["start"],
            "end": clip["end"],
            "score": clip["score"],
            "text": clip["text"],
        })

    capture = LiveCapture(
        channel=channel,
        output_dir=live_dir,
        on_clip=on_clip,
        on_log=on_log,
        poll_interval=poll_interval,
        segment_duration=segment_duration,
        clip_count=clip_count,
        max_clips=max_clips,
        min_len=min_len,
        max_len=max_len,
        model=model,
        language=language,
    )

    _live_captures[channel] = capture
    jobs.set_status(job_id, "running")
    capture.start()

    return jsonify({"job_id": job_id, "channel": channel, "output_dir": str(live_dir)})


@app.route("/api/live/stop", methods=["POST"])
def api_live_stop():
    data = request.get_json(force=True)
    channel = data.get("channel", "").strip()
    if not channel:
        return jsonify({"error": "falta channel"}), 400

    capture = _live_captures.get(channel)
    if not capture or not capture._running:
        return jsonify({"error": f"No hay captura activa para {channel}"}), 400

    capture.stop()
    return jsonify({"status": "stopped", "channel": channel})


@app.route("/api/live/status")
def api_live_status():
    channel = request.args.get("channel", "").strip()
    if not channel:
        return jsonify({"error": "falta channel"}), 400

    capture = _live_captures.get(channel)
    if not capture:
        return jsonify({"status": "idle", "channel": channel})
    return jsonify({"channel": channel, **capture.stats})


def main():
    app.run(host="127.0.0.1", port=5000, debug=False)


if __name__ == "__main__":
    main()
