FROM runpod/pytorch:2.4.0-py3.11-cuda12.4-devel

# ffmpeg (audio/still prep) + git-lfs (model weights)
RUN apt-get update && apt-get install -y ffmpeg git-lfs && git lfs install && rm -rf /var/lib/apt/lists/*

# LatentSync (Apache-2.0) + its deps + the RunPod SDK
RUN git clone --depth 1 https://github.com/bytedance/LatentSync /opt/LatentSync \
 && pip install --no-cache-dir -r /opt/LatentSync/requirements.txt runpod

# Model weights baked into the image → no per-cold-start download
RUN huggingface-cli download ByteDance/LatentSync-1.6 --local-dir /opt/LatentSync/checkpoints

COPY latentsync_runpod_handler.py /handler.py
ENV LATENTSYNC_DIR=/opt/LatentSync
CMD ["python", "-u", "/handler.py"]
