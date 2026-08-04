"""RunPod Serverless handler — real lip-sync (LatentSync) on the GPU, matching the NEXUS
`backend/talking_avatar_gpu` client contract.

Contract:
  input : { image_b64, image_ext, audio_b64, audio_ext, steps?, guidance? }
  output: { "video_b64": <base64 mp4> }

Flow: decode portrait + audio → loop the still photo into a face video for the audio's duration →
run LatentSync inference (lips get synced onto the static face → real mouth movement) → return mp4.

Deploy: see ../LATENTSYNC-RUNPOD.md. Assumes LatentSync at $LATENTSYNC_DIR (default /opt/LatentSync)
with checkpoints downloaded, plus ffmpeg. Commercial-safe: LatentSync is Apache-2.0 (verify weights).
"""
import os
import base64
import subprocess
import tempfile

import runpod

LS_DIR = os.getenv("LATENTSYNC_DIR", "/opt/LatentSync")
UNET_CFG = os.getenv("LATENTSYNC_UNET_CFG", "configs/unet/stage2.yaml")
CKPT = os.getenv("LATENTSYNC_CKPT", "checkpoints/latentsync_unet.pt")


def _sh(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1200)
    if p.returncode != 0:
        raise RuntimeError(cmd[0] + ": " + p.stdout.decode("utf-8", "ignore")[-500:])


def _dur(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", path], stdout=subprocess.PIPE)
    try:
        return max(1.0, float(p.stdout.decode().strip()))
    except Exception:
        return 6.0


def handler(job):
    inp = job.get("input") or {}
    steps = int(inp.get("steps", 20))
    guidance = float(inp.get("guidance", 1.5))
    tmp = tempfile.mkdtemp()
    face = os.path.join(tmp, "face" + (inp.get("image_ext") or ".png"))
    voice = os.path.join(tmp, "voice" + (inp.get("audio_ext") or ".mp3"))
    with open(face, "wb") as f:
        f.write(base64.b64decode(inp["image_b64"]))
    with open(voice, "wb") as f:
        f.write(base64.b64decode(inp["audio_b64"]))

    wav = os.path.join(tmp, "audio16k.wav")   # distinct name (input may already be .wav)
    _sh(["ffmpeg", "-y", "-i", voice, "-ar", "16000", "-ac", "1", wav])
    dur = _dur(wav)
    still = os.path.join(tmp, "still.mp4")
    # a face video LatentSync can drive: the still photo, even dims, 25fps, for the audio duration
    _sh(["ffmpeg", "-y", "-loop", "1", "-i", face, "-t", f"{dur:.2f}", "-r", "25",
         "-vf", "scale='min(720,iw)':-2,format=yuv420p", "-pix_fmt", "yuv420p", still])

    out = os.path.join(tmp, "out.mp4")
    _sh(["python", "-m", "scripts.inference",
         "--unet_config_path", UNET_CFG, "--inference_ckpt_path", CKPT,
         "--video_path", still, "--audio_path", wav, "--video_out_path", out,
         "--inference_steps", str(steps), "--guidance_scale", str(guidance)], cwd=LS_DIR)

    with open(out, "rb") as f:
        return {"video_b64": base64.b64encode(f.read()).decode("ascii")}


runpod.serverless.start({"handler": handler})
