import math
import shutil
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

try:
    import tkinter as tk
    from tkinter import filedialog
except ImportError:
    tk = None
    filedialog = None

# ==========================================
# CHANNEL & SLEEK PILL SETTINGS
# ==========================================
BASE_DIR = Path(__file__).resolve().parent
LOGO_FILE = BASE_DIR / "channels4_profile.jpg"
OUT_DIR = BASE_DIR / "overlays"

SCROLL_WORDS = [
    "Like",
    "Share",
    "Comment",
    "Subscribe",
    "Daily Food",
]

FPS = 30
HOLD_SEC = 0.55        # Pause on each crisp word
SCROLL_SEC = 0.40      # Smooth wheel roll between words
INTRO_SEC = 0.40       # Slide/fade-in
OUTRO_SEC = 0.45       # Slide/fade-out

# Slim, high-res capsule pill (2x supersampled for razor-sharp edges & text)
OUT_W, OUT_H = 1200, 260
SCALE = 2

ACCENT_RED = (212, 32, 39)      # Matches Daily Food border
ACCENT_ORANGE = (249, 115, 22)  # Matches Daily Food flame


def resolve_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def find_logo_path() -> Path | None:
    for candidate in (LOGO_FILE, OUT_DIR / "channels4_profile.jpg"):
        if candidate.exists():
            return candidate
    if tk is not None and filedialog is not None:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        picked = filedialog.askopenfilename(
            title="Select channels4_profile.jpg (Channel Logo)",
            filetypes=[("Images", "*.jpg *.jpeg *.png *.webp")],
        )
        root.destroy()
        return Path(picked) if picked else None
    return None


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"]
        if bold else
        ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf"]
    )
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def smootherstep(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return (u ** 3) * (u * (u * 6.0 - 15.0) + 10.0)


def build_crisp_circular_logo(logo_path: Path | None, diameter: int) -> Image.Image:
    """Builds a circular logo at final 1x output size with subtle sharpening to prevent softness."""
    canvas = Image.new("RGBA", (diameter, diameter), (0, 0, 0, 0))
    if logo_path and logo_path.exists():
        img = Image.open(logo_path).convert("RGBA")
        side = min(img.size)
        left = (img.width - side) // 2
        top = (img.height - side) // 2
        img = img.crop((left, top, left + side, top + side)).resize(
            (diameter, diameter), Image.Resampling.LANCZOS
        )
        # Light unsharp mask keeps small YouTube avatars crisp
        r, g, b, a = img.split()
        rgb = Image.merge("RGB", (r, g, b)).filter(
            ImageFilter.UnsharpMask(radius=1.2, percent=135, threshold=2)
        )
        img = Image.merge("RGBA", (*rgb.split(), a))

        # Anti-aliased circular mask (rendered at 2x then downsampled)
        mask_hi = Image.new("L", (diameter * 2, diameter * 2), 0)
        ImageDraw.Draw(mask_hi).ellipse((2, 2, diameter * 2 - 3, diameter * 2 - 3), fill=255)
        mask = mask_hi.resize((diameter, diameter), Image.Resampling.LANCZOS)
        canvas.paste(img, (0, 0), mask)
    else:
        draw = ImageDraw.Draw(canvas)
        draw.ellipse((2, 2, diameter - 3, diameter - 3), fill=(255, 255, 255, 255), outline=(*ACCENT_RED, 255), width=5)
        f = load_font(int(diameter * 0.30), bold=True)
        draw.text((diameter * 0.22, diameter * 0.32), "DF", font=f, fill=(*ACCENT_RED, 255))
    return canvas


def draw_right_arrow(draw: ImageDraw.ImageDraw, x: float, cy: float, size: float, color: tuple):
    lw = max(6, int(size * 0.14))
    x0, x1 = x, x + size
    draw.line((x0, cy, x1 - lw * 0.4, cy), fill=color, width=lw)
    head = size * 0.42
    draw.line((x1 - head, cy - head * 0.85, x1, cy), fill=color, width=lw)
    draw.line((x1 - head, cy + head * 0.85, x1, cy), fill=color, width=lw)


def compute_scroll_position(t: float) -> float:
    t_scroll = max(0.0, t - INTRO_SEC)
    step_dur = HOLD_SEC + SCROLL_SEC
    max_idx = len(SCROLL_WORDS) - 1

    step = int(t_scroll // step_dur)
    if step >= max_idx:
        return float(max_idx)

    local = t_scroll - (step * step_dur)
    if local <= HOLD_SEC:
        return float(step)

    return float(step) + smootherstep((local - HOLD_SEC) / SCROLL_SEC)


def make_word_sprite(text: str, font: ImageFont.FreeTypeFont, color: tuple) -> Image.Image:
    dummy = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bbox = dummy.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x, pad_y = 28 * SCALE, 28 * SCALE
    sprite = Image.new("RGBA", (tw + pad_x * 2, th + pad_y * 2), (0, 0, 0, 0))
    ImageDraw.Draw(sprite).text((pad_x - bbox[0], pad_y - bbox[1]), text, font=font, fill=color)
    return sprite


def render_frame(
    t: float,
    total_dur: float,
    logo_1x: Image.Image,
    word_sprites: list[tuple[Image.Image, Image.Image]],
) -> Image.Image:
    W, H = OUT_W * SCALE, OUT_H * SCALE

    if t < INTRO_SEC:
        vis = smootherstep(t / INTRO_SEC)
    elif t > total_dur - OUTRO_SEC:
        vis = 1.0 - smootherstep((t - (total_dur - OUTRO_SEC)) / OUTRO_SEC)
    else:
        vis = 1.0

    # 1. Render sleek pill + Blur Text Scroller at 2x resolution
    card_hi = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cdraw = ImageDraw.Draw(card_hi)

    margin = 14 * SCALE
    pill_h = H - margin * 2
    radius = pill_h // 2

    # Translucent dark charcoal pill with thin crimson accent border
    cdraw.rounded_rectangle(
        (margin, margin, W - margin, H - margin),
        radius=radius,
        fill=(16, 18, 24, 218),
        outline=(*ACCENT_RED, 185),
        width=3 * SCALE,
    )

    # Subtle divider line after logo
    div_x = 252 * SCALE
    cdraw.line((div_x, 48 * SCALE, div_x, H - 48 * SCALE), fill=(255, 255, 255, 36), width=2 * SCALE)

    # Accent ring behind logo (pulses gently on "Subscribe" and "Daily Food")
    pos = compute_scroll_position(t)
    near_cta = max(0.0, 1.0 - min(abs(pos - 3.0), abs(pos - 4.0)) * 2.0)

    logo_cx_1x = 14 + (OUT_H - 28) // 2
    logo_cy_1x = OUT_H // 2
    ring_r = (logo_1x.width // 2 + 5) * SCALE + int(near_cta * 3 * SCALE)
    ring_alpha = int(120 + near_cta * 130)
    cdraw.ellipse(
        (
            logo_cx_1x * SCALE - ring_r,
            logo_cy_1x * SCALE - ring_r,
            logo_cx_1x * SCALE + ring_r,
            logo_cy_1x * SCALE + ring_r,
        ),
        outline=(*ACCENT_ORANGE, ring_alpha),
        width=3 * SCALE,
    )

    # 2. Blur Text Scroller Wheel (rendered at 2x so active text is razor-sharp)
    scroller = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(scroller)

    center_y = H / 2.0
    arrow_x = 290 * SCALE
    text_left_x = 368 * SCALE
    row_spacing = 94.0 * SCALE

    arrow_col = (*ACCENT_ORANGE, 255) if near_cta > 0.4 else (255, 255, 255, 255)
    draw_right_arrow(sdraw, arrow_x, center_y, size=44 * SCALE, color=arrow_col)

    n_words = len(SCROLL_WORDS)
    for k in range(-2, n_words + 2):
        word_idx = k % n_words
        delta = k - pos
        if abs(delta) > 1.85:
            continue

        white_sp, accent_sp = word_sprites[word_idx]
        sprite = accent_sp if (word_idx == 3 and abs(delta) < 0.35) else white_sp
        dist = abs(delta)

        w_img = sprite
        # Skip blur/resize/rotate completely when word is centered so it stays 100% sharp
        if dist > 0.03:
            scale = max(0.76, 1.0 - dist * 0.11)
            if scale < 0.995:
                w_img = w_img.resize(
                    (max(1, int(w_img.width * scale)), max(1, int(w_img.height * scale))),
                    Image.Resampling.LANCZOS,
                )
            angle_deg = -delta * 7.0
            if abs(angle_deg) > 0.25:
                w_img = w_img.rotate(angle_deg, resample=Image.Resampling.BICUBIC, expand=True)

            blur_r = min(6.5 * SCALE, (dist ** 1.35) * 3.0 * SCALE)
            if blur_r > 0.5:
                w_img = w_img.filter(ImageFilter.GaussianBlur(radius=blur_r))

            opacity = max(0.0, 1.0 - (dist / 1.85) ** 1.15)
            if opacity < 0.99:
                r, g, b, a = w_img.split()
                a = a.point(lambda p: int(p * opacity))
                w_img = Image.merge("RGBA", (r, g, b, a))

        px = int(text_left_x + (dist ** 2) * 10.0 * SCALE) - (28 * SCALE)
        py = int(center_y + delta * row_spacing - w_img.height / 2.0)
        scroller.alpha_composite(w_img, (px, py))

    # Clip scroller cleanly inside the capsule pill
    clip_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(clip_mask).rounded_rectangle(
        (div_x + 4 * SCALE, margin + 6 * SCALE, W - margin - 6 * SCALE, H - margin - 6 * SCALE),
        radius=radius - 6 * SCALE,
        fill=255,
    )
    sr, sg, sb, sa = scroller.split()
    sa = Image.composite(sa, Image.new("L", (W, H), 0), clip_mask)
    card_hi = Image.alpha_composite(card_hi, Image.merge("RGBA", (sr, sg, sb, sa)))

    # 3. Downsample 2x pill to crisp 1x, then paste sharpened 1x logo directly (no double-resampling)
    card_1x = card_hi.resize((OUT_W, OUT_H), Image.Resampling.LANCZOS)
    card_1x.alpha_composite(
        logo_1x,
        (logo_cx_1x - logo_1x.width // 2, logo_cy_1x - logo_1x.height // 2),
    )

    if vis < 0.999:
        cr, cg, cb, ca = card_1x.split()
        ca = ca.point(lambda p: int(p * vis))
        card_1x = Image.merge("RGBA", (cr, cg, cb, ca))

    frame = Image.new("RGBA", (OUT_W, OUT_H), (0, 0, 0, 0))
    y_shift = int((1.0 - vis) * 32)
    frame.alpha_composite(card_1x, (0, y_shift))
    return frame


def generate_overlays() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = resolve_ffmpeg()
    logo_path = find_logo_path()

    mov_path = OUT_DIR / "subscribe_overlay_transparent.mov"
    mp4_path = OUT_DIR / "subscribe_overlay_greenscreen.mp4"

    logo_1x = build_crisp_circular_logo(logo_path, diameter=172)
    word_font = load_font(78 * SCALE, bold=True)

    word_sprites = [
        (
            make_word_sprite(w, word_font, (255, 255, 255, 255)),
            make_word_sprite(w, word_font, (*ACCENT_ORANGE, 255)),
        )
        for w in SCROLL_WORDS
    ]

    total_dur = INTRO_SEC + (len(SCROLL_WORDS) - 1) * (HOLD_SEC + SCROLL_SEC) + 1.0 + OUTRO_SEC
    total_frames = int(round(total_dur * FPS))
    print(f"[OVERLAY] Rendering sleek 2x-supersampled pill ({total_frames} frames @ {OUT_W}x{OUT_H})...")

    cmd_mov = [
        ffmpeg_exe, "-y",
        "-f", "rawvideo", "-pix_fmt", "rgba",
        "-s", f"{OUT_W}x{OUT_H}", "-r", str(FPS),
        "-i", "pipe:0",
        "-c:v", "png", "-pix_fmt", "rgba",
        str(mov_path),
    ]
    proc = subprocess.Popen(cmd_mov, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    for f in range(total_frames):
        frame_img = render_frame(f / FPS, total_dur, logo_1x, word_sprites)
        proc.stdin.write(frame_img.tobytes())
    proc.stdin.close()
    proc.wait()

    cmd_mp4 = [
        ffmpeg_exe, "-y",
        "-f", "lavfi", "-i", f"color=c=0x00FF00:s={OUT_W}x{OUT_H}:r={FPS}:d={total_dur:.2f}",
        "-i", str(mov_path),
        "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
        str(mp4_path),
    ]
    subprocess.run(cmd_mp4, stderr=subprocess.DEVNULL, check=True)

    print(f"[DONE] Sleek transparent overlay (CapCut): {mov_path}")
    print(f"[DONE] Sleek green-screen overlay (VN):    {mp4_path}")


if __name__ == "__main__":
    generate_overlays()