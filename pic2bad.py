import cv2
import numpy as np
from PIL import Image
from pathlib import Path
import subprocess
import sys
import time
import shutil
import threading
import queue

# CONFIGURATION
TILE_SIZE = 32
GRID_WIDTH = 80
GRID_HEIGHT = 60
DARK_BRIGHTNESS = 0.12

TILE_PATH = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("image.jpg")
VIDEO_PATH = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("bad_apple.mp4")

TEMP_VIDEO = "temp_no_audio.mp4"
OUTPUT_VIDEO = f"{TILE_PATH.stem}_video.mp4"


# PROGRESS BAR
def show_progress(current: int, total: int, start_time: float, prefix: str = ""):
    if total <= 0:
        return
    percent = current / total * 100
    elapsed = time.time() - start_time
    speed = current / elapsed if elapsed > 1 else 0
    eta = (total - current) / speed if speed > 1 else 0

    if eta > 60:
        eta_str = f"{eta/60:.0f}m {eta%60:.0f}s"
    else:
        eta_str = f"{eta:.0f}s"

    bar_length = 30
    filled = int(bar_length * current / total)
    bar = "\u2588" * filled + "\u2591" * (bar_length - filled)

    sys.stdout.write(f"\r{prefix} [{bar}] {percent:5.1f}% | {current}/{total} | {speed:.0f} fps | ETA {eta_str}")
    sys.stdout.flush()


# ENCODER DETECTION
def detect_encoder() -> list:
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=3
        )
        encoders = result.stdout

        # 1. NVIDIA NVENC
        if "h264_nvenc" in encoders:
            print("\U0001f7e2 Using NVIDIA NVENC (GPU)")
            return [
                "-c:v", "h264_nvenc",
                "-preset", "p1",
                "-cq", "32",
                "-rc", "vbr_hq",
                "-b:v", "3M",
                "-maxrate", "5M",
                "-bufsize", "8M",
            ]

        # 2. AMD/Intel VAAPI
        if "h264_vaapi" in encoders:
            print("\U0001f7e2 Using VAAPI (AMD/Intel GPU)")
            return [
                "-vaapi_device", "/dev/dri/renderD128",
                "-c:v", "h264_vaapi",
                "-qp", "28",
                "-b:v", "3M",
                "-maxrate", "5M",
                "-bufsize", "8M",
            ]

    except Exception:
        pass

    # 3. CPU — оптимизированный libx264
    print("\U0001f7e1 Using libx264 (CPU) — optimised")
    return [
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-tune", "fastdecode",
        "-crf", "30",
        "-threads", "0",
        "-profile:v", "baseline",
        "-bufsize", "64M",
        "-maxrate", "20M",
    ]


# Поток-писатель в ffmpeg pipe
class FrameWriter:
    def __init__(self, process, max_queue=8):
        self.process = process
        self.queue = queue.Queue(maxsize=max_queue)
        self.error = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        try:
            while True:
                data = self.queue.get()
                if data is None:
                    break
                self.process.stdin.write(data)
            self.process.stdin.flush()
        except Exception as e:
            self.error = e

    def write(self, data: bytes):
        self.queue.put(data, timeout=300)

    def stop(self):
        self.queue.put(None)
        self._thread.join(timeout=10)


