# GPU and transcription

Transcription is the one workload here that needs a GPU, and the GPU is the most fragile piece of the infrastructure because it depends on host-side setup that lives outside this repo.

## The hardware

- **GTX 1050 Ti, 4 GB VRAM**, in the Proxmox host `home` (192.168.68.201), bind-mounted into the regato LXC (CT 208).
- It is **shared with studyguide (CT 209)**; the two apps can contend for the 4 GB, and two concurrent transcriptions across them can run out of memory.
- Pascal generation, compute capability 6.1: **FP16 is unusable** (CTranslate2 silently falls back to CPU), so `WHISPER_COMPUTE_TYPE=int8` is the required setting, verified working.
- The host's other GPU (GTX 1060) is vfio-passed to the immich VM; it is not available and must not be touched.

## Host-side plumbing (Proxmox, outside this repo)

The LXC sees the GPU through bind-mounted device nodes (majors 195, 509 for UVM, 234 for caps), created by a host systemd unit `nvidia-dev-nodes.service` ordered before `pve-guests` so they exist before containers start.
Host driver at time of writing: 550.144.03.

The classic failure: transcription fails with **"CUDA failed with error unknown error"**.
That means the `nvidia_uvm` kernel module is not loaded on the Proxmox host (typically after a host reboot).
Fix on the host, not in the container.

A reusable LXC template (`gpu-docker-template`, CT 999) exists with Debian 12, NVIDIA userland, Docker and nvidia-container-toolkit pre-installed; clone it for any new GPU container.
`docs/gpu-setup.md` is written for WSL2 and is stale; do not follow it for production.

## Container-side plumbing

`docker-compose.prod.yml` reserves the GPU for the backend container via the nvidia device driver (`capabilities: [gpu, video]`, so NVENC video encoding is available too, not just CUDA compute).
It also pins `LD_LIBRARY_PATH` to the cuBLAS and cuDNN libraries bundled inside the venv's `nvidia/*` packages, because CTranslate2's auto-discovery of those libraries is unreliable when the model is constructed inside a worker thread.
The `whisper_cache` volume persists the downloaded model across container restarts (`large-v3-turbo` is gigabytes; without the volume every deploy re-downloads it).

## The transcription stack

`services/transcriber.py` runs faster-whisper (CTranslate2) with word-level timestamps.

- The model is a module-level singleton, loaded on first use and kept for the life of the process.
- Configuration: `WHISPER_MODEL_SIZE` (`large-v3-turbo`), `WHISPER_DEVICE` (`cuda`), `WHISPER_COMPUTE_TYPE` (`int8`).
- If the GPU is unavailable the model falls back to CPU; `active_runtime()` reports what actually ran, and a stored transcript records that, so a CPU-transcribed entry is distinguishable.
- Audio never touches disk: ffmpeg decodes to 16 kHz mono down a pipe, streamed chunk-by-chunk into one pre-sized array (peak memory 225.9 MB for an hour of audio, against 550 MB when it was captured whole). A startup sweep removes the `audio.wav` files older versions left beside every transcribed job.

## Scheduling: one GPU, many jobs

Three mechanisms keep the single GPU from becoming a bottleneck or a pile-up:

1. **The GPU lock.** `worker.run_transcription_in_thread` claims an asyncio lock before taking a thread, so exactly one transcription runs at a time and a job waiting its turn holds no thread pool slot. Callbacks let the pipeline report "waiting for GPU" vs "transcribing" as distinct statuses.
2. **The stored transcript cache.** A transcript is stored per `(source_key, model_size, scope)` in `transcript_cache.py`, always raw Whisper output (user corrections stay on their job). A later job about the same video skips Whisper entirely. `force_transcribe` on a job is the escape hatch that bypasses and replaces a bad entry.
3. **Single-flight production.** When a batch or A/B test launches several jobs about the same video in the same instant, they would all miss the store together; `one_transcription` makes one of them produce while the rest wait for that result, outside the GPU queue. N jobs cost one Whisper run instead of N.

All three are in-process state, which is part of why the backend must run as exactly one process.

## Testing rule

Tests never load real Whisper models or run real transcription.
The seam to mock is `WhisperModel` (or the stage above it); `test_concurrent_transcription.py` drives the pipeline against the real GPU-lock seam with a fake model.
This is both a speed matter and a correctness one: the CI runner has no GPU, and a real model load would download gigabytes.
