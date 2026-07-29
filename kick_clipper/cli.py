import argparse
import json
import time
from pathlib import Path

from .vods import list_vods
from .download import download_vod
from .highlights import extract_audio, compute_energy_peaks, transcribe, score_segments
from .extract import extract_clip
from .live import LiveCapture, check_live


def cmd_list(args):
    vods = list_vods(args.channel)
    if not vods:
        print("No se encontraron VODs (canal offline sin vods, nombre mal escrito, o cambio el endpoint).")
        return
    for i, v in enumerate(vods):
        dur = v["duration"]
        dur_str = f"{int(dur // 60)}m{int(dur % 60)}s" if dur else "?"
        print(f"[{i}] {v['title']} ({dur_str})")


def cmd_process(args):
    vods = list_vods(args.channel)
    indices = [int(x) for x in args.vods.split(",")]
    work_dir = Path(args.out)
    work_dir.mkdir(parents=True, exist_ok=True)

    for idx in indices:
        if idx < 0 or idx >= len(vods):
            print(f"ERROR: índice {idx} fuera de rango (0-{len(vods)-1})")
            continue
        vod = vods[idx]
        print(f"\n== VOD [{idx}]: {vod['title']} ==")
        vod_dir = work_dir / f"vod_{idx}"
        vod_dir.mkdir(exist_ok=True)
        video_path = vod_dir / "vod.mp4"
        audio_path = vod_dir / "audio.wav"

        if not video_path.exists():
            print("Descargando VOD...")
            download_vod(vod["url"], video_path)
        else:
            print("VOD ya descargado, salteando.")

        print("Extrayendo audio...")
        extract_audio(video_path, audio_path)

        print("Analizando energia de audio...")
        peaks = compute_energy_peaks(audio_path)

        print(f"Transcribiendo (modelo={args.model}, puede tardar)...")
        transcript = transcribe(audio_path, model_size=args.model, language=args.language)

        print("Calculando candidatos...")
        candidates = score_segments(
            peaks, transcript,
            min_len=args.min_len, max_len=args.max_len,
        )

        top = candidates[:args.clip_count]
        (vod_dir / "candidates.json").write_text(
            json.dumps(top, indent=2, ensure_ascii=False)
        )

        clips_dir = vod_dir / "clips"
        clips_dir.mkdir(exist_ok=True)
        for i, c in enumerate(top):
            out_clip = clips_dir / f"clip_{i:02d}.mp4"
            print(f"  clip_{i:02d}: {c['start']:.1f}s -> {c['end']:.1f}s "
                  f"(score={c['score']:.2f}) {c['text'][:60]}")
            extract_clip(video_path, out_clip, c["start"], c["end"])

        print(f"Listo -> {clips_dir}")


def cmd_live(args):
    channel = args.channel
    print(f"Verificando estado de {channel}...")
    info = check_live(channel)
    if info:
        print(f"LIVE! ({info['viewer_count']} viewers) - {info['title']}")
    else:
        print(f"{channel} esta offline.")

    if args.monitor:
        print(f"\nIniciando monitoreo cada {args.poll}s...")
        output_dir = Path(args.out) / f"live_{channel}"
        clips = []

        def on_log(msg):
            print(f"  {msg}")

        def on_clip(clip):
            clips.append(clip)
            print(f"  CLIP: {clip['name']} (score={clip['score']:.1f})")

        capture = LiveCapture(
            channel=channel,
            output_dir=output_dir,
            on_clip=on_clip,
            on_log=on_log,
            poll_interval=args.poll,
            segment_duration=args.segment_duration,
            clip_count=args.clip_count,
            max_clips=args.max_clips,
            min_len=args.min_len,
            max_len=args.max_len,
            model=args.model,
            language=args.language,
        )
        capture.start()

        try:
            while capture._running:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nDeteniendo...")
            capture.stop()
            time.sleep(2)

        if clips:
            clips_file = output_dir / "clips.json"
            clips_file.write_text(json.dumps(clips, indent=2, ensure_ascii=False))
            print(f"\n{len(clips)} clips guardados en {output_dir}/clips/")


def main():
    parser = argparse.ArgumentParser(prog="kick-clipper")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="Lista VODs de un canal")
    p_list.add_argument("channel")
    p_list.set_defaults(func=cmd_list)

    p_proc = sub.add_parser("process", help="Procesa VODs elegidos y saca clips")
    p_proc.add_argument("channel")
    p_proc.add_argument("--vods", required=True, help="Indices separados por coma, ej: 0,2,5")
    p_proc.add_argument("--out", default="output")
    p_proc.add_argument("--clip-count", type=int, default=8)
    p_proc.add_argument("--min-len", type=float, default=20)
    p_proc.add_argument("--max-len", type=float, default=90)
    p_proc.add_argument("--model", default="small", help="tiny/base/small/medium")
    p_proc.add_argument("--language", default="es", help="Código de idioma para whisper (ej: es, en, auto). Default: es")
    p_proc.set_defaults(func=cmd_process)

    p_live = sub.add_parser("live", help="Monitorea un canal en vivo y saca clips en tiempo real")
    p_live.add_argument("channel")
    p_live.add_argument("--monitor", action="store_true", help="Monitorear continuamente hasta Ctrl+C")
    p_live.add_argument("--out", default="output")
    p_live.add_argument("--clip-count", type=int, default=5, help="Clips por segmento (default: 5)")
    p_live.add_argument("--max-clips", type=int, default=0, help="Límite total de clips (0=sin límite)")
    p_live.add_argument("--min-len", type=float, default=15)
    p_live.add_argument("--max-len", type=float, default=60)
    p_live.add_argument("--model", default="tiny", help="tiny/base/small (tiny recomendado para live)")
    p_live.add_argument("--language", default="es")
    p_live.add_argument("--poll", type=int, default=30, help="Segundos entre checks de live status")
    p_live.add_argument("--segment-duration", type=int, default=120, help="Duración de cada segmento en segundos")
    p_live.set_defaults(func=cmd_live)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
