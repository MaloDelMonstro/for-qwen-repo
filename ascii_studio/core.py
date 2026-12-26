"""Ядро ASCII Studio: загрузка медиа, конвертация в ASCII-кадры, рендер и сохранение.

Модуль не зависит от Qt и может использоваться из командной строки:

    python -m ascii_studio.core input.jpg out.png --cols 120
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Iterator, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------------------
# Наборы символов (от тёмного к светлому)
# ---------------------------------------------------------------------------

CHARSETS = {
    "Standard": "$@B%8&WM#*oahkbdpqwmZO0QLCJUYXzcvunxrjft/\\|()1{}[]?-_+~<>i!lI;:,\"^`'. ",
    "Classic":  "@%#*+=-:. ",
    "Blocks":   " .:-=+*#%@",
    "Detailed": "M8WQO0GKZYXJVLcftij1xvqpnmlharkdpgPDbUyCAFTESRHz43o9e6s2750-3><}{]/\\|?*+;:,.^_`~'\"!()i ",
    "Simple":   "#+-. ",
    "Binary":   "01",
    "Braille-ish": "@#S%?*+;:,. ",
}

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tiff",
                    ".tif", ".ppm", ".pgm", ".pbm", ".jpx", ".jp2"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".gif",
                    ".flv", ".wmv", ".mpg", ".mpeg", ".ogv", ".3gp"}


def find_ffmpeg() -> Optional[str]:
    """Найти исполняемый ffmpeg: сначала в PATH, затем imageio-ffmpeg."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def find_ffprobe() -> Optional[str]:
    exe = shutil.which("ffprobe")
    if exe:
        return exe
    ff = find_ffmpeg()
    if ff:
        probe = os.path.join(os.path.dirname(ff), "ffprobe")
        if os.path.isfile(probe):
            return probe
    # imageio-ffmpeg содержит только ffmpeg — получим fps через сам ffmpeg
    return None


# ---------------------------------------------------------------------------
# Параметры
# ---------------------------------------------------------------------------

@dataclass
class AsciiParams:
    charset: str = "Standard"
    cols: int = 120                # ширина в символах
    color: bool = True             # цветной режим (truecolor / ANSI)
    brightness: float = 1.0        # 0.5..2.0
    contrast: float = 1.0          # 0.5..2.0
    invert: bool = False           # инвертировать яркость
    edge_mode: bool = False        # режим контуров (яркость -> границы)
    aspect: float = 0.55           # высота строк относительно ширины символа
    bg: tuple = (0, 0, 0)          # фон для растра
    fg_default: tuple = (240, 240, 240)


@dataclass
class OverlayText:
    """Пользовательский текст поверх ASCII-картинки."""
    text: str = ""
    x_frac: float = 0.5            # доля ширины
    y_frac: float = 0.5            # доля высоты
    size_frac: float = 0.08        # размер шрифта как доля высоты кадра
    color: tuple = (255, 255, 0)
    align: str = "center"          # left / center / right
    valign: str = "middle"         # top / middle / bottom
    outline: bool = True
    enabled: bool = True
    anchor_frame: int = -1         # -1 = на всех кадрах (для видео)


@dataclass
class Project:
    source_path: str = ""
    kind: str = "image"            # image | video | blank
    params: AsciiParams = field(default_factory=AsciiParams)
    overlays: list = field(default_factory=list)   # [OverlayText]
    fps: float = 25.0              # исходный fps видео (или желаемый для экспорта)
    duration: float = 0.0          # длительность видео, сек
    frame_count: int = 0           # количество ASCII-кадров при текущих cols/fps
    _frames: Optional[list] = field(default=None, repr=False)

    # -- кэш -------------------------------------------------------------
    def invalidate(self):
        self._frames = None
        self.frame_count = 0


# ---------------------------------------------------------------------------
# Загрузка источника
# ---------------------------------------------------------------------------

def load_image(path: str) -> Image.Image:
    img = Image.open(path)
    img.load()
    return img.convert("RGB")


