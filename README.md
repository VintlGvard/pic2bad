# pic2bad 🎬🖼️

**Picture to Bad Apple** — turns any image into a tile mosaic animation, designed for the *Bad Apple!!* music video but works with any video.

Each video frame is converted to a binary mask. Every cell of the mask is then filled with either a bright or darkened version of your image, creating a playable mosaic video with the original audio.

## Usage

```bash
# Default: image.jpg + bad_apple.mp4
python pic2bad.py

# Custom image, default video
python pic2bad.py cat.jpg

# Custom image and video
python pic2bad.py cat.jpg my_video.mp4
```

Output: `cat.jpg` → `cat_video.mp4`

## Requirements

- Python 3.8+
- ffmpeg
- NVIDIA GPU (NVENC) — auto-detected
- AMD/Intel GPU (VAAPI) — auto-detected
- No GPU required — CPU fallback

### Install ffmpeg

**Linux (Arch)**
```bash
sudo pacman -S ffmpeg
```

**Linux (Debian/Ubuntu)**
```bash
sudo apt install ffmpeg
```

**macOS**
```bash
brew install ffmpeg
```

**Windows**
```powershell
winget install ffmpeg
# or download from https://ffmpeg.org/download.html and add to PATH
```

### Setup

```bash
python -m venv venv

# Linux / macOS
source venv/bin/activate
pip install opencv-python pillow numpy

# Windows PowerShell
.\venv\Scripts\Activate.ps1
pip install opencv-python pillow numpy
```

### Run

```bash
# Default: image.jpg + bad_apple.mp4
python pic2bad.py
```

## How it works

1. Image is resized to a 32×32 tile
2. Each video frame is downscaled to 80×60 grayscale → binary mask
3. Bright tile is placed on white areas, dark tile on black areas
4. Encoder is auto-detected: **NVIDIA NVENC** → **VAAPI** (AMD/Intel) → **libx264** (CPU)
5. Original audio is copied from the source video

## Parameters (edit in script)

| Parameter         | Default | Description |
|-------------------|---------|-------------|
| `TILE_SIZE`       | 32      | Tile size in pixels |
| `GRID_WIDTH`      | 80      | Tiles horizontally |
| `GRID_HEIGHT`     | 60      | Tiles vertically |
| `TILE_BRIGHTNESS` | 0.12    | Dark tile brightness multiplier |