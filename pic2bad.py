import glob
import math
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

# CONFIGURATION
DEFAULT_TILE_SIZE = 32
DEFAULT_GRID_WIDTH = 80
DEFAULT_GRID_HEIGHT = 60
DEFAULT_DARK_BRIGHTNESS = 0.12


# CLI PARSING
def _parse_int(name: str, value: str, minimum: int = 1) -> int:
    try:
        result = int(value)
    except ValueError:
        print(f"\u274c Invalid value for {name}: {value!r} (expected integer)")
        sys.exit(1)
    if result < minimum:
        print(f"\u274c {name} must be >= {minimum}, got {result}")
        sys.exit(1)
    return result


def _parse_float(name: str, value: str, minimum: float = 0.0,
                 maximum: float = 1.0) -> float:
    try:
        result = float(value)
    except ValueError:
        print(f"\u274c Invalid value for {name}: {value!r} (expected number)")
        sys.exit(1)
    if not (minimum <= result <= maximum):
        print(f"\u274c {name} must be in [{minimum}, {maximum}], got {result}")
        sys.exit(1)
    if math.isnan(result) or math.isinf(result):
        print(f"\u274c {name} must be a finite number, got {result}")
        sys.exit(1)
    return result


def _parse_grid(value: str):
    if "x" not in value:
        print(f"\u274c --grid expects WxH format, got {value!r}")
        sys.exit(1)
    parts = value.split("x")
    if len(parts) != 2:
        print(f"\u274c --grid expects WxH format, got {value!r}")
        sys.exit(1)
    width = _parse_int("--grid width", parts[0])
    height = _parse_int("--grid height", parts[1])
    return width, height


def _flag_value(flag: str, default=None):
    """Return value following `flag` in argv, or `default`."""
    if flag not in sys.argv:
        return default
    idx = sys.argv.index(flag)
    if idx + 1 >= len(sys.argv):
        print(f"\u274c {flag} requires a value")
        sys.exit(1)
    return sys.argv[idx + 1]


def _parse_cli():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    no_audio = "--no-audio" in sys.argv or "-n" in sys.argv

    tile_size = DEFAULT_TILE_SIZE
    grid_width = DEFAULT_GRID_WIDTH
    grid_height = DEFAULT_GRID_HEIGHT
    dark_brightness = DEFAULT_DARK_BRIGHTNESS

    raw_tile = _flag_value("--tile")
    if raw_tile is not None:
        tile_size = _parse_int("--tile", raw_tile, minimum=2)

    raw_grid = _flag_value("--grid")
    if raw_grid is not None:
        grid_width, grid_height = _parse_grid(raw_grid)

    raw_brightness = _flag_value("--brightness")
    if raw_brightness is not None:
        dark_brightness = _parse_float("--brightness", raw_brightness,
                                       minimum=0.0, maximum=1.0)

    return {
        "args": args,
        "no_audio": no_audio,
        "tile_size": tile_size,
        "grid_width": grid_width,
        "grid_height": grid_height,
        "dark_brightness": dark_brightness,
    }


_CLI = _parse_cli()

TILE_PATH = Path(_CLI["args"][0]) if len(_CLI["args"]) > 0 else Path("image.jpg")
VIDEO_PATH = Path(_CLI["args"][1]) if len(_CLI["args"]) > 1 else Path("bad_apple.mp4")

TILE_SIZE = _CLI["tile_size"]
GRID_WIDTH = _CLI["grid_width"]
GRID_HEIGHT = _CLI["grid_height"]
DARK_BRIGHTNESS = _CLI["dark_brightness"]
_NO_AUDIO = _CLI["no_audio"]

TEMP_VIDEO = "temp_no_audio.mp4"
OUTPUT_VIDEO = f"{TILE_PATH.stem}_video.mp4"
OUTPUT_IMAGE = f"{TILE_PATH.stem}_from_{VIDEO_PATH.stem}_mosaic.png"

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp",
               ".tiff", ".tif", ".jp2", ".gif"}