# MAIN
def main():
    print(f"\U0001f3af {TILE_PATH.name} + {VIDEO_PATH.name} → {OUTPUT_VIDEO}\n")

    for path, label in [(TILE_PATH, "Image"), (VIDEO_PATH, "Video")]:
        if not path.is_file():
            print(f"\u274c {label} not found: {path}")
            sys.exit(1)

    if not shutil.which("ffmpeg"):
        print("\u274c ffmpeg is not installed.")
        sys.exit(1)

    print("\U0001f4f7 Loading image...")
    try:
        image = Image.open(TILE_PATH).resize(
            (TILE_SIZE, TILE_SIZE), Image.Resampling.LANCZOS
        ).convert("RGB")
    except Exception as e:
        print(f"\u274c Failed to load image: {e}")
        sys.exit(1)
    tile_array = np.array(image)

    tile_bright = tile_array
    tile_dark = (tile_array * DARK_BRIGHTNESS).astype(np.uint8)

    tile_bright_5d = tile_bright.reshape(1, TILE_SIZE, 1, TILE_SIZE, 3)
    tile_dark_5d = tile_dark.reshape(1, TILE_SIZE, 1, TILE_SIZE, 3)

    print("\U0001f3ac Generating video...")
    cap = cv2.VideoCapture(str(VIDEO_PATH))
    if not cap.isOpened():
        print(f"\u274c Could not open video: {VIDEO_PATH}")
        sys.exit(1)
    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps <= 0:
        fps = 30.0
    frame_width = GRID_WIDTH * TILE_SIZE
    frame_height = GRID_HEIGHT * TILE_SIZE
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

    if total_frames <= 0:
        print("\u274c Could not read video frames.")
        cap.release()
        sys.exit(1)

    encoder_args = detect_encoder()

    ffmpeg_command = [
        "ffmpeg", "-y",
        "-f", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", f"{frame_width}x{frame_height}",
        "-r", str(fps),
        "-i", "-",
        *encoder_args,
        "-pix_fmt", "yuv420p",
        TEMP_VIDEO,
    ]

    ffmpeg_process = subprocess.Popen(
        ffmpeg_command,
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    writer = FrameWriter(ffmpeg_process)

    frame_count = 0
    start_time = time.time()
    encode_failed = False

    try:
        while True:
            success, frame = cap.read()
            if not success:
                break

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (GRID_WIDTH, GRID_HEIGHT), interpolation=cv2.INTER_AREA)

            _, binary = cv2.threshold(small, 127, 255, cv2.THRESH_BINARY)
            mask = (binary == 255)
            mask_5d = mask.reshape(GRID_HEIGHT, 1, GRID_WIDTH, 1, 1)

            mosaic_5d = np.where(mask_5d, tile_bright_5d, tile_dark_5d)
            mosaic_frame = mosaic_5d.reshape(frame_height, frame_width, 3)

            writer.write(mosaic_frame.tobytes())

            frame_count += 1
            if frame_count % 50 == 0:
                show_progress(frame_count, total_frames, start_time, "   ")

    except queue.Full:
        encode_failed = True
        error = ffmpeg_process.stderr.read().decode()[-500:]
        print(f"\n\u274c Pipe full — ffmpeg can't keep up:\n{error}")
        print("💡 Try: reduce GRID_WIDTH/GRID_HEIGHT/TILE_SIZE in CONFIGURATION")

    except BrokenPipeError:
        encode_failed = True
        error = ffmpeg_process.stderr.read().decode()[-500:]
        print(f"\n\u274c ffmpeg pipe broken:\n{error}")

    except Exception as e:
        encode_failed = True
        print(f"\n\u274c Unexpected error: {e}")

    finally:
        writer.stop()
        cap.release()
        try:
            ffmpeg_process.stdin.close()
        except OSError:
            pass
        ffmpeg_process.wait()

    if encode_failed:
        sys.exit(1)

    if writer.error:
        print(f"\n\u274c Writer error: {writer.error}")
        sys.exit(1)

    show_progress(frame_count, total_frames, start_time, "   ")

    if ffmpeg_process.returncode != 0:
        error_message = ffmpeg_process.stderr.read().decode()[-500:]
        print(f"\n\u274c ffmpeg encoding error: {error_message}")
        sys.exit(1)

    elapsed = time.time() - start_time
    print(f"\n\u2705 Video generated in {elapsed:.0f} seconds")

    print("\U0001f3b5 Adding audio...")
    audio_command = [
        "ffmpeg", "-y",
        "-i", TEMP_VIDEO,
        "-i", str(VIDEO_PATH),
        "-c:v", "copy",
        "-c:a", "aac",
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-shortest",
        OUTPUT_VIDEO,
    ]

    try:
        subprocess.run(audio_command, check=True, capture_output=True)
        Path(TEMP_VIDEO).unlink(missing_ok=True)
        file_size = Path(OUTPUT_VIDEO).stat().st_size / (1024 * 1024)
        print(f"\n\u2705 Done! {OUTPUT_VIDEO} ({file_size:.0f} MB)")

    except subprocess.CalledProcessError as error:
        stderr_text = error.stderr.decode()[:300] if error.stderr else "unknown error"
        print(f"\n\u274c Audio error: {stderr_text}")
        print(f"Video without audio saved as: {TEMP_VIDEO}")


if __name__ == "__main__":
    main()