def video_info(path: str, ff: str) -> dict:
    """Информация о видео через ffprobe либо парсинг вывода ffmpeg."""
    probe = find_ffprobe()
    if probe:
        try:
            out = subprocess.run(
                [probe, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=r_frame_rate,width,height,nb_frames",
                 "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1", path],
                capture_output=True, text=True, timeout=30).stdout
            kv = {}
            for line in out.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    kv[k.strip()] = v.strip()

            def _fps(s):
                if not s or s == "0":
                    return 25.0
                if "/" in s:
                    a, b = s.split("/")
                    b = float(b) or 1.0
                    return float(a) / b
                return float(s)

            return {"fps": _fps(kv.get("r_frame_rate", "25")),
                    "width": int(kv.get("width", 0) or 0),
                    "height": int(kv.get("height", 0) or 0),
                    "duration": float(kv.get("duration", 0) or 0)}
        except Exception:
            pass
    # fallback: ffmpeg -i
    try:
        err = subprocess.run([ff, "-i", path], capture_output=True,
                             text=True).stderr
        import re
        m = re.search(r"([\d.]+)\s+fps", err)
        d = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", err)
        dur = 0.0
        if d:
            dur = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))
        return {"fps": float(m.group(1)) if m else 25.0,
                "width": 0, "height": 0, "duration": dur}
    except Exception:
        return {"fps": 25.0, "width": 0, "height": 0, "duration": 0.0}