def _is_image_input(path: Path) -> bool:
    if path.suffix.lower() == ".gif":
        try:
            with Image.open(path) as src:
                n = getattr(src, "n_frames", 1)
            return n <= 1
        except Exception:
            return False
    return path.suffix.lower() in _IMAGE_EXTS


# PROGRESS BAR
def show_progress(current: int, total: int, start_time: float, prefix: str = ""):
    elapsed = time.time() - start_time
    speed = current / elapsed if elapsed > 1 else 0

    if total <= 0:
        sys.stdout.write(
            f"\r{prefix} {current} frames | {speed:.0f} fps"
        )
        sys.stdout.flush()
        return

    percent = current / total * 100
    eta = (total - current) / speed if speed > 1 else 0

    if eta > 60:
        eta_str = f"{eta/60:.0f}m {eta%60:.0f}s"
    else:
        eta_str = f"{eta:.0f}s"

    bar_length = 30
    filled = int(bar_length * current / total)
    bar = "\u2588" * filled + "\u2591" * (bar_length - filled)

    sys.stdout.write(
        f"\r{prefix} [{bar}] {percent:5.1f}% | "
        f"{current}/{total} | {speed:.0f} fps | ETA {eta_str}"
    )
    sys.stdout.flush()


# ENCODER DETECTION
def has_nvidia_gpu() -> bool:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            name = result.stdout.strip().splitlines()[0]
            print(f"  -> Found NVIDIA GPU: {name}")
            return True
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    return False


def _vaapi_devices() -> list:
    return sorted(glob.glob("/dev/dri/renderD*"))


