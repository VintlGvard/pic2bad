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
- NVIDIA GPU optional — auto-detected for faster encoding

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
./venv/bin/pip install opencv-python pillow numpy

# Windows PowerShell
venv\Scripts\pip install opencv-python pillow numpy
```

### Run

```bash
# Linux / macOS
./venv/bin/python pic2bad.py dog.jpg

# Windows
venv\Scripts\python pic2bad.py dog.jpg
```

## How it works

1. Image is resized to a 32×32 tile
2. Each video frame is downscaled to 80×60 grayscale → binary mask
3. Bright tile is placed on white areas, dark tile on black areas
4. 2560×1920 frames are encoded to H.264
5. Encoder is auto-detected: **NVIDIA NVENC** (GPU) if available, otherwise **libx264** (CPU)
6. Original audio is copied from the source video

## Parameters (edit in script)

| Parameter         | Default | Description |
|-------------------|---------|-------------|
| `TILE_SIZE`       | 32      | Tile size in pixels |
| `GRID_WIDTH`      | 80      | Tiles horizontally |
| `GRID_HEIGHT`     | 60      | Tiles vertically |
| `TILE_BRIGHTNESS` | 0.12    | Dark tile brightness multiplier |