def iter_video_frames(path: str, ff: str, target_fps: float,
                      max_frames: int = 0) -> Iterator[Image.Image]:
    """Декодировать видео в поток PIL-кадров с частотой target_fps."""
    with tempfile.NamedTemporaryFile(suffix=".raw", delete=False) as tf:
        raw_path = tf.name
    try:
        cmd = [ff, "-y", "-v", "error", "-i", path,
               "-vf", f"fps={max(1, round(target_fps))}", "-pix_fmt", "rgb24",
               "-f", "rawvideo", raw_path]
        if max_frames:
            cmd = cmd[:3] + ["-frames:v", str(max_frames)] + cmd[3:]
        subprocess.run(cmd, check=True, capture_output=True)

        # размеры первого кадра возьмём из ffprobe/ffmpeg
        info = video_info(path, ff)
        w, h = info["width"], info["height"]
        if not (w and h):
            # достать из png-снимка
            snap = os.path.splitext(raw_path)[0] + "_snap.png"
            subprocess.run([ff, "-y", "-v", "error", "-i", path, "-frames:v", "1",
                            snap], check=True, capture_output=True)
            with Image.open(snap) as im:
                w, h = im.size
            os.remove(snap)

        frame_bytes = w * h * 3
        n = min(os.path.getsize(raw_path) // frame_bytes,
                max_frames if max_frames else 1 << 30)
        with open(raw_path, "rb") as f:
            for _ in range(n):
                buf = f.read(frame_bytes)
                if len(buf) < frame_bytes:
                    break
                arr = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
                yield Image.fromarray(arr, "RGB")
    finally:
        try:
            os.remove(raw_path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Конвертация одного кадра в ASCII
# ---------------------------------------------------------------------------

def frame_to_ascii(img: Image.Image, p: AsciiParams) -> tuple:
    """Вернуть (rows, cells) где rows — список строк текста,
    cells — массив (H, W, 3) цветов каждого символа (или None)."""
    chars = CHARSETS.get(p.charset, CHARSETS["Standard"])
    lut = np.array(list(chars.encode("latin-1", "replace")), dtype=np.uint8)
    n = len(lut)

    src_w, src_h = img.size
    cols = max(8, int(p.cols))
    # p.aspect — отношение высоты строки к ширине символа;
    # rows = cols * (h/w) / aspect даёт правильное сохранение пропорций
    rows = max(4, int(round(cols * (src_h / max(src_w, 1)) / max(p.aspect, 0.1))))

    small = img.resize((cols, rows), Image.BILINEAR).convert("L")
    gray = np.asarray(small, dtype=np.float32)

    # яркость/контраст
    gray = (gray - 127.5) * p.contrast + 127.5
    gray = np.clip(gray * p.brightness, 0, 255)

    if p.edge_mode:
        gx = np.zeros_like(gray)
        gy = np.zeros_like(gray)
        gx[:, 1:] = gray[:, 1:] - gray[:, :-1]
        gy[1:, :] = gray[1:, :] - gray[:-1, :]
        mag = np.sqrt(gx * gx + gy * gy)
        mx = mag.max() or 1.0
        gray = 255.0 - mag / mx * 255.0  # тёмные линии на светлом -> далее invert решает

    idx = ((gray / 255.0) * (n - 1)).astype(np.int32)
    if p.invert:
        idx = (n - 1) - idx

    cell_arr = lut[idx]
    rows_txt = [line.tobytes().decode("latin-1", "replace") for line in cell_arr]

    colors = None
    if p.color:
        rgb = np.asarray(img.resize((cols, rows), Image.BILINEAR).convert("RGB"),
                         dtype=np.float32)
        lum_ref = gray / 255.0                       # яркость пикселя (после правок)
        lum_sym = idx.astype(np.float32) / max(n - 1, 1)
        scale = np.clip(lum_sym / np.maximum(lum_ref, 1e-3), 0.0, 1.6)[..., None]
        colors = np.clip(rgb * scale, 0, 255).astype(np.uint8)

    return rows_txt, colors


def ascii_to_ansi(rows: list, colors: Optional[np.ndarray],
                  p: AsciiParams) -> str:
    """Текстовый вывод с ANSI truecolor-кодами — для .txt/.ans/.nfo."""
    out_lines = []
    bg = "\x1b[48;2;%d;%d;%dm" % tuple(int(v) for v in p.bg)
    for r, line in enumerate(rows):
        if colors is None:
            fg = "\x1b[38;2;%d;%d;%dm" % tuple(int(v) for v in p.fg_default)
            out_lines.append(bg + fg + line + "\x1b[0m")
            continue
        parts = [bg]
        prev = None
        for c, ch in enumerate(line):
            col = (tuple(int(v) for v in colors[r, c]) if c < colors.shape[1]
                   else tuple(int(v) for v in p.fg_default))
            if col != prev:
                parts.append("\x1b[38;2;%d;%d;%dm" % col)
                prev = col
            parts.append(ch)
        parts.append("\x1b[0m")
        out_lines.append("".join(parts))
    return "\n".join(out_lines) + "\n"


def render_overlays_qimage(img: Image.Image, overlays: list,
                           current_frame: int = -1) -> Image.Image:
    """Наложить пользовательские тексты на уже готовый растр (для видео-экспорта)."""
    from PIL import ImageDraw as _ID
    if not overlays:
        return img
    draw = _ID.Draw(img)
    W, H = img.size
    for ov in overlays:
        if not ov.enabled or not ov.text:
            continue
        if ov.anchor_frame >= 0 and current_frame != ov.anchor_frame:
            continue
        fsize = max(10, int(H * ov.size_frac))
        ofont = load_font(fsize)
        lines = ov.text.split("\n")
        widths, heights = [], []
        for ln in lines:
            bb = draw.textbbox((0, 0), ln or " ", font=ofont)
            widths.append(bb[2] - bb[0])
            heights.append(bb[3] - bb[1])
        tw = max(widths) if widths else 0
        gap = max(2, fsize // 5)
        th = sum(heights) + (len(lines) - 1) * gap
        cx, cy = W * ov.x_frac, H * ov.y_frac
        x = cx - (tw / 2 if ov.align == "center" else tw if ov.align == "right" else 0)
        y = cy - (th / 2 if ov.valign == "middle" else th if ov.valign == "bottom" else 0)
        col = tuple(int(v) for v in ov.color)
        yy = y
        for i_ln, ln in enumerate(lines):
            wln = widths[i_ln]
            xx = x + (0 if ov.align == "left" else
                      (tw - wln) / 2 if ov.align == "center" else tw - wln)
            if ov.outline:
                off = max(1, fsize // 14)
                for dx in (-off, 0, off):
                    for dy in (-off, 0, off):
                        if dx or dy:
                            draw.text((xx + dx, yy + dy), ln, font=ofont, fill=(0, 0, 0))
            draw.text((xx, yy), ln, font=ofont, fill=col)
            yy += heights[i_ln] + gap
    return img


# ---------------------------------------------------------------------------
# Рендер ASCII-кадра в растр (PNG/JPEG/видео)
# ---------------------------------------------------------------------------

_FONT_CANDIDATES = [
    "DejaVuSansMono.ttf", "DejaVuSansMono-Bold.ttf", "LiberationMono-Regular.ttf",
    "FreeMono.ttf", "UbuntuMono-R.ttf", "NotoSansMono-Regular.ttf",
]


def find_mono_font(size: int) -> Optional[str]:  # pragma: no cover (compat)
    return None


def load_font(size: int, path: Optional[str] = None) -> ImageFont.ImageFont:
    from PIL import ImageFont as IF
    if path and os.path.isfile(path):
        try:
            return IF.truetype(path, size)
        except Exception:
            pass
    # поиск по системе
    try:
        out = subprocess.run(["fc-match", "-f", "%{file}", "monospace"],
                             capture_output=True, text=True, timeout=5)
        path = out.stdout.strip()
        if path and os.path.isfile(path):
            return IF.truetype(path, size)
    except Exception:
        pass
    for root in ("/usr/share/fonts", "/usr/local/share/fonts"):
        for dirpath, _, files in os.walk(root):
            for f in files:
                if f in _FONT_CANDIDATES:
                    try:
                        return IF.truetype(os.path.join(dirpath, f), size)
                    except Exception:
                        continue
    for name in _FONT_CANDIDATES:
        try:
            return IF.truetype(name, size)
        except Exception:
            pass
    return IF.load_default()


def render_frame(rows: list, colors: Optional[np.ndarray], p: AsciiParams,
                 overlays: list, pixel_size: int = 12,
                 current_frame: int = -1,
                 font_path: Optional[str] = None) -> Image.Image:
    """Нарисовать ASCII-кадр (и пользовательские тексты) как PIL-изображение."""
    if not rows:
        # пустой холст: только пользовательские надписи
        img = Image.new("RGB", (960, 540), tuple(int(v) for v in p.bg))
        return render_overlays_qimage(img, overlays, current_frame)
    ncol = max(len(r) for r in rows)
    nrow = len(rows)

    font = load_font(pixel_size, font_path)
    # метрики моноширинного шрифта
    ascent, descent = font.getmetrics() if hasattr(font, "getmetrics") else (pixel_size, 3)
    cw = max(1, int(round(pixel_size * 0.62)))
    lh = ascent + descent + 2

    W = ncol * cw + 8
    H = nrow * lh + 8
    img = Image.new("RGB", (W, H), tuple(int(v) for v in p.bg))
    draw = ImageDraw.Draw(img)

    default_fg = tuple(int(v) for v in p.fg_default)
    for r, line in enumerate(rows):
        y = 4 + r * lh
        if colors is None:
            draw.text((4, y), line, font=font, fill=default_fg)
            continue
        # группировка подряд идущих одинаковых цветов для скорости
        c = 0
        n = len(line)
        while c < n:
            col = tuple(int(v) for v in colors[r, c])
            e = c + 1
            while e < n and tuple(int(v) for v in colors[r, e]) == col:
                e += 1
            draw.text((4 + c * cw, y), line[c:e], font=font, fill=col)
            c = e

    # --- пользовательские надписи ---------------------------------------
    for ov in overlays:
        if not ov.enabled or not ov.text:
            continue
        if ov.anchor_frame >= 0 and current_frame != ov.anchor_frame:
            continue
        fsize = max(10, int(H * ov.size_frac))
        ofont = load_font(fsize)
        lines = ov.text.split("\n")
        widths, heights = [], []
        for ln in lines:
            bb = draw.textbbox((0, 0), ln or " ", font=ofont)
            widths.append(bb[2] - bb[0])
            heights.append(bb[3] - bb[1])
        tw = max(widths) if widths else 0
        gap = max(2, fsize // 5)
        th = sum(heights) + (len(lines) - 1) * gap
        cx = W * ov.x_frac
        cy = H * ov.y_frac
        x = cx - (tw / 2 if ov.align == "center" else tw if ov.align == "right" else 0)
        y = cy - (th / 2 if ov.valign == "middle" else th if ov.valign == "bottom" else 0)
        col = tuple(int(v) for v in ov.color)
        yy = y
        for i_ln, ln in enumerate(lines):
            wln = widths[i_ln]
            xx = x + (0 if ov.align == "left" else
                      (tw - wln) / 2 if ov.align == "center" else tw - wln)
            if ov.outline:
                off = max(1, fsize // 14)
                for dx in (-off, 0, off):
                    for dy in (-off, 0, off):
                        if dx or dy:
                            draw.text((xx + dx, yy + dy), ln, font=ofont, fill=(0, 0, 0))
            draw.text((xx, yy), ln, font=ofont, fill=col)
            yy += heights[i_ln] + gap
    return img


# ---------------------------------------------------------------------------
# Экспорт
# ---------------------------------------------------------------------------

def save_text(path: str, content: str):
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def save_image(path: str, img: Image.Image, quality: int = 92):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".jpg", ".jpeg"):
        img.convert("RGB").save(path, "JPEG", quality=quality)
    elif ext == ".webp":
        img.save(path, "WEBP", quality=quality)
    else:
        img.save(path)


def export_video(png_dir: str, out_path: str, fps: float, ff: str,
                 crf: int = 23, codec: str = "libx264"):
    pattern = os.path.join(png_dir, "frame_%05d.png")
    cmd = [ff, "-y", "-v", "error", "-framerate", str(fps), "-i", pattern,
           "-c:v", codec, "-pix_fmt", "yuv420p", "-crf", str(crf), out_path]
    if codec == "gif":
        cmd = [ff, "-y", "-v", "error", "-framerate", str(fps), "-i", pattern,
               "-vf", "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
               out_path]
    subprocess.run(cmd, check=True, capture_output=True)


def open_video_writer(out_path: str, fps: float, ff: str, size: tuple,
                      crf: int = 23):
    """Записать кадры RGB через pipe в ffmpeg. Возвращает (proc, write_fn, close_fn)."""
    w, h = size
    w -= w % 2
    h -= h % 2
    ext = os.path.splitext(out_path)[1].lower()
    codec_args = ["-c:v", "mpeg4", "-q:v", "5"] if ext == ".avi" else \
                 ["-c:v", "libx264", "-preset", "fast", "-crf", str(crf)]
    proc = subprocess.Popen(
        [ff, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{w}x{h}", "-framerate", str(fps), "-i", "-"] + codec_args +
        ["-pix_fmt", "yuv420p", out_path],
        stdin=subprocess.PIPE)

    def write(arr: np.ndarray):
        if arr.shape[1] != w or arr.shape[0] != h:
            from PIL import Image as _I
            arr = np.asarray(_I.fromarray(arr).resize((w, h)))
        proc.stdin.write(arr.astype(np.uint8).tobytes())

    def close():
        try:
            proc.stdin.close()
        except Exception:
            pass
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg завершился с кодом {rc}")

    return proc, write, close


# ---------------------------------------------------------------------------
# Высокоуровневые операции
# ---------------------------------------------------------------------------

def convert_project_frame(project: Project, index: int = 0) -> tuple:
    """Вернуть (rows, colors) для кадра index проекта."""
    p = project.params
    if project.kind == "image":
        img = load_image(project.source_path)
        return frame_to_ascii(img, p)
    if project.kind == "blank":
        return [], None
    frames = _get_video_ascii(project)
    if not frames:
        return [], None
    i = max(0, min(index, len(frames) - 1))
    return frames[i]


_cached_key = None
_cached_frames = None


def _get_video_ascii(project: Project) -> list:
    global _cached_key, _cached_frames
    key = (project.source_path, project.params.charset, project.params.cols,
           project.params.color, project.params.brightness, project.params.contrast,
           project.params.invert, project.params.edge_mode, project.fps)
    if _cached_frames is not None and _cached_key == key:
        return _cached_frames
    ff = find_ffmpeg()
    if not ff:
        raise RuntimeError("Не найден ffmpeg для чтения видео")
    frames = []
    for img in iter_video_frames(project.source_path, ff, project.fps):
        frames.append(frame_to_ascii(img, project.params))
    _cached_key, _cached_frames = key, frames
    return frames


def clear_cache():
    global _cached_key, _cached_frames
    _cached_key = _cached_frames = None


def make_blank_project(text: str = "") -> Project:
    pr = Project(kind="blank")
    pr.overlays.append(OverlayText(text=text))
    return pr


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _cli():  # pragma: no cover
    import argparse
    ap = argparse.ArgumentParser(description="Конвертер в ASCII (CLI)")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--cols", type=int, default=120)
    ap.add_argument("--charset", default="Standard", choices=list(CHARSETS))
    ap.add_argument("--no-color", action="store_true")
    args = ap.parse_args()

    p = AsciiParams(charset=args.charset, cols=args.cols, color=not args.no_color)
    ext = os.path.splitext(args.output)[1].lower()
    if ext in (".txt", ".ans"):
        img = load_image(args.input)
        rows, colors = frame_to_ascii(img, p)
        txt = ascii_to_ansi(rows, colors, p) if ext == ".ans" else "\n".join(rows)
        save_text(args.output, txt)
    else:
        img = load_image(args.input)
        rows, colors = frame_to_ascii(img, p)
        render_frame(rows, colors, p, []).save(args.output)
    print("Saved:", args.output)


if __name__ == "__main__":  # pragma: no cover
    _cli()