def has_vaapi_device() -> bool:
    devices = _vaapi_devices()
    if not devices:
        print("  -> No VAAPI device found (/dev/dri/renderD*)")
        return False

    device = devices[0]
    try:
        test = subprocess.run(
            ["ffmpeg", "-hide_banner", "-vaapi_device", device,
             "-f", "lavfi", "-i", "nullsrc=s=32x32:d=0.1",
             "-c:v", "h264_vaapi", "-qp", "28",
             "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if test.returncode == 0:
            print(f"  -> VAAPI device {device} works")
            return True
        last = test.stderr.strip().splitlines()[-1] if test.stderr else "unknown"
        print(f"  -> VAAPI device {device} failed: {last}")
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        print(f"  -> VAAPI device {device} error: {exc}")

    return False


def detect_encoder() -> tuple:
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        encoders = result.stdout

        if "h264_nvenc" in encoders and has_nvidia_gpu():
            print("\U0001f7e2 Using NVIDIA NVENC (GPU)")
            return [], [
                "-c:v", "h264_nvenc",
                "-preset", "p1",
                "-cq", "32",
                "-rc", "vbr_hq",
                "-b:v", "3M",
                "-maxrate", "5M",
                "-bufsize", "8M",
            ]

        if "h264_vaapi" in encoders and has_vaapi_device():
            device = _vaapi_devices()[0]
            print(f"\U0001f7e2 Using VAAPI (AMD/Intel GPU) on {device}")
            return ["-vaapi_device", device], [
                "-c:v", "h264_vaapi",
                "-qp", "28",
                "-b:v", "3M",
                "-maxrate", "5M",
                "-bufsize", "8M",
            ]

    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass

    print("\U0001f7e1 Using libx264 (CPU) - optimised")
    return [], [
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-tune", "fastdecode",
        "-crf", "30",
        "-threads", "0",
        "-profile:v", "baseline",
        "-bufsize", "64M",
        "-maxrate", "20M",
    ]


# AUDIO PROBE
def has_audio_stream(video_path: Path) -> bool:
    if not shutil.which("ffprobe"):
        return False
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=codec_type",
             "-of", "csv=p=0", str(video_path)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return bool(result.stdout.strip())
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False


# STDERR DRAIN
class StderrDrain:
    def __init__(self, stream, max_bytes=8192):
        self._stream = stream
        self._tail = bytearray()
        self._max_bytes = max_bytes
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        try:
            while True:
                chunk = self._stream.read1(4096)
                if not chunk:
                    break
                self._tail.extend(chunk)
                if len(self._tail) > self._max_bytes:
                    del self._tail[: len(self._tail) - self._max_bytes]
        except (OSError, ValueError):
            pass

    def tail(self) -> str:
        return bytes(self._tail).decode(errors="replace")


# FRAME WRITER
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
        except (BrokenPipeError, OSError, ValueError) as exc:
            self.error = exc

    def write(self, data: bytes):
        self.queue.put(data, timeout=10)

    def stop(self):
        try:
            self.queue.put(None, timeout=2)
        except queue.Full:
            pass
        self._thread.join(timeout=5)


# OUTPUT HELPERS
def _print_done(path: str):
    size = Path(path).stat().st_size
    if size < 1024 * 1024:
        size_str = f"{size / 1024:.0f} KB"
    else:
        size_str = f"{size / (1024 * 1024):.1f} MB"
    print(f"\n\u2705 Done! {path} ({size_str})")


# IMAGE MODE
def _render_single_image(target_path: Path, tile_bright_5d, tile_dark_5d):
    frame_width = GRID_WIDTH * TILE_SIZE
    frame_height = GRID_HEIGHT * TILE_SIZE

    print(f"\U0001f5bc\ufe0f  Rendering single-image mosaic...")
    start_time = time.time()
    frame = cv2.imread(str(target_path), cv2.IMREAD_COLOR)
    if frame is None:
        try:
            with Image.open(target_path) as src:
                pil_img = src.convert("RGB")
            frame = np.array(pil_img)[:, :, ::-1].copy()
        except Exception as exc:
            print(f"\u274c Could not read image: {exc}")
            sys.exit(1)

    try:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(
            gray, (GRID_WIDTH, GRID_HEIGHT),
            interpolation=cv2.INTER_AREA,
        )
        _, binary = cv2.threshold(small, 127, 255, cv2.THRESH_BINARY)
    except cv2.error as exc:
        print(f"\u274c Image processing failed: {exc}")
        sys.exit(1)

    mask = binary == 255
    mask_5d = mask.reshape(GRID_HEIGHT, 1, GRID_WIDTH, 1, 1)
    mosaic_5d = np.where(mask_5d, tile_bright_5d, tile_dark_5d)
    mosaic_frame = np.ascontiguousarray(
        mosaic_5d.reshape(frame_height, frame_width, 3)
    )

    rgb_frame = cv2.cvtColor(mosaic_frame, cv2.COLOR_RGB2BGR)
    if not cv2.imwrite(str(OUTPUT_IMAGE), rgb_frame,
                       [cv2.IMWRITE_PNG_COMPRESSION, 6]):
        print(f"\u274c Failed to write output image: {OUTPUT_IMAGE}")
        sys.exit(1)

    elapsed = time.time() - start_time
    print(f"\n\u2705 Mosaic generated in {elapsed:.1f} seconds")
    _print_done(OUTPUT_IMAGE)


# MAIN
def main():
    mode_tag = " [no-audio]" if _NO_AUDIO else ""
    print(f"\U0001f3af {TILE_PATH.name} + {VIDEO_PATH.name} -> {OUTPUT_VIDEO}{mode_tag}")
    print(f"   tile={TILE_SIZE}px  grid={GRID_WIDTH}x{GRID_HEIGHT}  "
          f"brightness={DARK_BRIGHTNESS:.2f}\n")

    for path, label in [(TILE_PATH, "Image"), (VIDEO_PATH, "Video")]:
        if not path.is_file():
            print(f"\u274c {label} not found: {path}")
            sys.exit(1)

    if not shutil.which("ffmpeg"):
        print("\u274c ffmpeg is not installed.")
        sys.exit(1)

    print("\U0001f4f7 Loading image...")
    try:
        resampling = getattr(Image, "Resampling", Image).LANCZOS
        with Image.open(TILE_PATH) as src:
            image = src.convert("RGB").resize((TILE_SIZE, TILE_SIZE), resampling)
    except Exception as e:
        print(f"\u274c Failed to load image: {e}")
        sys.exit(1)
    tile_array = np.asarray(image, dtype=np.uint8)

    tile_dark = np.round(tile_array * DARK_BRIGHTNESS).astype(np.uint8)

    tile_bright_5d = tile_array.reshape(1, TILE_SIZE, 1, TILE_SIZE, 3)
    tile_dark_5d = tile_dark.reshape(1, TILE_SIZE, 1, TILE_SIZE, 3)

    if _is_image_input(VIDEO_PATH):
        print(f"\U0001f5bc\ufe0f  Detected single image input: {VIDEO_PATH.name}")
        _render_single_image(VIDEO_PATH, tile_bright_5d, tile_dark_5d)
        return

    print("\U0001f3ac Generating video...")
    cap = cv2.VideoCapture(str(VIDEO_PATH))
    try:
        if not cap.isOpened():
            print(f"\u274c Could not open video: {VIDEO_PATH}")
            sys.exit(1)
        fps = cap.get(cv2.CAP_PROP_FPS)
        if (not isinstance(fps, (int, float))
                or math.isnan(fps) or math.isinf(fps) or fps <= 0):
            print("  -> Warning: invalid FPS reported, falling back to 30 fps")
            fps = 30.0
        frame_width = GRID_WIDTH * TILE_SIZE
        frame_height = GRID_HEIGHT * TILE_SIZE
        raw_frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        try:
            total_frames = int(raw_frames)
            if total_frames < 0:
                total_frames = 0
        except (ValueError, TypeError, OverflowError):
            total_frames = 0
        if total_frames == 0:
            print("  -> Stream mode: frame count unknown, will read until EOF")

        global_args, codec_args = detect_encoder()

        ffmpeg_command = [
            "ffmpeg", "-y",
            *global_args,
            "-f", "rawvideo",
            "-pix_fmt", "rgb24",
            "-s", f"{frame_width}x{frame_height}",
            "-r", str(fps),
            "-i", "-",
            *codec_args,
            "-pix_fmt", "yuv420p",
            TEMP_VIDEO,
        ]

        ffmpeg_process = None
        writer = None
        stderr_drain = None
        try:
            ffmpeg_process = subprocess.Popen(
                ffmpeg_command,
                stdin=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            stderr_drain = StderrDrain(ffmpeg_process.stderr)
            writer = FrameWriter(ffmpeg_process)
        except OSError as exc:
            print(f"\n\u274c Failed to start ffmpeg: {exc}")
            sys.exit(1)

        frame_count = 0
        start_time = time.time()
        encode_failed = False

        try:
            while True:
                try:
                    success, frame = cap.read()
                except cv2.error as exc:
                    print(f"\n\u26a0\ufe0f  Frame {frame_count} read error: {exc}, skipping")
                    continue
                if not success or frame is None:
                    break

                try:
                    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                    small = cv2.resize(
                        gray, (GRID_WIDTH, GRID_HEIGHT),
                        interpolation=cv2.INTER_AREA,
                    )
                    _, binary = cv2.threshold(small, 127, 255, cv2.THRESH_BINARY)
                except cv2.error as exc:
                    print(f"\n\u26a0\ufe0f  Frame {frame_count} decode error: {exc}, skipping")
                    continue

                mask = binary == 255
                mask_5d = mask.reshape(GRID_HEIGHT, 1, GRID_WIDTH, 1, 1)

                mosaic_5d = np.where(mask_5d, tile_bright_5d, tile_dark_5d)
                mosaic_frame = np.ascontiguousarray(
                    mosaic_5d.reshape(frame_height, frame_width, 3)
                )

                writer.write(mosaic_frame.tobytes())

                frame_count += 1
                if frame_count % 50 == 0:
                    show_progress(frame_count, total_frames, start_time, "   ")

                if writer.error is not None:
                    encode_failed = True
                    print(f"\n\u274c Writer error: {writer.error}")
                    break

                if ffmpeg_process.poll() is not None:
                    encode_failed = True
                    print(f"\n\u274c ffmpeg exited early "
                          f"(code {ffmpeg_process.returncode})")
                    break

        except KeyboardInterrupt:
            encode_failed = True
            print("\n\n\u274c Interrupted by user")

        except queue.Full:
            encode_failed = True
            print("\n\u274c Pipe full - ffmpeg can't keep up")
            print("    Try: reduce GRID_WIDTH/GRID_HEIGHT/TILE_SIZE in CONFIGURATION")

        finally:
            if writer is not None:
                writer.stop()
            if ffmpeg_process is not None:
                try:
                    ffmpeg_process.stdin.close()
                except OSError:
                    pass
                try:
                    ffmpeg_process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    ffmpeg_process.terminate()
                    try:
                        ffmpeg_process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        ffmpeg_process.kill()
                        ffmpeg_process.wait()

        if encode_failed:
            if stderr_drain is not None:
                err_tail = stderr_drain.tail()
                if err_tail.strip():
                    print(f"  ffmpeg stderr (tail):\n{err_tail[-500:]}")
            sys.exit(1)

        if frame_count == 0:
            print("\n\u274c No frames were decoded from the input.")
            print("    If this is a static image, the script should have entered image mode;")
            print("    if it didn't, the file may be corrupted or in an unsupported format.")
            sys.exit(1)

        show_progress(frame_count, total_frames, start_time, "   ")

        if ffmpeg_process.returncode != 0:
            err_tail = stderr_drain.tail()
            print(f"\n\u274c ffmpeg encoding error:\n{err_tail[-500:]}")
            sys.exit(1)

        elapsed = time.time() - start_time
        print(f"\n\u2705 Video generated in {elapsed:.0f} seconds")
    finally:
        cap.release()

    audio_present = has_audio_stream(VIDEO_PATH)

    if _NO_AUDIO:
        print("\U0001f507 No-audio mode - skipping mux step")
        shutil.move(TEMP_VIDEO, OUTPUT_VIDEO)
        _print_done(OUTPUT_VIDEO)
        return

    if not audio_present:
        print("\u26a0\ufe0f  Source video has no audio - skipping mux step")
        shutil.move(TEMP_VIDEO, OUTPUT_VIDEO)
        _print_done(OUTPUT_VIDEO)
        return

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
        subprocess.run(audio_command, check=True, capture_output=True, timeout=600)
        Path(TEMP_VIDEO).unlink(missing_ok=True)
        _print_done(OUTPUT_VIDEO)

    except subprocess.TimeoutExpired:
        print("\n\u274c Audio muxing timed out after 10 minutes")
        print(f"Video without audio saved as: {TEMP_VIDEO}")
        sys.exit(1)

    except KeyboardInterrupt:
        print("\n\u274c Interrupted during audio mux")
        Path(OUTPUT_VIDEO).unlink(missing_ok=True)
        print(f"Video without audio saved as: {TEMP_VIDEO}")
        sys.exit(1)

    except subprocess.CalledProcessError as error:
        stderr_text = (error.stderr.decode(errors="replace")[-500:]
                       if error.stderr else "unknown error")
        print(f"\n\u274c Audio error: {stderr_text}")
        print(f"Video without audio saved as: {TEMP_VIDEO}")
        sys.exit(1)


if __name__ == "__main__":
    main()
