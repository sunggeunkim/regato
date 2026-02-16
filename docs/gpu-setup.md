# GPU Setup for Whisper Transcription

This guide covers enabling NVIDIA GPU acceleration for faster-whisper on WSL2 (Windows Subsystem for Linux).

## Prerequisites

- Windows 11 (or Windows 10 21H2+) with WSL2
- An NVIDIA GPU (GTX 1060 or newer recommended)
- Latest NVIDIA GPU driver installed **on Windows** (not inside WSL)

Verify your GPU is visible from WSL:

```bash
nvidia-smi
```

You should see your GPU name, driver version, and CUDA version.

## Install CUDA Toolkit

Install the WSL-specific CUDA toolkit inside WSL. Do **not** install `nvidia-driver` packages inside WSL — the Windows driver handles GPU access.

```bash
wget https://developer.download.nvidia.com/compute/cuda/repos/wsl-ubuntu/x86_64/cuda-keyring_1.1-1_all.deb
sudo dpkg -i cuda-keyring_1.1-1_all.deb
sudo apt update
sudo apt install cuda-toolkit-12-6
```

### Configure PATH

After installation, add CUDA to your shell's PATH. Add these lines to `~/.bashrc`:

```bash
# CUDA Toolkit 12.6
export PATH="/usr/local/cuda/bin:$PATH"
export LD_LIBRARY_PATH="/usr/local/cuda/lib64:${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
```

Apply the changes:

```bash
source ~/.bashrc
```

Or open a new terminal.

### Verify Installation

```bash
nvcc --version
```

## Install cuDNN

cuDNN is required by CTranslate2 (faster-whisper's backend) for GPU inference.

```bash
sudo apt install nvidia-cudnn
```

> **Note:** The package name varies by Ubuntu version. On older releases it may be `libcudnn8`. Search with `apt-cache search libcudnn` if the above fails.

## Verify GPU Detection

From the backend directory, confirm CTranslate2 can see your GPU:

```bash
cd backend
uv run python -c "import ctranslate2; print('CUDA devices:', ctranslate2.get_cuda_device_count())"
```

Expected output: `CUDA devices: 1` (or more).

## Configure the Backend

Update `backend/.env`:

```env
WHISPER_DEVICE=cuda
WHISPER_COMPUTE_TYPE=float16
```

Then restart the backend server. The Whisper model will load onto the GPU on first transcription.

## Optional: Use a Larger Model

With GPU acceleration, larger Whisper models become practical and produce significantly better transcriptions:

| Model    | VRAM   | Relative Speed (GPU) | Quality |
|----------|--------|----------------------|---------|
| `base`   | ~1 GB  | Fastest              | Good    |
| `small`  | ~2 GB  | Fast                 | Better  |
| `medium` | ~5 GB  | Moderate             | Great   |
| `large-v3` | ~10 GB | Slower             | Best    |

To change the model, update `backend/.env`:

```env
WHISPER_MODEL_SIZE=medium
```

The model is downloaded automatically on first use.

## Reverting to CPU

To switch back to CPU-only mode:

```env
WHISPER_DEVICE=cpu
WHISPER_COMPUTE_TYPE=int8
```

## Troubleshooting

### GPU discovery warning on systems without GPU

If you see `[W:onnxruntime:Default, device_discovery.cc:211] GPU device discovery failed`, this is a harmless warning from ONNX Runtime when no GPU is available. It is suppressed automatically via `ORT_LOG_LEVEL` in the transcriber module.

### `nvidia-smi` not found

The NVIDIA driver is not installed on Windows, or WSL2 is not configured correctly. Install the latest NVIDIA driver from [nvidia.com](https://www.nvidia.com/Download/index.aspx) on the Windows side and restart WSL (`wsl --shutdown` from PowerShell).

### `CUDA devices: 0`

CTranslate2 was installed without CUDA support. Reinstall it:

```bash
cd backend
uv pip install ctranslate2 --force-reinstall
```

### Out of memory errors

Switch to a smaller Whisper model or reduce `beam_size` in `transcriber.py`. The `base` model uses ~1 GB VRAM and works on most GPUs.
