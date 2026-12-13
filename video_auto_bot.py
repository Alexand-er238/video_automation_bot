import concurrent.futures
import json
import math
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, ttk
    from PIL import Image, ImageTk
except ImportError:
    tk = None
    filedialog = None
    ttk = None
    from PIL import Image
    ImageTk = None

import cv2
import numpy as np
import pycapcut as cc
from pycapcut import SEC, Timerange, ClipSettings
import pyautogui
import pyperclip

# ==========================================
# CONFIGURATION & PRESETS
# ==========================================
BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "bot_config.json"
STAGING_DIR = BASE_DIR / "vn_staging"
MUSIC_DIR = BASE_DIR / "music"
SFX_DIR = BASE_DIR / "sfx"          # Optional: drop whoosh.mp3 / shutter.mp3 here
OVERLAYS_DIR = BASE_DIR / "overlays"
CTA_OVERLAY_FILE = OVERLAYS_DIR / "subscribe_overlay_transparent.mov"
INTRO_VIDEO_STEM = "intro_vid"

SCAN_SUBFOLDERS = False
TARGET_FPS = 30
GOP_FRAMES = TARGET_FPS             # 1-second GOP alignment
MAX_WORKERS = min(4, max(1, (os.cpu_count() or 2)))

# VN CPU Speed Settings
VN_ENCODE_WORKERS = min(3, max(1, (os.cpu_count() or 2) // 2))
VN_X264_PRESET = "veryfast"         # ~2.5x faster than default 'medium' on CPU
VN_FAST_PHOTO_MODE = True           # Skips slow 1080p zoompan in VN (CapCut still gets C2 pan+zoom)

# CapCut Desktop -> Settings -> Project -> Save to
CAPCUT_DRAFTS_DIR = (
    Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    / "CapCut/User Data/Projects/com.lveditor.draft"
)

VN_APP_PATH = r"C:\Program Files\VN Video Editor\VN.exe"
AUTO_LAUNCH_VN_GUI = True

# Smooth Editing & Polish Toggles
AUTO_FILL_CANVAS = True
BLUR_BG_RATIO_THRESHOLD = 1.55           # Applies to Shortform if needed
PORTRAIT_TO_LANDSCAPE_MODE = "rotate_90" # "rotate_90" or "crop_fill"
PORTRAIT_ROTATE_DEG = 90.0               # 90.0 = clockwise, -90.0 = counter-clockwise
LONGFORM_VIDEO_SCALE = 1.77              # 177% scale for Longform videos
SHORTFORM_VIDEO_SCALE = 1.0              # 100% scale for Shortform videos
ENABLE_SMART_TRANSITIONS = True
ADD_DATE_CHAPTER_CARDS = True
ADD_INTRO_TITLE_CARD = True              # Adds a clean title card at start of curated sequence
EPISODE_TITLE_PREFIX = "Daily Food"
ENABLE_TRANSITION_SFX = True
ENABLE_STORYBOARD_PREVIEW = True
BURST_WINDOW_SEC = 600.0            # Deduplicate burst photos within 10 minutes
BURST_DHASH_THRESHOLD = 8           # Max Hamming distance (out of 64 bits) for burst match

# Audio settings (silent by default so you can add audio freely in CapCut/VN)
MUTE_ORIGINAL_VIDEO_AUDIO = True
AUTO_ADD_MUSIC = False
ENABLE_BEAT_SYNC = True
ANTICIPATORY_LEAD_SEC = 1.0 / TARGET_FPS
TARGET_LUFS = -14.0
DEAD_AIR_DB = -40.0
DEAD_AIR_MIN_SEC = 0.30

# Computational editing & topology rules
MAX_DWELL_SEC = 16.0
ACTION_OVERLAP_FRAMES = 3
JUMP_CUT_HIST_THRESHOLD = 0.22
SCENE_BOUNDARY_THRESHOLD = 0.45
JUMP_CUT_SCALE_BOOST = 0.22
MAX_LUMA_DELTA = 0.08
ENABLE_COLOR_MATCH = True

MAX_LONGFORM_SEC = 600.0            # 10 minutes hard cap (applies to chosen clips after intro_vid)
MAX_SHORTFORM_SEC = 180.0           # 3 minutes hard cap

STYLE_PRESETS = {
    "Cinematic Recap": {
        "desc": "Balanced 35% photos / 65% videos, longer detailed shot windows, steady pacing.",
        "photo_ratio": 0.35,
        "photo_dur_long": 4.5,
        "photo_dur_short": 2.2,
        "video_slice_long": 14.0,
        "video_slice_short": 6.5,
        "dissolve_gap_sec": 180.0,
        "chapter_gap_sec": 7200.0,
        "shortform_hook": False,
        "k_short": 0.05,
        "k_long": 0.022,
    },
    "Fast Reel": {
        "desc": "Crisp cuts, 1.5s high-action cold-open hook on Shortform, longer detailed clips, 30% photos.",
        "photo_ratio": 0.30,
        "photo_dur_long": 3.8,
        "photo_dur_short": 1.8,
        "video_slice_long": 11.0,
        "video_slice_short": 5.0,
        "dissolve_gap_sec": 450.0,
        "chapter_gap_sec": 7200.0,
        "shortform_hook": True,
        "k_short": 0.075,
        "k_long": 0.032,
    },
    "Photo-Heavy Slideshow": {
        "desc": "60% photos / 40% videos, gentle dissolves, relaxed viewing pace.",
        "photo_ratio": 0.60,
        "photo_dur_long": 4.8,
        "photo_dur_short": 2.4,
        "video_slice_long": 12.0,
        "video_slice_short": 5.5,
        "dissolve_gap_sec": 60.0,
        "chapter_gap_sec": 7200.0,
        "shortform_hook": False,
        "k_short": 0.04,
        "k_long": 0.018,
    },
}

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".jfif", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac"}

pyautogui.FAILSAFE = True

_CREATION_TIME_RE = re.compile(
    r"creation_time\s*:\s*([0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:?[0-9]{2})?)"
)
_FILENAME_DATETIME_RE = re.compile(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})[-_ ]?(\d{2})(\d{2})(\d{2})")
_FILENAME_DATE_RE = re.compile(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)")


@dataclass
class MediaClip:
    path: Path
    media_type: str                 # "image" or "video"
    raw_score: float
    norm_score: float
    start_sec: float
    duration_sec: float
    timestamp: float
    src_w: int = 1920
    src_h: int = 1080
    max_source_sec: float = 0.0
    source_fps: float = 30.0
    entropy: float = 5.0
    saliency_in: tuple[float, float] = (0.5, 0.5)
    saliency_out: tuple[float, float] = (0.5, 0.5)
    face_anchor: tuple[float, float] | None = None
    dhash: int = 0
    flow_vx_in: float = 0.0
    flow_vx_out: float = 0.0
    peak_motion_in: float = 0.0
    hist_in: np.ndarray | None = field(default=None, repr=False)
    hist_out: np.ndarray | None = field(default=None, repr=False)
    thumb_bgr: np.ndarray | None = field(default=None, repr=False)
    luma_y: float = 0.5
    cie_lab: tuple[float, float, float] = (50.0, 0.0, 0.0)
    lab_std_l: float = 15.0
    has_skin: bool = False
    # Post-sequence edit parameters
    scale_factor: float = 1.04
    crop_anchor: tuple[float, float] = (0.5, 0.5)
    eq_brightness: float = 0.0
    eq_contrast: float = 1.0
    transition_out: str = "hard_cut"
    transition_dur: float = 0.0
    fade_in_black: float = 0.0
    fade_out_black: float = 0.0
    is_new_day: bool = False
    is_hook: bool = False
    pan_dir: int = 1


def clone_clip(clip: MediaClip, **overrides) -> MediaClip:
    data = dict(clip.__dict__)
    data.update(overrides)
    return MediaClip(**data)


def find_intro_video() -> Path | None:
    """Finds intro_vid.<ext> inside BASE_DIR regardless of which media folder is selected."""
    for ext in (".mp4", ".mov", ".mkv", ".avi", ".m4v"):
        candidate = BASE_DIR / f"{INTRO_VIDEO_STEM}{ext}"
        if candidate.exists() and candidate.is_file():
            return candidate
    for f in sorted(BASE_DIR.iterdir()):
        if f.is_file() and f.stem.lower() == INTRO_VIDEO_STEM and f.suffix.lower() in VIDEO_EXTS:
            return f
    return None


def make_folder_slug(folder_path: Path) -> str:
    """Converts a media folder name into a safe CapCut draft name prefix."""
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", folder_path.name).strip(" .")
    return cleaned if cleaned else "Media"


# ==========================================
# DARK SLATE THEME & PERSISTENT CONFIG
# ==========================================
UI_THEME = {
    "bg": "#0F172A",           # Deep midnight slate canvas
    "card": "#1E293B",         # Elevated card surface
    "card_hover": "#263349",   # Subtle hover tint
    "card_active": "#172554",  # Selected preset card fill
    "border": "#334155",       # Muted slate border
    "accent": "#3B82F6",       # Primary action blue
    "accent_hover": "#2563EB",
    "success": "#10B981",      # Build green
    "success_hover": "#059669",
    "warm": "#F97316",         # Daily Food warm accent
    "text": "#F8FAFC",         # Primary crisp white
    "muted": "#94A3B8",        # Secondary label gray
    "danger": "#F87171",       # Warning/error coral
}


def load_bot_config() -> dict:
    defaults = {
        "preset_name": "Cinematic Recap",
        "use_capcut": True,
        "use_vn": False,
        "include_cta": True,
        "last_folder": str(Path.home() / "Pictures"),
    }
    if CONFIG_FILE.exists():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                defaults.update(saved)
        except Exception:
            pass
    return defaults


def save_bot_config(data: dict) -> None:
    try:
        CONFIG_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def _style_button(btn: "tk.Button", bg: str, hover_bg: str, fg: str = "#F8FAFC") -> None:
    btn.configure(
        bg=bg,
        fg=fg,
        activebackground=hover_bg,
        activeforeground=fg,
        relief="flat",
        bd=0,
        cursor="hand2",
    )
    btn.bind("<Enter>", lambda e: btn.configure(bg=hover_bg))
    btn.bind("<Leave>", lambda e: btn.configure(bg=bg))


# ==========================================
# STARTUP UI: PRESETS, TARGETS & STORYBOARD
# ==========================================
def select_preset_and_folder(initial_dir: Path | None = None) -> tuple[dict, Path | None, bool, bool, bool]:
    """Modern dark-slate setup window with clickable preset cards, saved defaults, and high-DPI auto-fit."""
    cfg_saved = load_bot_config()
    chosen_name = cfg_saved["preset_name"] if cfg_saved["preset_name"] in STYLE_PRESETS else "Cinematic Recap"
    use_capcut = bool(cfg_saved["use_capcut"])
    use_vn = bool(cfg_saved["use_vn"])
    include_cta = bool(cfg_saved["include_cta"])

    saved_path = Path(cfg_saved["last_folder"]) if cfg_saved.get("last_folder") else None
    if saved_path and saved_path.exists():
        start_dir = str(saved_path)
    elif initial_dir and initial_dir.exists():
        start_dir = str(initial_dir)
    else:
        start_dir = str(Path.home())

    if tk is not None:
        try:
            T = UI_THEME
            root = tk.Tk()
            root.title("Daily Food — Video Auto Bot")
            root.configure(bg=T["bg"])
            root.resizable(True, True)
            root.attributes("-topmost", True)

            selected_var = tk.StringVar(value=chosen_name)
            capcut_var = tk.BooleanVar(value=use_capcut)
            vn_var = tk.BooleanVar(value=use_vn)
            cta_var = tk.BooleanVar(value=include_cta)
            confirmed = {"ok": False}

            footer = tk.Frame(root, bg=T["bg"])
            footer.pack(side="bottom", fill="x", padx=24, pady=(8, 20))

            warn_label = tk.Label(root, text="", fg=T["danger"], bg=T["bg"], font=("Segoe UI", 8, "bold"))
            warn_label.pack(side="bottom", pady=(2, 0))

            def on_continue(event=None):
                if not capcut_var.get() and not vn_var.get():
                    warn_label.config(text="Select at least one editor target (CapCut or VN).")
                    return
                confirmed["ok"] = True
                root.quit()

            def on_cancel(event=None):
                confirmed["ok"] = False
                root.quit()

            primary_btn = tk.Button(
                footer,
                text="Select Media Folder  →",
                font=("Segoe UI", 10, "bold"),
                padx=18,
                pady=9,
                command=on_continue,
            )
            _style_button(primary_btn, T["accent"], T["accent_hover"])
            primary_btn.pack(side="left", fill="x", expand=True, padx=(0, 10))

            cancel_btn = tk.Button(
                footer,
                text="Cancel",
                font=("Segoe UI", 9),
                padx=16,
                pady=9,
                command=on_cancel,
            )
            _style_button(cancel_btn, T["card"], T["card_hover"], fg=T["muted"])
            cancel_btn.pack(side="right")

            header = tk.Frame(root, bg=T["bg"])
            header.pack(fill="x", padx=24, pady=(18, 10))

            title_row = tk.Frame(header, bg=T["bg"])
            title_row.pack(fill="x")
            tk.Label(
                title_row,
                text="VIDEO AUTO BOT",
                font=("Segoe UI", 14, "bold"),
                fg=T["text"],
                bg=T["bg"],
            ).pack(side="left")

            badge = tk.Label(
                title_row,
                text="  DAILY FOOD EDITION  ",
                font=("Segoe UI", 8, "bold"),
                fg="#FFFFFF",
                bg=T["warm"],
                pady=2,
            )
            badge.pack(side="left", padx=(10, 0))

            intro_found = find_intro_video()
            intro_note = f"Intro ready: {intro_found.name}" if intro_found else "No intro_vid found (optional)"
            tk.Label(
                header,
                text=f"Longform (16:9 • 10m) & Shortform (9:16 • 3m) Studio  •  {intro_note}",
                font=("Segoe UI", 8),
                fg=T["muted"],
                bg=T["bg"],
            ).pack(anchor="w", pady=(3, 0))

            tk.Label(
                root,
                text="EDITING STYLE PRESET",
                font=("Segoe UI", 8, "bold"),
                fg=T["muted"],
                bg=T["bg"],
            ).pack(anchor="w", padx=24, pady=(6, 6))

            preset_frame = tk.Frame(root, bg=T["bg"])
            preset_frame.pack(fill="x", padx=24)

            card_widgets: dict[str, tuple[tk.Frame, tk.Radiobutton, tk.Label]] = {}

            def refresh_preset_cards(*_):
                active = selected_var.get()
                for p_name, (box, rb, desc_lbl) in card_widgets.items():
                    is_sel = (p_name == active)
                    bg_col = T["card_active"] if is_sel else T["card"]
                    bd_col = T["accent"] if is_sel else T["border"]
                    box.configure(bg=bg_col, highlightbackground=bd_col, highlightcolor=bd_col)
                    rb.configure(bg=bg_col, activebackground=bg_col)
                    desc_lbl.configure(bg=bg_col, fg=T["text"] if is_sel else T["muted"])

            for name, cfg in STYLE_PRESETS.items():
                box = tk.Frame(
                    preset_frame,
                    bg=T["card"],
                    highlightthickness=1,
                    highlightbackground=T["border"],
                    padx=12,
                    pady=8,
                    cursor="hand2",
                )
                box.pack(fill="x", pady=4)

                rb = tk.Radiobutton(
                    box,
                    text=name,
                    variable=selected_var,
                    value=name,
                    font=("Segoe UI", 10, "bold"),
                    fg=T["text"],
                    bg=T["card"],
                    selectcolor=T["bg"],
                    activeforeground=T["text"],
                    activebackground=T["card"],
                    anchor="w",
                    cursor="hand2",
                    command=refresh_preset_cards,
                )
                rb.pack(fill="x")

                desc_lbl = tk.Label(
                    box,
                    text=cfg["desc"],
                    font=("Segoe UI", 8),
                    fg=T["muted"],
                    bg=T["card"],
                    anchor="w",
                    justify="left",
                    wraplength=460,
                    cursor="hand2",
                )
                desc_lbl.pack(fill="x", padx=(22, 0), pady=(1, 0))

                def make_card_click(n: str):
                    def _click(event=None):
                        selected_var.set(n)
                        refresh_preset_cards()
                    return _click

                box.bind("<Button-1>", make_card_click(name))
                desc_lbl.bind("<Button-1>", make_card_click(name))
                card_widgets[name] = (box, rb, desc_lbl)

            refresh_preset_cards()

            tk.Label(
                root,
                text="EXPORT TARGETS & BRANDING",
                font=("Segoe UI", 8, "bold"),
                fg=T["muted"],
                bg=T["bg"],
            ).pack(anchor="w", padx=24, pady=(12, 6))

            target_box = tk.Frame(
                root,
                bg=T["card"],
                highlightthickness=1,
                highlightbackground=T["border"],
                padx=12,
                pady=10,
            )
            target_box.pack(fill="x", padx=24)

            def make_styled_check(parent, text_str: str, var: "tk.BooleanVar", bold: bool = False):
                cb = tk.Checkbutton(
                    parent,
                    text=text_str,
                    variable=var,
                    font=("Segoe UI", 9, "bold" if bold else "normal"),
                    fg=T["text"],
                    bg=T["card"],
                    selectcolor=T["bg"],
                    activeforeground=T["text"],
                    activebackground=T["card"],
                    anchor="w",
                    cursor="hand2",
                )
                cb.pack(fill="x", pady=2)
                return cb

            make_styled_check(
                target_box,
                "CapCut Desktop Drafts  (Saved as <folder>_longform & <folder>_shortform)",
                capcut_var,
                bold=True,
            )
            make_styled_check(
                target_box,
                "VN Video Editor Staging  (Optional fast CPU pre-render)",
                vn_var,
                bold=False,
            )

            cta_status = "Ready" if CTA_OVERLAY_FILE.exists() else "Run Make_Overlay.bat first"
            make_styled_check(
                target_box,
                f"Daily Food Like / Share / Subscribe Overlay  ({cta_status})",
                cta_var,
                bold=False,
            )

            root.bind("<Return>", on_continue)
            root.bind("<Escape>", on_cancel)
            root.protocol("WM_DELETE_WINDOW", on_cancel)

            root.update_idletasks()
            req_w = max(560, root.winfo_reqwidth() + 24)
            req_h = root.winfo_reqheight() + 12
            pos_x = max(0, (root.winfo_screenwidth() - req_w) // 2)
            pos_y = max(0, (root.winfo_screenheight() - req_h) // 2)
            root.geometry(f"{req_w}x{req_h}+{pos_x}+{pos_y}")
            root.focus_force()

            root.mainloop()

            if not confirmed["ok"]:
                root.destroy()
                return STYLE_PRESETS[chosen_name], None, False, False, False

            chosen_name = selected_var.get()
            use_capcut = capcut_var.get()
            use_vn = vn_var.get()
            include_cta = cta_var.get()
            preset = STYLE_PRESETS[chosen_name]

            root.withdraw()
            selected = filedialog.askdirectory(
                parent=root,
                title=f"Select Media Folder ({chosen_name})",
                initialdir=start_dir,
                mustexist=True,
            ) if filedialog is not None else ""
            root.destroy()

            chosen_path = Path(selected) if selected else None
            save_bot_config({
                "preset_name": chosen_name,
                "use_capcut": use_capcut,
                "use_vn": use_vn,
                "include_cta": include_cta,
                "last_folder": str(chosen_path) if chosen_path else start_dir,
            })
            return preset, chosen_path, use_capcut, use_vn, include_cta
        except Exception as exc:
            print(f"[UI] Startup popup skipped ({exc}); using '{chosen_name}' with CapCut only.")

    preset = STYLE_PRESETS[chosen_name]
    manual = input("Paste the full folder path containing your photos/videos (or press Enter to cancel): ").strip().strip('"')
    return preset, (Path(manual) if manual else None), use_capcut, use_vn, include_cta


def preview_storyboard_gui(
    longform_clips: list[MediaClip],
    shortform_clips: list[MediaClip],
    target_label: str,
) -> tuple[list[MediaClip], list[MediaClip], bool]:
    if not ENABLE_STORYBOARD_PREVIEW or tk is None or ttk is None or ImageTk is None:
        return longform_clips, shortform_clips, True

    result = {"approved": False}
    state = {
        "longform": [[c, True] for c in longform_clips],
        "shortform": [[c, True] for c in shortform_clips],
    }

    try:
        T = UI_THEME
        root = tk.Tk()
        root.title(f"Storyboard Preview — {target_label}")
        root.configure(bg=T["bg"])
        root.geometry("880x640")
        root.attributes("-topmost", True)

        style = ttk.Style(root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Dark.TNotebook", background=T["bg"], borderwidth=0)
        style.configure(
            "Dark.TNotebook.Tab",
            background=T["card"],
            foreground=T["muted"],
            padding=[14, 7],
            font=("Segoe UI", 9, "bold"),
            borderwidth=0,
        )
        style.map(
            "Dark.TNotebook.Tab",
            background=[("selected", T["accent"])],
            foreground=[("selected", "#FFFFFF")],
        )
        style.configure("Dark.TFrame", background=T["bg"])
        style.configure(
            "Vertical.TScrollbar",
            background=T["card"],
            troughcolor=T["bg"],
            bordercolor=T["bg"],
            arrowcolor=T["muted"],
        )

        def on_build(event=None):
            result["approved"] = True
            root.destroy()

        def on_cancel(event=None):
            result["approved"] = False
            root.destroy()

        footer = tk.Frame(root, bg=T["bg"])
        footer.pack(side="bottom", fill="x", padx=18, pady=(6, 16))

        build_btn = tk.Button(
            footer,
            text=f"Build {target_label}  ✓",
            font=("Segoe UI", 10, "bold"),
            padx=22,
            pady=8,
            command=on_build,
        )
        _style_button(build_btn, T["success"], T["success_hover"])
        build_btn.pack(side="left", padx=(0, 10))

        cancel_btn = tk.Button(
            footer,
            text="Cancel",
            font=("Segoe UI", 9),
            padx=16,
            pady=8,
            command=on_cancel,
        )
        _style_button(cancel_btn, T["card"], T["card_hover"], fg=T["muted"])
        cancel_btn.pack(side="right")

        summary_label = tk.Label(root, text="", font=("Segoe UI", 9, "bold"), fg=T["text"], bg=T["bg"])
        summary_label.pack(side="bottom", pady=(2, 4))

        notebook = ttk.Notebook(root, style="Dark.TNotebook")
        notebook.pack(fill="both", expand=True, padx=18, pady=(14, 6))

        photo_refs: list[object] = []

        def update_summary():
            l_sel = [c for c, on in state["longform"] if on]
            s_sel = [c for c, on in state["shortform"] if on]
            l_dur = sum(c.duration_sec for c in l_sel)
            s_dur = sum(c.duration_sec for c in s_sel)
            summary_label.config(
                text=f"Longform: {len(l_sel)} clips ({l_dur:.1f}s / 600s)    •    "
                     f"Shortform: {len(s_sel)} clips ({s_dur:.1f}s / 180s)"
            )

        def build_tab(key: str, title: str):
            tab = ttk.Frame(notebook, style="Dark.TFrame")
            notebook.add(tab, text=title)

            bar = tk.Frame(tab, bg=T["bg"])
            bar.pack(fill="x", pady=(8, 4))

            def set_all(flag: bool):
                for entry in state[key]:
                    entry[1] = flag
                render_rows()
                update_summary()

            sel_all_btn = tk.Button(bar, text="Select All", font=("Segoe UI", 8, "bold"), padx=10, pady=3, command=lambda: set_all(True))
            _style_button(sel_all_btn, T["card"], T["card_hover"])
            sel_all_btn.pack(side="left", padx=(0, 6))

            clr_all_btn = tk.Button(bar, text="Clear All", font=("Segoe UI", 8), padx=10, pady=3, command=lambda: set_all(False))
            _style_button(clr_all_btn, T["card"], T["card_hover"], fg=T["muted"])
            clr_all_btn.pack(side="left")

            canvas = tk.Canvas(tab, bg=T["bg"], highlightthickness=0)
            scrollbar = ttk.Scrollbar(tab, orient="vertical", command=canvas.yview, style="Vertical.TScrollbar")
            inner = tk.Frame(canvas, bg=T["bg"])
            inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
            canvas.create_window((0, 0), window=inner, anchor="nw")
            canvas.configure(yscrollcommand=scrollbar.set)

            canvas.pack(side="left", fill="both", expand=True)
            scrollbar.pack(side="right", fill="y")

            def _on_mousewheel(event):
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
            canvas.bind_all("<MouseWheel>", _on_mousewheel)

            def render_rows():
                for child in inner.winfo_children():
                    child.destroy()

                entries = state[key]
                for idx, item in enumerate(entries):
                    clip, is_on = item
                    row_bg = T["card"] if is_on else "#131B2E"
                    row = tk.Frame(
                        inner,
                        bg=row_bg,
                        highlightthickness=1,
                        highlightbackground=T["border"],
                        padx=8,
                        pady=6,
                    )
                    row.pack(fill="x", padx=(0, 6), pady=4)

                    var = tk.BooleanVar(value=is_on)

                    def make_toggle(i, v):
                        def _cb():
                            entries[i][1] = v.get()
                            render_rows()
                            update_summary()
                        return _cb

                    cb = tk.Checkbutton(
                        row,
                        variable=var,
                        bg=row_bg,
                        selectcolor=T["bg"],
                        activebackground=row_bg,
                        cursor="hand2",
                        command=make_toggle(idx, var),
                    )
                    cb.pack(side="left", padx=(2, 8))

                    if clip.thumb_bgr is not None:
                        rgb = cv2.cvtColor(clip.thumb_bgr, cv2.COLOR_BGR2RGB)
                        pil_im = Image.fromarray(rgb).resize((112, 63), Image.Resampling.LANCZOS)
                        tk_im = ImageTk.PhotoImage(pil_im)
                        photo_refs.append(tk_im)
                        thumb_lbl = tk.Label(row, image=tk_im, bg=T["border"], bd=1)
                        thumb_lbl.pack(side="left", padx=(0, 10))

                    ts_str = datetime.fromtimestamp(clip.timestamp).strftime("%Y-%m-%d %H:%M")
                    tags = []
                    if clip.is_hook:
                        tags.append("HOOK")
                    if clip.face_anchor:
                        tags.append("FACE")
                    if clip.transition_out != "hard_cut":
                        tags.append(clip.transition_out.replace("_", " ").upper())
                    badge_str = f"  [{' • '.join(tags)}]" if tags else ""

                    info_text = (
                        f"#{idx + 1:02d}  {clip.path.name}{badge_str}\n"
                        f"{clip.media_type.upper()}  •  {clip.duration_sec:.2f}s  •  {ts_str}  •  {clip.src_w}×{clip.src_h}"
                    )
                    tk.Label(
                        row,
                        text=info_text,
                        justify="left",
                        anchor="w",
                        font=("Segoe UI", 9),
                        fg=T["text"] if is_on else T["muted"],
                        bg=row_bg,
                    ).pack(side="left", fill="x", expand=True)

                    def make_move(i, delta):
                        def _mv():
                            j = i + delta
                            if 0 <= j < len(entries):
                                entries[i], entries[j] = entries[j], entries[i]
                                render_rows()
                                update_summary()
                        return _mv

                    btn_box = tk.Frame(row, bg=row_bg)
                    btn_box.pack(side="right", padx=4)
                    up_btn = tk.Button(btn_box, text="▲", width=3, font=("Segoe UI", 8, "bold"), command=make_move(idx, -1))
                    dn_btn = tk.Button(btn_box, text="▼", width=3, font=("Segoe UI", 8, "bold"), command=make_move(idx, 1))
                    _style_button(up_btn, T["card_hover"], T["accent"])
                    _style_button(dn_btn, T["card_hover"], T["accent"])
                    up_btn.pack(side="left", padx=2)
                    dn_btn.pack(side="left", padx=2)

            render_rows()

        build_tab("shortform", "  Shortform (Max 3m)  ")
        build_tab("longform", "  Longform (Max 10m)  ")
        update_summary()

        root.bind("<Return>", on_build)
        root.bind("<Escape>", on_cancel)
        root.protocol("WM_DELETE_WINDOW", on_cancel)
        root.mainloop()
    except Exception as exc:
        print(f"[UI] Storyboard preview unavailable ({exc}); proceeding directly to build.")
        return longform_clips, shortform_clips, True

    if not result["approved"]:
        return [], [], False

    return [c for c, on in state["longform"] if on], [c for c, on in state["shortform"] if on], True


# ==========================================
# UTILITY, TIMESTAMP & COLOR SCIENCE HELPERS
# ==========================================
def resolve_ffmpeg_exe() -> str | None:
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        return None


def parse_timestamp_from_filename(file_path: Path) -> float | None:
    name = file_path.stem
    match_dt = _FILENAME_DATETIME_RE.search(name)
    if match_dt:
        try:
            y, mo, d, h, mi, s = map(int, match_dt.groups())
            return datetime(y, mo, d, h, mi, s).timestamp()
        except ValueError:
            pass

    match_d = _FILENAME_DATE_RE.search(name)
    if match_d:
        try:
            y, mo, d = map(int, match_d.groups())
            return datetime(y, mo, d, 12, 0, 0).timestamp()
        except ValueError:
            pass
    return None


def get_photo_timestamp(img_path: Path) -> float:
    try:
        with Image.open(img_path) as img:
            exif = img.getexif()
            if exif:
                exif_ifd = exif.get_ifd(0x8769)
                for raw_val in (exif_ifd.get(36867), exif_ifd.get(36868), exif.get(306)):
                    if isinstance(raw_val, str) and raw_val.strip():
                        clean = raw_val.strip().split("\x00", 1)[0]
                        try:
                            return datetime.strptime(clean, "%Y:%m:%d %H:%M:%S").timestamp()
                        except ValueError:
                            continue
    except Exception:
        pass
    fn_ts = parse_timestamp_from_filename(img_path)
    return fn_ts if fn_ts is not None else img_path.stat().st_mtime


def get_video_timestamp(vid_path: Path, ffmpeg_exe: str | None) -> float:
    if ffmpeg_exe:
        try:
            result = subprocess.run(
                [ffmpeg_exe, "-i", str(vid_path)],
                capture_output=True,
                text=True,
                timeout=8,
            )
            match = _CREATION_TIME_RE.search(result.stderr or "")
            if match:
                raw_ts = match.group(1).strip()
                if raw_ts.endswith("Z"):
                    raw_ts = raw_ts[:-1] + "+00:00"
                return datetime.fromisoformat(raw_ts).timestamp()
        except Exception:
            pass
    fn_ts = parse_timestamp_from_filename(vid_path)
    return fn_ts if fn_ts is not None else vid_path.stat().st_mtime


def compute_dhash(gray_frame: np.ndarray) -> int:
    resized = cv2.resize(gray_frame, (9, 8), interpolation=cv2.INTER_AREA)
    diff = resized[:, 1:] > resized[:, :-1]
    val = 0
    for bit in diff.ravel():
        val = (val << 1) | int(bit)
    return val


def hamming_distance(h1: int, h2: int) -> int:
    return (h1 ^ h2).bit_count()


def detect_face_anchor(gray_frame: np.ndarray, cascade_path: str | None) -> tuple[float, float] | None:
    if not cascade_path:
        return None
    try:
        clf = cv2.CascadeClassifier(cascade_path)
        if clf.empty():
            return None
        h, w = gray_frame.shape[:2]
        scale = 320.0 / max(1, max(h, w))
        small = cv2.resize(gray_frame, (max(32, int(w * scale)), max(32, int(h * scale)))) if scale < 1.0 else gray_frame
        sh, sw = small.shape[:2]
        faces = clf.detectMultiScale(small, scaleFactor=1.15, minNeighbors=4, minSize=(24, 24))
        if len(faces) == 0:
            return None
        fx, fy, fw, fh = max(faces, key=lambda r: r[2] * r[3])
        cx = (fx + fw * 0.5) / float(sw)
        cy = (fy + fh * 0.42) / float(sh)
        return (round(cx, 4), round(cy, 4))
    except Exception:
        return None


def compute_bt709_luminance(bgr_frame: np.ndarray) -> float:
    b = bgr_frame[..., 0].astype(np.float32)
    g = bgr_frame[..., 1].astype(np.float32)
    r = bgr_frame[..., 2].astype(np.float32)
    return round(float(np.mean((0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0)), 4)


def compute_cie_lab_and_skin(bgr_frame: np.ndarray) -> tuple[tuple[float, float, float], float, bool]:
    lab_cv = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2LAB).astype(np.float32)
    mean, std = cv2.meanStdDev(lab_cv)
    l_star = float(mean[0][0]) * (100.0 / 255.0)
    a_star = float(mean[1][0]) - 128.0
    b_star = float(mean[2][0]) - 128.0
    l_std = float(std[0][0]) * (100.0 / 255.0)

    hsv = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2HSV)
    mask = (
        (hsv[..., 0] >= 7) & (hsv[..., 0] <= 18) &
        (hsv[..., 1] >= 40) & (hsv[..., 1] <= 175) &
        (hsv[..., 2] >= 60) & (hsv[..., 2] <= 240)
    )
    skin_ratio = float(np.count_nonzero(mask)) / max(1.0, float(mask.size))
    return (round(l_star, 3), round(a_star, 3), round(b_star, 3)), round(l_std, 3), (skin_ratio >= 0.04)


def ciede2000(lab1: tuple[float, float, float], lab2: tuple[float, float, float]) -> float:
    L1, a1, b1 = lab1
    L2, a2, b2 = lab2
    C1, C2 = math.hypot(a1, b1), math.hypot(a2, b2)
    C_bar = 0.5 * (C1 + C2)
    C_bar7 = C_bar ** 7
    G = 0.5 * (1.0 - math.sqrt(C_bar7 / (C_bar7 + 25.0 ** 7))) if C_bar > 0 else 0.0

    a1_p, a2_p = (1.0 + G) * a1, (1.0 + G) * a2
    C1_p, C2_p = math.hypot(a1_p, b1), math.hypot(a2_p, b2)
    h1_p = math.degrees(math.atan2(b1, a1_p)) % 360.0 if C1_p > 1e-6 else 0.0
    h2_p = math.degrees(math.atan2(b2, a2_p)) % 360.0 if C2_p > 1e-6 else 0.0

    dL_p, dC_p = L2 - L1, C2_p - C1_p
    if C1_p * C2_p <= 1e-9:
        dh_p = 0.0
    elif abs(h2_p - h1_p) <= 180.0:
        dh_p = h2_p - h1_p
    elif (h2_p - h1_p) > 180.0:
        dh_p = (h2_p - h1_p) - 360.0
    else:
        dh_p = (h2_p - h1_p) + 360.0

    dH_p = 2.0 * math.sqrt(C1_p * C2_p) * math.sin(math.radians(dh_p * 0.5))
    L_bar_p, C_bar_p = 0.5 * (L1 + L2), 0.5 * (C1_p + C2_p)

    if C1_p * C2_p <= 1e-9:
        h_bar_p = h1_p + h2_p
    elif abs(h1_p - h2_p) <= 180.0:
        h_bar_p = 0.5 * (h1_p + h2_p)
    elif (h1_p + h2_p) < 360.0:
        h_bar_p = 0.5 * (h1_p + h2_p + 360.0)
    else:
        h_bar_p = 0.5 * (h1_p + h2_p - 360.0)

    T = (
        1.0
        - 0.17 * math.cos(math.radians(h_bar_p - 30.0))
        + 0.24 * math.cos(math.radians(2.0 * h_bar_p))
        + 0.32 * math.cos(math.radians(3.0 * h_bar_p + 6.0))
        - 0.20 * math.cos(math.radians(4.0 * h_bar_p - 63.0))
    )
    d_theta = 30.0 * math.exp(-(((h_bar_p - 275.0) / 25.0) ** 2))
    C_bar_p7 = C_bar_p ** 7
    R_C = 2.0 * math.sqrt(C_bar_p7 / (C_bar_p7 + 25.0 ** 7)) if C_bar_p > 0 else 0.0
    L_term = (L_bar_p - 50.0) ** 2
    S_L = 1.0 + (0.015 * L_term) / math.sqrt(20.0 + L_term)
    S_C = 1.0 + 0.045 * C_bar_p
    S_H = 1.0 + 0.015 * C_bar_p * T
    R_T = -math.sin(math.radians(2.0 * d_theta)) * R_C

    return math.sqrt(
        (dL_p / S_L) ** 2 + (dC_p / S_C) ** 2 + (dH_p / S_H) ** 2 + R_T * (dC_p / S_C) * (dH_p / S_H)
    )


def compute_hsv_hist(bgr_frame: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [24, 24], [0, 180, 0, 256])
    cv2.normalize(hist, hist, 0, 1, cv2.NORM_MINMAX)
    return hist.astype(np.float32)


def compute_saliency_centroid(gray_frame: np.ndarray) -> tuple[float, float]:
    gx = cv2.Sobel(gray_frame, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray_frame, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    sal = cv2.GaussianBlur(mag, (9, 9), 0)
    total = float(np.sum(sal))
    if total < 1e-5:
        return (0.5, 0.5)
    h, w = sal.shape
    ys, xs = np.mgrid[0:h, 0:w]
    cx = float(np.sum(xs * sal) / total) / max(1.0, float(w))
    cy = float(np.sum(ys * sal) / total) / max(1.0, float(h))
    return (round(cx, 4), round(cy, 4))


def compute_frame_entropy(gray_frame: np.ndarray) -> float:
    hist = cv2.calcHist([gray_frame], [0], None, [256], [0, 256]).ravel()
    probs = hist / max(1.0, float(hist.sum()))
    probs = probs[probs > 0]
    shannon = float(-np.sum(probs * np.log2(probs)))
    edges = cv2.Canny(gray_frame, 80, 160)
    edge_ratio = float(np.count_nonzero(edges)) / max(1.0, float(edges.size))
    return round(min(10.0, shannon + edge_ratio * 4.0), 3)


def snap_to_thirds_or_golden(anchor: tuple[float, float], blend: float = 0.35) -> tuple[float, float]:
    grid = (0.333, 0.382, 0.618, 0.667)
    ax, ay = anchor
    near_x = min(grid, key=lambda g: abs(g - ax))
    near_y = min(grid, key=lambda g: abs(g - ay))
    out_x = ax * (1.0 - blend) + near_x * blend
    out_y = ay * (1.0 - blend) + near_y * blend
    return (round(min(0.78, max(0.22, out_x)), 4), round(min(0.78, max(0.22, out_y)), 4))


def snap_duration_to_fps(duration_sec: float, min_sec: float = 1.0) -> float:
    frames = max(int(round(min_sec * TARGET_FPS)), int(round(duration_sec * TARGET_FPS)))
    return round(frames / TARGET_FPS, 4)


def compute_aspect_ratio_mismatch(src_w: int, src_h: int, canvas_w: int, canvas_h: int) -> float:
    if src_w <= 0 or src_h <= 0:
        return 1.0
    src_ar = src_w / float(src_h)
    canvas_ar = canvas_w / float(canvas_h)
    return round(max(src_ar / canvas_ar, canvas_ar / src_ar), 3)


def compute_screen_fit_scale(
    src_w: int,
    src_h: int,
    canvas_w: int,
    canvas_h: int,
    rotate_90: bool = False,
) -> tuple[float, float, float]:
    """
    1. If rotate_90 is True, swaps dimensions to (src_h, src_w) first.
    2. Computes uniform scale so left/right borders touch screen width while preserving aspect ratio.
    Returns (scale_multiplier, norm_tx, norm_ty).
    """
    if src_w <= 0 or src_h <= 0 or canvas_w <= 0 or canvas_h <= 0:
        return (1.0, 0.0, 0.0)

    eff_w, eff_h = (float(src_h), float(src_w)) if rotate_90 else (float(src_w), float(src_h))
    fit_ratio = min(canvas_w / eff_w, canvas_h / eff_h)
    fitted_w = eff_w * fit_ratio
    side_touch_scale = canvas_w / max(1.0, fitted_w)
    final_scale = round(max(0.1, side_touch_scale), 3)
    return (final_scale, 0.0, 0.0)


def detect_leading_dead_air(vid_path: Path, start_sec: float, ffmpeg_exe: str | None) -> float:
    if not ffmpeg_exe or MUTE_ORIGINAL_VIDEO_AUDIO:
        return start_sec
    try:
        cmd = [
            ffmpeg_exe, "-ss", str(start_sec), "-t", "3.0", "-i", str(vid_path),
            "-af", f"silencedetect=noise={DEAD_AIR_DB}dB:d={DEAD_AIR_MIN_SEC}",
            "-f", "null", "-",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=6)
        match = _SILENCE_END_RE.search(res.stderr or "")
        if match:
            offset = float(match.group(1))
            if 0.1 < offset < 2.0:
                return round(start_sec + offset, 2)
    except Exception:
        pass
    return start_sec


def detect_music_beat_times(ffmpeg_exe: str | None, max_sec: float) -> list[float]:
    if not AUTO_ADD_MUSIC or not ENABLE_BEAT_SYNC or not ffmpeg_exe or not MUSIC_DIR.exists():
        return []
    music_files = sorted(f for f in MUSIC_DIR.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS)
    if not music_files:
        return []

    sr, hop, win = 22050, 512, 1024
    try:
        cmd = [
            ffmpeg_exe, "-i", str(music_files[0]), "-t", str(max_sec),
            "-f", "f32le", "-ac", "1", "-ar", str(sr), "pipe:1",
        ]
        res = subprocess.run(cmd, capture_output=True, timeout=15)
        samples = np.frombuffer(res.stdout, dtype=np.float32)
        if samples.size < win * 4:
            return []

        n_frames = 1 + (samples.size - win) // hop
        hann = np.hanning(win).astype(np.float32)
        prev_mag = None
        flux = np.zeros(n_frames, dtype=np.float32)
        for i in range(n_frames):
            frame = samples[i * hop : i * hop + win] * hann
            mag = np.abs(np.fft.rfft(frame))
            if prev_mag is not None:
                diff = mag - prev_mag
                flux[i] = float(np.sum(diff[diff > 0]))
            prev_mag = mag

        flux = flux - np.mean(flux)
        std = float(np.std(flux))
        if std < 1e-6:
            return []
        flux /= std

        frame_rate = sr / hop
        min_lag = int(round(frame_rate * (60.0 / 170.0)))
        max_lag = int(round(frame_rate * (60.0 / 70.0)))
        ac = np.correlate(flux, flux, mode="full")[len(flux) - 1 :]
        if max_lag >= len(ac):
            return []
        best_lag = min_lag + int(np.argmax(ac[min_lag:max_lag]))
        t_beat = best_lag / frame_rate

        peaks: list[float] = []
        last_t = -t_beat
        for i in range(1, n_frames - 1):
            if flux[i] > 0.8 and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1]:
                t_onset = i / frame_rate
                if t_onset - last_t >= t_beat * 0.75:
                    peaks.append(max(0.0, round(t_onset - ANTICIPATORY_LEAD_SEC, 4)))
                    last_t = t_onset
        return peaks
    except Exception:
        return []


# ==========================================
# 1. SINGLE-PASS MULTI-THREADED CURATOR
# ==========================================
class SmartMediaCurator:
    def __init__(self, preset: dict, blur_threshold: float = 65.0, ffmpeg_exe: str | None = None):
        self.preset = preset
        self.blur_threshold = blur_threshold
        self.ffmpeg_exe = ffmpeg_exe
        cascade_file = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        self.face_cascade_path = str(cascade_file) if cascade_file.exists() else None

    def _analyze_photo(self, img_path: Path) -> MediaClip | None:
        bgr = None
        try:
            raw_bytes = np.fromfile(str(img_path), dtype=np.uint8)
            bgr = cv2.imdecode(raw_bytes, cv2.IMREAD_COLOR)
        except Exception:
            bgr = None

        if bgr is None:
            try:
                with Image.open(img_path) as pil_img:
                    bgr = cv2.cvtColor(np.array(pil_img.convert("RGB")), cv2.COLOR_RGB2BGR)
            except Exception as exc:
                print(f"[SCAN] Skipped unreadable image '{img_path.name}': {exc}")
                return None

        src_h, src_w = bgr.shape[:2]
        if max(src_h, src_w) > 1080:
            scale = 1080.0 / max(src_h, src_w)
            bgr_norm = cv2.resize(bgr, (int(src_w * scale), int(src_h * scale)))
        else:
            bgr_norm = bgr

        gray_norm = cv2.cvtColor(bgr_norm, cv2.COLOR_BGR2GRAY)
        sharpness = float(cv2.Laplacian(gray_norm, cv2.CV_64F).var())
        if sharpness <= 0.0:
            return None

        small_bgr = cv2.resize(bgr_norm, (160, 90))
        small_gray = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY)
        face_pt = detect_face_anchor(gray_norm, self.face_cascade_path)
        sal = face_pt if face_pt is not None else compute_saliency_centroid(small_gray)
        ent = compute_frame_entropy(small_gray)
        hist = compute_hsv_hist(small_bgr)
        luma_y = compute_bt709_luminance(small_bgr)
        cie_lab, lab_std_l, has_skin = compute_cie_lab_and_skin(small_bgr)
        dhash_val = compute_dhash(small_gray)
        ts = get_photo_timestamp(img_path)

        return MediaClip(
            path=img_path,
            media_type="image",
            raw_score=sharpness,
            norm_score=0.0,
            start_sec=0.0,
            duration_sec=self.preset["photo_dur_long"],
            timestamp=ts,
            src_w=src_w,
            src_h=src_h,
            max_source_sec=self.preset["photo_dur_long"],
            source_fps=float(TARGET_FPS),
            entropy=ent,
            saliency_in=sal,
            saliency_out=sal,
            face_anchor=face_pt,
            dhash=dhash_val,
            hist_in=hist,
            hist_out=hist,
            thumb_bgr=small_bgr,
            luma_y=luma_y,
            cie_lab=cie_lab,
            lab_std_l=lab_std_l,
            has_skin=has_skin,
        )

    def _pick_video_window(
        self,
        vid_path: Path,
        samples: list[dict],
        total_sec: float,
        fps: float,
        src_w: int,
        src_h: int,
        ts: float,
        slice_len: float,
    ) -> MediaClip | None:
        actual_len = min(slice_len, total_sec, MAX_DWELL_SEC)
        best_start_idx = 0
        best_end_idx = len(samples) - 1
        best_score = -1e9

        for i, s_start in enumerate(samples):
            t0 = s_start["t"]
            if t0 + actual_len > total_sec + 0.15:
                break
            win_indices = [j for j, s in enumerate(samples) if t0 <= s["t"] <= t0 + actual_len]
            if not win_indices:
                continue

            subj_mags = [samples[j]["subj_mag"] for j in win_indices]
            shake_vals = [samples[j]["shake"] for j in win_indices]
            avg_subj = float(np.mean(subj_mags))
            avg_shake = float(np.mean(shake_vals))

            shake_penalty = max(0.0, (avg_shake - 3.2) * 0.75)
            internal_cuts = sum(1 for j in win_indices[1:] if samples[j]["hist_dist"] > SCENE_BOUNDARY_THRESHOLD)
            peak_bonus = 0.0
            if 0 < i < len(samples) - 1:
                if samples[i]["subj_mag"] >= samples[i - 1]["subj_mag"] and samples[i]["subj_mag"] >= samples[i + 1]["subj_mag"]:
                    peak_bonus = 0.28 * avg_subj

            score = avg_subj + peak_bonus - shake_penalty - (internal_cuts * 0.55)
            if score > best_score:
                best_score = score
                best_start_idx = win_indices[0]
                best_end_idx = win_indices[-1]

        in_s = samples[best_start_idx]
        out_s = samples[best_end_idx]
        mid_s = samples[(best_start_idx + best_end_idx) // 2]

        best_start = round(in_s["t"], 2)
        if in_s["subj_mag"] > 1.2 and best_start > (ACTION_OVERLAP_FRAMES / fps):
            best_start = round(max(0.0, best_start - (ACTION_OVERLAP_FRAMES / fps)), 3)

        best_start = detect_leading_dead_air(vid_path, best_start, self.ffmpeg_exe)
        actual_len = round(min(actual_len, max(0.0, total_sec - best_start)), 2)
        if actual_len < 0.6:
            return None

        face_pt = detect_face_anchor(mid_s["gray"], self.face_cascade_path)
        sal_in = face_pt if face_pt is not None else compute_saliency_centroid(in_s["gray"])
        sal_out = face_pt if face_pt is not None else compute_saliency_centroid(out_s["gray"])
        ent = compute_frame_entropy(mid_s["gray"])
        luma_y = compute_bt709_luminance(mid_s["bgr"])
        cie_lab, lab_std_l, has_skin = compute_cie_lab_and_skin(mid_s["bgr"])

        return MediaClip(
            path=vid_path,
            media_type="video",
            raw_score=max(0.01, best_score),
            norm_score=0.0,
            start_sec=best_start,
            duration_sec=actual_len,
            timestamp=ts,
            src_w=src_w,
            src_h=src_h,
            max_source_sec=total_sec,
            source_fps=fps,
            entropy=ent,
            saliency_in=sal_in,
            saliency_out=sal_out,
            face_anchor=face_pt,
            flow_vx_in=in_s["vx"],
            flow_vx_out=out_s["vx"],
            peak_motion_in=in_s["subj_mag"],
            hist_in=in_s["hist"],
            hist_out=out_s["hist"],
            thumb_bgr=mid_s["bgr"],
            luma_y=luma_y,
            cie_lab=cie_lab,
            lab_std_l=lab_std_l,
            has_skin=has_skin,
        )

    def _analyze_video_single_pass(self, vid_path: Path) -> tuple[MediaClip | None, MediaClip | None]:
        cap = cv2.VideoCapture(str(vid_path))
        if not cap.isOpened():
            print(f"[SCAN] Could not open video: {vid_path.name}")
            return None, None

        src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or 1920
        src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 1080
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not fps or fps <= 1.0 or fps > 240.0:
            fps = 30.0

        header_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        header_sec = (header_frames / fps) if header_frames > 0 else 0.0
        if header_frames > 0 and header_sec < 0.6:
            cap.release()
            return None, None

        sample_step = max(1, int(round(fps / 2.0)))
        prev_gray = None
        prev_hist = None
        prev_global_vx = 0.0
        prev_global_vy = 0.0
        samples: list[dict] = []

        frame_idx = 0
        while True:
            if not cap.grab():
                break
            if frame_idx % sample_step == 0:
                ok, frame = cap.retrieve()
                if ok and frame is not None:
                    src_h, src_w = frame.shape[:2]
                    small_bgr = cv2.resize(frame, (160, 90))
                    small_gray = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY)
                    hist = compute_hsv_hist(small_bgr)
                    t_sec = frame_idx / fps

                    subj_mag = 0.0
                    shake_val = 0.0
                    vx_mean = 0.0
                    hist_dist = 0.0
                    if prev_gray is not None:
                        flow = cv2.calcOpticalFlowFarneback(
                            prev_gray, small_gray, None,
                            pyr_scale=0.5, levels=2, winsize=11,
                            iterations=2, poly_n=5, poly_sigma=1.1, flags=0,
                        )
                        med_vx = float(np.median(flow[..., 0]))
                        med_vy = float(np.median(flow[..., 1]))
                        res_x = flow[..., 0] - med_vx
                        res_y = flow[..., 1] - med_vy
                        subj_mag = float(np.mean(np.sqrt(res_x ** 2 + res_y ** 2)))
                        jerk = math.hypot(med_vx - prev_global_vx, med_vy - prev_global_vy)
                        shake_val = math.hypot(med_vx, med_vy) * 0.5 + jerk * 0.8
                        prev_global_vx, prev_global_vy = med_vx, med_vy
                        vx_mean = float(np.mean(flow[..., 0]))
                        hist_dist = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA))

                    samples.append({
                        "t": t_sec,
                        "subj_mag": subj_mag,
                        "shake": shake_val,
                        "vx": vx_mean,
                        "hist_dist": hist_dist,
                        "hist": hist,
                        "gray": small_gray,
                        "bgr": small_bgr,
                    })
                    prev_gray = small_gray
                    prev_hist = hist
            frame_idx += 1

        cap.release()

        true_sec = frame_idx / fps
        if true_sec < 0.6 or not samples:
            return None, None

        total_sec = min(header_sec, true_sec) if header_sec >= 0.6 else true_sec
        ts = get_video_timestamp(vid_path, self.ffmpeg_exe)

        long_clip = self._pick_video_window(
            vid_path, samples, total_sec, fps, src_w, src_h, ts, self.preset["video_slice_long"]
        )
        short_clip = self._pick_video_window(
            vid_path, samples, total_sec, fps, src_w, src_h, ts, self.preset["video_slice_short"]
        )
        return long_clip, short_clip

    def scan_folder_once(self, source_dir: Path, recursive: bool = False) -> dict:
        t0 = time.time()
        file_iter = source_dir.rglob("*") if recursive else source_dir.iterdir()
        image_files: list[Path] = []
        video_files: list[Path] = []

        for f in sorted(file_iter):
            if not f.is_file():
                continue
            ext = f.suffix.lower()
            if ext in IMAGE_EXTS:
                image_files.append(f)
            elif ext in VIDEO_EXTS:
                video_files.append(f)

        print(f"[SCAN] Analyzing {len(image_files)} photos + {len(video_files)} videos across {MAX_WORKERS} CPU threads...")

        photos: list[MediaClip] = []
        videos_long: list[MediaClip] = []
        videos_short: list[MediaClip] = []

        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            photo_futs = [pool.submit(self._analyze_photo, p) for p in image_files]
            video_futs = [pool.submit(self._analyze_video_single_pass, v) for v in video_files]

            for fut in concurrent.futures.as_completed(photo_futs):
                clip = fut.result()
                if clip is not None:
                    photos.append(clip)

            for fut in concurrent.futures.as_completed(video_futs):
                lc, sc = fut.result()
                if lc is not None:
                    videos_long.append(lc)
                if sc is not None:
                    videos_short.append(sc)

        deduped_photos = self._deduplicate_burst_photos(photos)
        elapsed = time.time() - t0
        print(
            f"[SCAN] Completed in {elapsed:.1f}s: {len(deduped_photos)} unique photos "
            f"(removed {len(photos) - len(deduped_photos)} burst duplicates), {len(videos_long)} videos."
        )
        return {
            "photos": deduped_photos,
            "videos_long": videos_long,
            "videos_short": videos_short,
        }

    @staticmethod
    def _deduplicate_burst_photos(photos: list[MediaClip]) -> list[MediaClip]:
        if len(photos) <= 1:
            return photos
        ordered = sorted(photos, key=lambda c: (c.timestamp, c.path.name.lower()))
        kept: list[MediaClip] = []

        for clip in ordered:
            merged = False
            for idx in range(len(kept) - 1, -1, -1):
                prev = kept[idx]
                if abs(clip.timestamp - prev.timestamp) > BURST_WINDOW_SEC:
                    break
                if hamming_distance(clip.dhash, prev.dhash) <= BURST_DHASH_THRESHOLD:
                    if clip.raw_score > prev.raw_score:
                        kept[idx] = clip
                    merged = True
                    break
            if not merged:
                kept.append(clip)
        return kept

    @staticmethod
    def _rank_group(clips: list[MediaClip]) -> list[MediaClip]:
        if not clips:
            return []
        ordered = sorted(clips, key=lambda c: c.raw_score)
        n = len(ordered)
        for idx, clip in enumerate(ordered):
            clip.norm_score = 100.0 if n == 1 else 10.0 + (idx / (n - 1)) * 90.0
        ordered.reverse()
        return ordered

    @staticmethod
    def _fill_budget(pool: list[MediaClip], budget_sec: float) -> tuple[list[MediaClip], list[MediaClip], float]:
        picked: list[MediaClip] = []
        leftovers: list[MediaClip] = []
        used = 0.0
        for clip in pool:
            remaining = round(budget_sec - used, 2)
            if remaining < 1.0:
                leftovers.append(clip)
                continue
            dur = min(clip.duration_sec, remaining)
            picked.append(clone_clip(clip, duration_sec=round(dur, 2)))
            used = round(used + dur, 2)
        return picked, leftovers, used

    @staticmethod
    def _edge_visual_friction(u: MediaClip, v: MediaClip) -> float:
        de00 = ciede2000(u.cie_lab, v.cie_lab)
        color_cost = max(0.0, (de00 - 2.3) / 10.0)
        luma_cost = max(0.0, (abs(u.luma_y - v.luma_y) - MAX_LUMA_DELTA) * 15.0)
        eye_cost = math.hypot(v.saliency_in[0] - u.saliency_out[0], v.saliency_in[1] - u.saliency_out[1]) * 2.5

        motion_cost = 0.0
        if u.media_type == "video" and v.media_type == "video":
            if u.flow_vx_out * v.flow_vx_in < -0.35:
                motion_cost = 3.0

        dwell_cost = 0.0
        if u.hist_out is not None and v.hist_in is not None:
            hist_d = float(cv2.compareHist(u.hist_out, v.hist_in, cv2.HISTCMP_BHATTACHARYYA))
            if hist_d < JUMP_CUT_HIST_THRESHOLD and (u.duration_sec + v.duration_sec) > MAX_DWELL_SEC:
                dwell_cost = 2.5

        return color_cost + luma_cost + eye_cost + motion_cost + dwell_cost - (v.norm_score / 100.0) * 1.5

    def _optimize_dag_sequence(self, candidates: list[MediaClip], target_count: int) -> list[MediaClip]:
        n = len(candidates)
        if n <= target_count or target_count <= 2:
            return candidates

        INF = float("inf")
        dp = [[INF] * n for _ in range(target_count + 1)]
        parent = [[-1] * n for _ in range(target_count + 1)]
        for i in range(n):
            dp[1][i] = -(candidates[i].norm_score / 100.0) * 1.5

        max_skip = max(4, (n - target_count) + 2)
        for k in range(2, target_count + 1):
            for v in range(k - 1, n):
                u_start = max(k - 2, v - max_skip)
                best_cost, best_u = INF, -1
                for u in range(u_start, v):
                    if dp[k - 1][u] == INF:
                        continue
                    cost = dp[k - 1][u] + self._edge_visual_friction(candidates[u], candidates[v])
                    if cost < best_cost:
                        best_cost, best_u = cost, u
                dp[k][v] = best_cost
                parent[k][v] = best_u

        end_node = min(range(target_count - 1, n), key=lambda i: dp[target_count][i])
        if dp[target_count][end_node] == INF:
            return candidates[:target_count]

        path_indices: list[int] = []
        curr = end_node
        for k in range(target_count, 0, -1):
            path_indices.append(curr)
            curr = parent[k][curr]
        path_indices.reverse()
        return [candidates[i] for i in path_indices]

    def _plan_transitions_and_chapters(self, timeline: list[MediaClip], mode: str) -> None:
        if not timeline:
            return

        dissolve_gap = self.preset["dissolve_gap_sec"]
        chapter_gap = self.preset["chapter_gap_sec"]

        first_chron_idx = 1 if (len(timeline) > 1 and timeline[0].is_hook) else 0
        timeline[first_chron_idx].is_new_day = True
        timeline[0].fade_in_black = 0.25
        timeline[-1].fade_out_black = 0.40

        photo_idx = 0
        dissolve_count = 0
        black_count = 0

        for idx, clip in enumerate(timeline):
            if clip.media_type == "image":
                clip.pan_dir = 1 if (photo_idx % 2 == 0) else -1
                photo_idx += 1

            if idx >= len(timeline) - 1:
                clip.transition_out = "hard_cut"
                clip.transition_dur = 0.0
                continue

            nxt = timeline[idx + 1]
            if clip.is_hook:
                clip.transition_out = "black_fade"
                clip.transition_dur = 0.22
                clip.fade_out_black = 0.18
                nxt.fade_in_black = 0.18
                black_count += 1
                continue

            dt_sec = max(0.0, nxt.timestamp - clip.timestamp)
            curr_day = datetime.fromtimestamp(clip.timestamp).date()
            next_day = datetime.fromtimestamp(nxt.timestamp).date()
            day_changed = (next_day != curr_day)
            if day_changed:
                nxt.is_new_day = True

            if not ENABLE_SMART_TRANSITIONS:
                clip.transition_out = "hard_cut"
                clip.transition_dur = 0.0
                continue

            hist_dist = 0.5
            if clip.hist_out is not None and nxt.hist_in is not None:
                hist_dist = float(cv2.compareHist(clip.hist_out, nxt.hist_in, cv2.HISTCMP_BHATTACHARYYA))

            max_safe = min(clip.duration_sec, nxt.duration_sec) * 0.35

            if day_changed or dt_sec >= chapter_gap:
                dur = round(min(0.45 if mode == "longform" else 0.35, max_safe), 2)
                clip.transition_out = "black_fade"
                clip.transition_dur = dur
                clip.fade_out_black = max(clip.fade_out_black, round(dur * 0.6, 2))
                nxt.fade_in_black = max(nxt.fade_in_black, round(dur * 0.6, 2))
                black_count += 1
            elif (
                clip.media_type == "image"
                or nxt.media_type == "image"
                or dt_sec >= dissolve_gap
                or hist_dist >= 0.58
            ):
                dur = round(min(0.28 if mode == "longform" else 0.22, max_safe), 2)
                clip.transition_out = "dissolve"
                clip.transition_dur = dur
                dissolve_count += 1
            else:
                clip.transition_out = "hard_cut"
                clip.transition_dur = 0.0

        print(
            f"[{mode.upper()} TRANSITIONS] Hard cuts: {max(0, len(timeline) - 1 - dissolve_count - black_count)} | "
            f"Dissolves: {dissolve_count} | Dip-to-Black chapters: {black_count}"
        )

    def build_timeline_from_scan(self, scan_data: dict, mode: str) -> list[MediaClip]:
        max_budget = MAX_LONGFORM_SEC if mode == "longform" else MAX_SHORTFORM_SEC
        photo_dur = self.preset["photo_dur_long"] if mode == "longform" else self.preset["photo_dur_short"]
        use_hook = (mode == "shortform" and self.preset["shortform_hook"])
        effective_budget = max_budget - (1.5 if use_hook else 0.0)

        sharp_photos = [clone_clip(p, duration_sec=photo_dur) for p in scan_data["photos"] if p.raw_score >= self.blur_threshold]
        soft_photos = [clone_clip(p, duration_sec=photo_dur) for p in scan_data["photos"] if p.raw_score < self.blur_threshold]
        ranked_photos = self._rank_group(sharp_photos) + self._rank_group(soft_photos)

        raw_videos = scan_data["videos_long"] if mode == "longform" else scan_data["videos_short"]
        ranked_videos = self._rank_group([clone_clip(v) for v in raw_videos])

        dag_budget = effective_budget * 1.35
        if ranked_photos and ranked_videos:
            photo_budget = round(dag_budget * self.preset["photo_ratio"], 2)
            video_budget = round(dag_budget - photo_budget, 2)
            picked_p, extra_p, p_used = self._fill_budget(ranked_photos, photo_budget)
            picked_v, extra_v, v_used = self._fill_budget(ranked_videos, video_budget)

            leftover = round(dag_budget - (p_used + v_used), 2)
            if leftover >= 1.0:
                extra_pool = sorted(extra_p + extra_v, key=lambda c: c.norm_score, reverse=True)
                bonus, _, _ = self._fill_budget(extra_pool, leftover)
                pool_selected = picked_p + picked_v + bonus
            else:
                pool_selected = picked_p + picked_v
        else:
            pool = ranked_photos if ranked_photos else ranked_videos
            pool_selected, _, _ = self._fill_budget(pool, dag_budget)

        if not pool_selected:
            return []

        pool_selected.sort(key=lambda c: (c.timestamp, c.path.name.lower()))
        avg_dur = float(np.mean([c.duration_sec for c in pool_selected]))
        target_count = max(1, min(len(pool_selected), int(round(effective_budget / max(1.0, avg_dur)))))

        selected = self._optimize_dag_sequence(pool_selected, target_count=target_count)
        beat_times = detect_music_beat_times(self.ffmpeg_exe, max_sec=max_budget)

        k_decay = self.preset["k_short"] if mode == "shortform" else self.preset["k_long"]
        for idx, clip in enumerate(selected):
            ent_factor = max(0.0, min(1.0, (clip.entropy - 3.5) / 5.5))
            if clip.media_type == "image":
                d_min = (1.3 if mode == "shortform" else 2.5) + ent_factor * 0.8
                d_0 = min(MAX_DWELL_SEC, photo_dur + 0.8)
            else:
                d_min = (2.0 if mode == "shortform" else 4.5) + ent_factor * 1.5
                d_0 = min(
                    MAX_DWELL_SEC,
                    (self.preset["video_slice_short"] if mode == "shortform" else self.preset["video_slice_long"]) + 1.5,
                )
            paced = min(MAX_DWELL_SEC, d_min + (d_0 - d_min) * math.exp(-(k_decay * 0.65) * idx))
            if clip.media_type == "video":
                paced = min(paced, max(1.0, clip.max_source_sec - clip.start_sec))
            clip.duration_sec = snap_duration_to_fps(paced, min_sec=1.0)

        if beat_times:
            cursor = 0.0
            for clip in selected:
                target_end = cursor + clip.duration_sec
                nearest = min(beat_times, key=lambda bt: abs(bt - target_end))
                if abs(nearest - target_end) <= 0.45 and (nearest - cursor) >= 1.0:
                    snapped = nearest - cursor
                    if clip.media_type == "video":
                        snapped = min(snapped, max(1.0, clip.max_source_sec - clip.start_sec))
                    clip.duration_sec = snap_duration_to_fps(snapped, min_sec=1.0)
                cursor += clip.duration_sec

        if use_hook:
            video_only = [c for c in selected if c.media_type == "video" and c.max_source_sec >= 1.5]
            if video_only:
                best_vid = max(video_only, key=lambda c: c.raw_score)
                hook_clip = clone_clip(best_vid, duration_sec=snap_duration_to_fps(1.5, min_sec=1.0), is_hook=True)
                selected.insert(0, hook_clip)

        total_dur = sum(c.duration_sec for c in selected)
        if total_dur > max_budget:
            ratio = (max_budget - 0.1) / total_dur
            for c in selected:
                c.duration_sec = snap_duration_to_fps(c.duration_sec * ratio, min_sec=1.0)

        ref_y = float(np.median([c.luma_y for c in selected]))
        ref_l_std = max(10.0, float(np.median([c.lab_std_l for c in selected])))
        jump_cuts_fixed = 0

        for idx, clip in enumerate(selected):
            base_scale = 1.08 if clip.media_type == "image" else 1.04
            target_anchor = clip.face_anchor if clip.face_anchor is not None else snap_to_thirds_or_golden(clip.saliency_in, blend=0.35)

            if idx > 0:
                prev = selected[idx - 1]
                if prev.hist_out is not None and clip.hist_in is not None:
                    if float(cv2.compareHist(prev.hist_out, clip.hist_in, cv2.HISTCMP_BHATTACHARYYA)) < JUMP_CUT_HIST_THRESHOLD:
                        base_scale = 1.04 if prev.scale_factor >= 1.20 else round(base_scale + JUMP_CUT_SCALE_BOOST, 2)
                        jump_cuts_fixed += 1

                if clip.face_anchor is None:
                    ex_x, ex_y = prev.saliency_out
                    in_x, in_y = target_anchor
                    if math.hypot(in_x - ex_x, in_y - ex_y) > 0.25:
                        target_anchor = (round(in_x * 0.65 + ex_x * 0.35, 4), round(in_y * 0.65 + ex_y * 0.35, 4))

            clip.scale_factor = base_scale
            clip.crop_anchor = target_anchor

            if ENABLE_COLOR_MATCH:
                target_y = ref_y
                if idx > 0 and abs(clip.luma_y - selected[idx - 1].luma_y) > MAX_LUMA_DELTA:
                    prev_y = selected[idx - 1].luma_y
                    target_y = prev_y + math.copysign(MAX_LUMA_DELTA, clip.luma_y - prev_y)
                delta_y = target_y - clip.luma_y
                b_limit = 0.05 if clip.has_skin else 0.10
                c_lo, c_hi = (0.94, 1.08) if clip.has_skin else (0.88, 1.16)
                clip.eq_brightness = round(max(-b_limit, min(b_limit, delta_y * 0.7)), 3)
                std_ratio = ref_l_std / max(10.0, clip.lab_std_l)
                clip.eq_contrast = round(max(c_lo, min(c_hi, 1.0 + (std_ratio - 1.0) * 0.35)), 3)

        self._plan_transitions_and_chapters(selected, mode=mode)
        final_total = sum(c.duration_sec for c in selected)
        print(f"[{mode.upper()}] Built {len(selected)} clips ({final_total:.1f}s / {max_budget:.0f}s) | Jump-cuts fixed: {jump_cuts_fixed}")
        return selected


# ==========================================
# 2. CAPCUT DESKTOP AUTOMATION (DEFAULT)
# ==========================================
class CapCutBot:
    def __init__(self, drafts_folder: Path):
        self.draft_folder = cc.DraftFolder(str(drafts_folder))
        self.dissolve_enum = self._resolve_enum(
            getattr(cc, "TransitionType", None),
            ("Mix", "Dissolve", "Cross_Dissolve", "叠化", "混合", "溶解"),
            ("mix", "dissolve", "叠化"),
        )
        self.black_enum = self._resolve_enum(
            getattr(cc, "TransitionType", None),
            ("Black_Fade", "Fade_Black", "Dip_to_Black", "Black_Flash", "黑场", "闪黑", "渐黑"),
            ("black", "黑场", "闪黑"),
        )
        self.blur_effect_enum = self._resolve_enum(
            getattr(cc, "VideoSceneEffectType", None),
            ("Blur", "Gaussian_Blur", "Halo_Blur", "模糊", "高斯模糊"),
            ("blur", "模糊"),
        )

    @staticmethod
    def _resolve_enum(enum_cls, exact_names: tuple[str, ...], keywords: tuple[str, ...]):
        if enum_cls is None:
            return None
        for name in exact_names:
            val = getattr(enum_cls, name, None)
            if val is not None:
                return val
        for attr in dir(enum_cls):
            if attr.startswith("_"):
                continue
            if any(k in attr.lower() for k in keywords):
                return getattr(enum_cls, attr)
        return None

    @staticmethod
    def _apply_transition(seg, transition_kind: str, dur_sec: float, dissolve_enum, black_enum) -> bool:
        enum_val = black_enum if transition_kind == "black_fade" else dissolve_enum
        if enum_val is None or dur_sec <= 0.05:
            return False
        dur_us = int(round(dur_sec * SEC))
        for arg in (f"{dur_sec:.2f}s", dur_us, None):
            try:
                if arg is None:
                    seg.add_transition(enum_val)
                else:
                    seg.add_transition(enum_val, duration=arg)
                return True
            except TypeError:
                continue
            except Exception:
                return False
        return False

    @staticmethod
    def _apply_c2_photo_drift(seg, dur_us: int, start_scale: float, end_scale: float, base_tx: float, pan_dir: int) -> None:
        kp = getattr(cc, "KeyframeProperty", None)
        if kp is None:
            return
        scale_prop = getattr(kp, "uniform_scale", None)
        pos_x_prop = getattr(kp, "position_x", None) or getattr(kp, "transform_x", None)
        drift_span = min(0.035, max(0.012, (end_scale - start_scale) * 0.4))
        start_tx = base_tx - (drift_span * 0.5 * pan_dir)
        end_tx = base_tx + (drift_span * 0.5 * pan_dir)

        for step in range(5):
            u = step / 4.0
            ease = (u ** 3) * (u * (u * 6.0 - 15.0) + 10.0)
            t_us = int(round(dur_us * u))
            if scale_prop is not None:
                try:
                    seg.add_keyframe(scale_prop, t_us, round(start_scale + (end_scale - start_scale) * ease, 4))
                except Exception:
                    pass
            if pos_x_prop is not None:
                try:
                    seg.add_keyframe(pos_x_prop, t_us, round(start_tx + (end_tx - start_tx) * ease, 4))
                except Exception:
                    pass

    @staticmethod
    def _add_text_overlay(script, label: str, start_us: int, dur_us: int, y_pos: float = -0.78, font_size: float = 6.0) -> None:
        if dur_us < int(0.8 * SEC):
            return
        try:
            text_style = cc.TextStyle(size=font_size, color=(1.0, 1.0, 1.0)) if hasattr(cc, "TextStyle") else None
            kwargs = {"clip_settings": ClipSettings(transform_y=y_pos)}
            if text_style is not None:
                kwargs["style"] = text_style
            script.add_segment(cc.TextSegment(label, Timerange(start_us, dur_us), **kwargs), track_name="chapter_text")
        except Exception:
            try:
                script.add_segment(cc.TextSegment(label, Timerange(start_us, dur_us)), track_name="chapter_text")
            except Exception:
                pass

    @staticmethod
    def _attach_cta_overlay(script, total_us: int, is_vertical: bool) -> int:
        """Places the sleek transparent Daily Food Blur-Scroller CTA overlay onto the top track."""
        if not CTA_OVERLAY_FILE.exists():
            print(f"[CAPCUT] CTA overlay not found at '{CTA_OVERLAY_FILE}'. Run Make_Overlay.bat to generate it.")
            return 0

        try:
            cta_mat = cc.VideoMaterial(str(CTA_OVERLAY_FILE.resolve()))
            cta_dur = cta_mat.duration
            if cta_dur < int(0.5 * SEC) or total_us < cta_dur + int(2.0 * SEC):
                return 0

            cta_scale = 0.58 if is_vertical else 0.34
            cta_x = 0.0 if is_vertical else -0.58
            cta_y = -0.76 if is_vertical else -0.78

            placements: list[int] = []
            if is_vertical:
                start_1 = max(int(3.0 * SEC), int(total_us * 0.30))
                start_1 = min(start_1, total_us - cta_dur - int(1.0 * SEC))
                if start_1 >= int(1.5 * SEC):
                    placements.append(start_1)
            else:
                start_1 = max(int(4.0 * SEC), int(total_us * 0.20))
                if start_1 + cta_dur <= total_us - int(1.5 * SEC):
                    placements.append(start_1)
                if total_us >= int(90.0 * SEC):
                    start_2 = min(int(total_us * 0.85), total_us - cta_dur - int(2.0 * SEC))
                    if placements and start_2 >= placements[-1] + cta_dur + int(15.0 * SEC):
                        placements.append(start_2)

            added = 0
            for start_us in placements:
                cta_seg = cc.VideoSegment(
                    cta_mat,
                    Timerange(start_us, cta_dur),
                    volume=0.0,
                    clip_settings=ClipSettings(
                        scale_x=cta_scale,
                        scale_y=cta_scale,
                        transform_x=cta_x,
                        transform_y=cta_y,
                    ),
                )
                script.add_segment(cta_seg, track_name="cta_overlay")
                added += 1
            return added
        except Exception as exc:
            print(f"[CAPCUT] Could not attach CTA overlay: {exc}")
            return 0

    def _find_sfx_files(self) -> tuple[Path | None, Path | None]:
        if not ENABLE_TRANSITION_SFX or not SFX_DIR.exists():
            return None, None
        files = sorted(f for f in SFX_DIR.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS)
        if not files:
            return None, None
        shutter = next((f for f in files if "shutter" in f.stem.lower() or "camera" in f.stem.lower()), None)
        whoosh = next((f for f in files if f != shutter), files[0])
        return whoosh, shutter

    def build_project(
        self,
        project_name: str,
        clips: list[MediaClip],
        max_duration_sec: float,
        is_vertical: bool = False,
        include_cta: bool = True,
    ) -> None:
        width, height = (1080, 1920) if is_vertical else (1920, 1080)
        curated_budget_us = int(round(max_duration_sec * SEC))
        clip_volume = 0.0 if MUTE_ORIGINAL_VIDEO_AUDIO else 1.0

        script = self.draft_folder.create_draft(project_name, width, height, allow_replace=True)
        script.add_track(cc.TrackType.video, track_name="bg_fill")
        script.add_track(cc.TrackType.video, track_name="main_video")
        if include_cta:
            script.add_track(cc.TrackType.video, track_name="cta_overlay")
        script.add_track(cc.TrackType.audio, track_name="user_audio")
        if ADD_DATE_CHAPTER_CARDS and hasattr(cc.TrackType, "text"):
            script.add_track(cc.TrackType.text, track_name="chapter_text")

        whoosh_path, shutter_path = self._find_sfx_files()
        sfx_enabled = (whoosh_path is not None) or (shutter_path is not None)
        if sfx_enabled:
            script.add_track(cc.TrackType.audio, track_name="sfx_audio")

        cursor_us = 0
        intro_dur_us = 0

        if not is_vertical:
            intro_path = find_intro_video()
            if intro_path is not None:
                try:
                    intro_mat = cc.VideoMaterial(str(intro_path.resolve()))
                    if intro_mat.duration >= int(0.2 * SEC):
                        intro_dur_us = intro_mat.duration
                        intro_seg = cc.VideoSegment(
                            intro_mat,
                            Timerange(0, intro_dur_us),
                            source_timerange=Timerange(0, intro_dur_us),
                            volume=1.0,
                            clip_settings=ClipSettings(scale_x=1.0, scale_y=1.0),
                        )
                        script.add_segment(intro_seg, track_name="main_video")
                        cursor_us = intro_dur_us
                        print(
                            f"[CAPCUT] Prepended '{intro_path.name}' ({intro_dur_us / SEC:.2f}s) "
                            f"— excluded from 10m clip budget."
                        )
                except Exception as exc:
                    print(f"[CAPCUT] Could not load intro video '{intro_path.name}': {exc}")

        # Duration budget applies strictly to the chosen clips after the intro video
        max_budget_us = cursor_us + curated_budget_us
        curated_start_us = cursor_us
        title_added = False

        added_videos = 0
        added_photos = 0
        transitions_applied = 0
        sfx_events: list[tuple[int, Path]] = []
        pending_segments: list[tuple[object, MediaClip, int]] = []

        for clip in clips:
            remaining_us = max_budget_us - cursor_us
            if remaining_us < int(0.5 * SEC):
                break

            desired_dur_us = min(int(round(clip.duration_sec * SEC)), remaining_us)
            resolved_path = str(clip.path.resolve())

            ar_mismatch = compute_aspect_ratio_mismatch(clip.src_w, clip.src_h, width, height)
            is_portrait_in_landscape = (not is_vertical) and (clip.src_h > clip.src_w)

            if is_portrait_in_landscape:
                use_blur_bg = False
                rot_deg = PORTRAIT_ROTATE_DEG if PORTRAIT_TO_LANDSCAPE_MODE == "rotate_90" else 0.0
                final_scale, tx, ty = compute_screen_fit_scale(
                    clip.src_w, clip.src_h, width, height, rotate_90=(rot_deg != 0.0)
                )
            else:
                use_blur_bg = AUTO_FILL_CANVAS and (ar_mismatch > BLUR_BG_RATIO_THRESHOLD)
                rot_deg = 0.0
                if use_blur_bg:
                    final_scale, tx, ty = 1.0, 0.0, 0.0
                else:
                    final_scale, tx, ty = compute_screen_fit_scale(
                        clip.src_w, clip.src_h, width, height, rotate_90=False
                    )

            if clip.media_type == "video":
                video_scale = SHORTFORM_VIDEO_SCALE if is_vertical else LONGFORM_VIDEO_SCALE
                fg_settings = ClipSettings(
                    scale_x=video_scale,
                    scale_y=video_scale,
                    transform_x=round(tx, 3),
                    transform_y=round(ty, 3),
                    rotation=rot_deg,
                )
            else:
                fg_settings = ClipSettings(
                    scale_x=final_scale,
                    scale_y=final_scale,
                    transform_x=round(tx, 3),
                    transform_y=round(ty, 3),
                    rotation=rot_deg,
                )

            try:
                mat = cc.VideoMaterial(resolved_path)
                if clip.media_type == "video":
                    safe_mat_dur = max(0, mat.duration - int(0.05 * SEC))
                    if safe_mat_dur < int(0.5 * SEC):
                        continue
                    src_start_us = min(int(round(clip.start_sec * SEC)), max(0, safe_mat_dur - desired_dur_us))
                    actual_dur_us = min(desired_dur_us, safe_mat_dur - src_start_us)
                    if actual_dur_us < int(0.5 * SEC):
                        continue
                    seg = cc.VideoSegment(
                        mat,
                        Timerange(cursor_us, actual_dur_us),
                        source_timerange=Timerange(src_start_us, actual_dur_us),
                        volume=clip_volume,
                        clip_settings=fg_settings,
                    )
                    if use_blur_bg:
                        bg_scale = round(min(3.4, ar_mismatch * 1.1), 3)
                        bg_seg = cc.VideoSegment(
                            mat,
                            Timerange(cursor_us, actual_dur_us),
                            source_timerange=Timerange(src_start_us, actual_dur_us),
                            volume=0.0,
                            clip_settings=ClipSettings(scale_x=bg_scale, scale_y=bg_scale, alpha=0.40),
                        )
                        if self.blur_effect_enum is not None:
                            try:
                                bg_seg.add_effect(self.blur_effect_enum)
                            except Exception:
                                pass
                        script.add_segment(bg_seg, track_name="bg_fill")
                    added_videos += 1
                else:
                    actual_dur_us = desired_dur_us
                    seg = cc.VideoSegment(mat, Timerange(cursor_us, actual_dur_us), clip_settings=fg_settings)
                    if not use_blur_bg:
                        self._apply_c2_photo_drift(
                            seg, actual_dur_us, final_scale, round(final_scale * 1.06, 3), round(tx, 3), clip.pan_dir
                        )
                    else:
                        bg_scale = round(min(3.4, ar_mismatch * 1.1), 3)
                        bg_seg = cc.VideoSegment(
                            mat,
                            Timerange(cursor_us, actual_dur_us),
                            clip_settings=ClipSettings(scale_x=bg_scale, scale_y=bg_scale, alpha=0.40),
                        )
                        if self.blur_effect_enum is not None:
                            try:
                                bg_seg.add_effect(self.blur_effect_enum)
                            except Exception:
                                pass
                        script.add_segment(bg_seg, track_name="bg_fill")
                    added_photos += 1

                if ADD_INTRO_TITLE_CARD and not title_added and not is_vertical:
                    date_str = datetime.fromtimestamp(clip.timestamp).strftime("%b %d, %Y")
                    title_label = f"{EPISODE_TITLE_PREFIX} • {date_str}" if EPISODE_TITLE_PREFIX else date_str
                    self._add_text_overlay(
                        script,
                        title_label,
                        curated_start_us,
                        min(int(2.6 * SEC), actual_dur_us),
                        y_pos=0.72,
                        font_size=6.5,
                    )
                    title_added = True
                elif clip.is_new_day:
                    self._add_text_overlay(
                        script,
                        datetime.fromtimestamp(clip.timestamp).strftime("%b %d, %Y"),
                        cursor_us,
                        min(int(2.2 * SEC), actual_dur_us),
                        y_pos=-0.78,
                        font_size=6.0,
                    )

                pending_segments.append((seg, clip, cursor_us + actual_dur_us))
                cursor_us += actual_dur_us
            except Exception as exc:
                print(f"[CAPCUT] Skipped '{clip.path.name}' ({clip.media_type}) due to error: {exc}")

        for idx, (seg, clip, cut_point_us) in enumerate(pending_segments):
            if idx < len(pending_segments) - 1 and clip.transition_out != "hard_cut":
                if self._apply_transition(seg, clip.transition_out, clip.transition_dur, self.dissolve_enum, self.black_enum):
                    transitions_applied += 1
                if sfx_enabled:
                    nxt_clip = pending_segments[idx + 1][1]
                    if clip.transition_out == "black_fade" and whoosh_path is not None:
                        sfx_events.append((cut_point_us, whoosh_path))
                    elif nxt_clip.media_type == "image" and shutter_path is not None:
                        sfx_events.append((cut_point_us, shutter_path))
            script.add_segment(seg, track_name="main_video")

        last_sfx_end = 0
        for cut_us, sfx_path in sfx_events:
            try:
                sfx_mat = cc.AudioMaterial(str(sfx_path.resolve()))
                sfx_dur = min(sfx_mat.duration, int(0.8 * SEC))
                start_us = max(last_sfx_end, cut_us - sfx_dur // 2)
                if start_us + sfx_dur <= cursor_us and sfx_dur >= int(0.1 * SEC):
                    script.add_segment(
                        cc.AudioSegment(sfx_mat, Timerange(start_us, sfx_dur), source_timerange=Timerange(0, sfx_dur), volume=0.25),
                        track_name="sfx_audio",
                    )
                    last_sfx_end = start_us + sfx_dur
            except Exception:
                pass

        cta_count = self._attach_cta_overlay(script, cursor_us, is_vertical) if include_cta else 0

        if AUTO_ADD_MUSIC:
            self._attach_background_music(script, total_us=cursor_us)

        script.save()
        curated_sec = max(0.0, (cursor_us - intro_dur_us) / SEC)
        print(
            f"[CAPCUT] Draft '{project_name}' saved: "
            f"{added_videos} videos + {added_photos} photos | {transitions_applied} transitions | "
            f"{cta_count} CTA overlay(s) | Curated: {curated_sec:.2f}s (Total: {cursor_us / SEC:.2f}s)."
        )

    def _attach_background_music(self, script, total_us: int) -> None:
        if total_us <= 0 or not MUSIC_DIR.exists():
            return
        music_files = sorted(f for f in MUSIC_DIR.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS)
        if not music_files:
            return
        try:
            audio_mat = cc.AudioMaterial(str(music_files[0].resolve()))
            track_dur_us = audio_mat.duration
            if track_dur_us < int(0.5 * SEC):
                return
            audio_cursor = 0
            vol = 0.25 if not MUTE_ORIGINAL_VIDEO_AUDIO else 0.35
            while audio_cursor < total_us:
                chunk_us = min(track_dur_us, total_us - audio_cursor)
                if chunk_us < int(0.2 * SEC):
                    break
                audio_seg = cc.AudioSegment(
                    audio_mat, Timerange(audio_cursor, chunk_us), source_timerange=Timerange(0, chunk_us), volume=vol
                )
                fade_in = "0.5s" if audio_cursor == 0 else "0.02s"
                fade_out = "1.5s" if (audio_cursor + chunk_us) >= total_us else "0.02s"
                if chunk_us >= int(0.5 * SEC):
                    audio_seg.add_fade(fade_in, fade_out)
                script.add_segment(audio_seg, track_name="user_audio")
                audio_cursor += chunk_us
        except Exception as exc:
            print(f"[CAPCUT] Could not attach music '{music_files[0].name}': {exc}")


# ==========================================
# 3. VN VIDEO EDITOR (OPTIONAL, 3X FASTER CPU)
# ==========================================
class VNEditorBot:
    def __init__(self, ffmpeg_exe: str | None = None):
        self.ffmpeg_exe = ffmpeg_exe or resolve_ffmpeg_exe()

    def _build_audio_flags(self, clip: MediaClip) -> list[str]:
        if MUTE_ORIGINAL_VIDEO_AUDIO or clip.media_type == "image":
            return ["-an"]
        fade_out_start = max(0.05, clip.duration_sec - 0.02)
        af = (
            f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11,"
            f"afade=t=in:st=0:d=0.02:curve=hsin,"
            f"afade=t=out:st={fade_out_start:.3f}:d=0.02:curve=hsin"
        )
        return ["-af", af, "-c:a", "aac", "-ar", "44100", "-ac", "2"]

    def _post_filters(self, clip: MediaClip) -> list[str]:
        post: list[str] = []
        if ENABLE_COLOR_MATCH and (abs(clip.eq_brightness) > 0.005 or abs(clip.eq_contrast - 1.0) > 0.01):
            post.append(f"eq=brightness={clip.eq_brightness:.3f}:contrast={clip.eq_contrast:.3f}")
        if clip.fade_in_black > 0.05:
            post.append(f"fade=t=in:st=0:d={clip.fade_in_black:.2f}")
        if clip.fade_out_black > 0.05 and clip.duration_sec > clip.fade_out_black + 0.1:
            fade_st = max(0.0, clip.duration_sec - clip.fade_out_black)
            post.append(f"fade=t=out:st={fade_st:.2f}:d={clip.fade_out_black:.2f}")
        return post

    def _encode_single_clip(
        self,
        idx: int,
        clip: MediaClip,
        target_dir: Path,
        out_w: int,
        out_h: int,
        is_vertical: bool,
    ) -> bool:
        out_file = target_dir / f"{idx:03d}_{clip.path.stem}.mp4"
        audio_flags = self._build_audio_flags(clip)
        ar_mismatch = compute_aspect_ratio_mismatch(clip.src_w, clip.src_h, out_w, out_h)
        is_portrait_in_landscape = (not is_vertical) and (clip.src_h > clip.src_w)
        use_blur_bg = (not is_portrait_in_landscape) and AUTO_FILL_CANVAS and (ar_mismatch > BLUR_BG_RATIO_THRESHOLD)
        post_list = self._post_filters(clip)
        post_chain = ("," + ",".join(post_list)) if post_list else ""

        gop_flags = [
            "-c:v", "libx264", "-preset", VN_X264_PRESET, "-crf", "22",
            "-threads", "2", "-pix_fmt", "yuv420p",
            "-r", str(TARGET_FPS),
            "-g", str(GOP_FRAMES), "-keyint_min", str(GOP_FRAMES), "-sc_threshold", "0",
            "-maxrate", "8M", "-bufsize", "16M",
            "-movflags", "+faststart",
        ]

        if use_blur_bg:
            bg_w, bg_h = (180, 320) if is_vertical else (320, 180)
            fc = (
                f"[0:v]split=2[bg][fg];"
                f"[bg]scale={bg_w}:{bg_h}:force_original_aspect_ratio=increase,"
                f"crop={bg_w}:{bg_h},boxblur=4:1,"
                f"scale={out_w}:{out_h}:flags=fast_bilinear,eq=brightness=-0.12[bg_out];"
                f"[fg]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease[fg_out];"
                f"[bg_out][fg_out]overlay=(W-w)/2:(H-h)/2,setsar=1{post_chain}[vout]"
            )
            if clip.media_type == "image":
                cmd = [
                    self.ffmpeg_exe, "-y", "-loop", "1", "-framerate", str(TARGET_FPS),
                    "-i", str(clip.path), "-t", str(clip.duration_sec),
                    "-filter_complex", fc, "-map", "[vout]",
                    *gop_flags, "-an", str(out_file),
                ]
            else:
                map_audio = [] if MUTE_ORIGINAL_VIDEO_AUDIO else ["-map", "0:a?"]
                cmd = [
                    self.ffmpeg_exe, "-y", "-ss", str(clip.start_sec),
                    "-i", str(clip.path), "-t", str(clip.duration_sec),
                    "-filter_complex", fc, "-map", "[vout]", *map_audio,
                    *gop_flags, *audio_flags, str(out_file),
                ]
        else:
            transpose_prefix = ""
            eff_w, eff_h = float(clip.src_w), float(clip.src_h)
            if is_portrait_in_landscape and PORTRAIT_TO_LANDSCAPE_MODE == "rotate_90":
                transpose_dir = 1 if PORTRAIT_ROTATE_DEG >= 0 else 2
                transpose_prefix = f"transpose={transpose_dir},"
                eff_w, eff_h = float(clip.src_h), float(clip.src_w)

            scaled_w = out_w
            scaled_h = max(2, int(round(eff_h * (out_w / max(1.0, eff_w)))))
            scaled_h += scaled_h % 2

            if scaled_h >= out_h:
                crop_y = f"max(0,min({scaled_h}-{out_h},({scaled_h}-{out_h})/2))"
                vf = f"{transpose_prefix}scale={scaled_w}:{scaled_h}:flags=lanczos,crop={out_w}:{out_h}:0:'{crop_y}',setsar=1{post_chain}"
            else:
                vf = f"{transpose_prefix}scale={scaled_w}:{scaled_h}:flags=lanczos,setsar=1{post_chain}"

            if clip.media_type == "image":
                cmd = [
                    self.ffmpeg_exe, "-y", "-loop", "1", "-framerate", str(TARGET_FPS),
                    "-i", str(clip.path), "-t", str(clip.duration_sec),
                    "-vf", vf, *gop_flags, "-an", str(out_file),
                ]
            else:
                cmd = [
                    self.ffmpeg_exe, "-y", "-ss", str(clip.start_sec),
                    "-i", str(clip.path), "-t", str(clip.duration_sec),
                    "-vf", vf, *gop_flags, *audio_flags, str(out_file),
                ]

        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            err_tail = (result.stderr or "").strip().splitlines()[-3:]
            print(f"[VN EDITOR] FFmpeg failed on '{clip.path.name}': {' | '.join(err_tail)}")
            return False
        return True

    def prepare_vn_staging(self, mode: str, clips: list[MediaClip], is_vertical: bool) -> Path | None:
        if not self.ffmpeg_exe:
            print("[VN EDITOR] FFmpeg not found. Install 'imageio-ffmpeg' or add FFmpeg to PATH.")
            return None

        target_dir = STAGING_DIR / mode
        if target_dir.exists():
            shutil.rmtree(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)

        out_w, out_h = (1080, 1920) if is_vertical else (1920, 1080)
        t0 = time.time()
        print(
            f"[VN EDITOR] Encoding {len(clips)} clips for '{mode}' "
            f"({VN_ENCODE_WORKERS} parallel workers, preset={VN_X264_PRESET})..."
        )

        staged_count = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=VN_ENCODE_WORKERS) as pool:
            futs = [
                pool.submit(self._encode_single_clip, idx, clip, target_dir, out_w, out_h, is_vertical)
                for idx, clip in enumerate(clips, start=1)
            ]
            for fut in concurrent.futures.as_completed(futs):
                if fut.result():
                    staged_count += 1

        elapsed = time.time() - t0
        print(f"[VN EDITOR] Staged {staged_count}/{len(clips)} clips in {elapsed:.1f}s -> '{target_dir}'.")
        return target_dir if staged_count > 0 else None

    def auto_upload_to_vn_gui(self, staged_folder: Path, label: str) -> None:
        if not os.path.exists(VN_APP_PATH):
            print(f"[VN EDITOR] VN executable not found at '{VN_APP_PATH}'. Import '{staged_folder}' manually.")
            return

        mp4_files = sorted(staged_folder.glob("*.mp4"))
        if not mp4_files:
            return

        print(f"[VN EDITOR] Launching VN for '{label}' (move mouse to top-left corner to abort)...")
        subprocess.Popen([VN_APP_PATH])
        time.sleep(5.0)
        pyautogui.hotkey("ctrl", "n")
        time.sleep(1.5)

        pyautogui.hotkey("alt", "n")
        time.sleep(0.4)
        pyperclip.copy(str(staged_folder.resolve()))
        pyautogui.hotkey("ctrl", "v")
        pyautogui.press("enter")
        time.sleep(0.8)

        quoted_names = " ".join(f'"{f.name}"' for f in mp4_files)
        if len(quoted_names) < 250:
            pyautogui.hotkey("alt", "n")
            time.sleep(0.3)
            pyperclip.copy(quoted_names)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.3)
            pyautogui.press("enter")
            print(f"[VN EDITOR] Automated batch upload triggered for '{label}' ({len(mp4_files)} clips).")
        else:
            print(
                f"[VN EDITOR] Dialog is open in '{staged_folder}'. "
                f"Press Ctrl+A then Enter in the file list to import all {len(mp4_files)} clips."
            )


# ==========================================
# MAIN EXECUTION PIPELINE
# ==========================================
def run_bot() -> None:
    if AUTO_ADD_MUSIC:
        MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    if ENABLE_TRANSITION_SFX:
        SFX_DIR.mkdir(parents=True, exist_ok=True)

    preset, source_dir, use_capcut, use_vn, include_cta = select_preset_and_folder(initial_dir=Path.home() / "Pictures")
    if not source_dir or not source_dir.exists():
        print("[BOT] Cancelled or invalid folder. Exiting.")
        return

    ffmpeg_exe = resolve_ffmpeg_exe()
    curator = SmartMediaCurator(preset=preset, blur_threshold=65.0, ffmpeg_exe=ffmpeg_exe)

    # Single-pass multi-threaded scan
    scan_data = curator.scan_folder_once(source_dir, recursive=SCAN_SUBFOLDERS)
    longform_clips = curator.build_timeline_from_scan(scan_data, mode="longform")
    shortform_clips = curator.build_timeline_from_scan(scan_data, mode="shortform")

    if not longform_clips and not shortform_clips:
        print(f"[BOT] No valid photos or videos found in '{source_dir}'.")
        return

    targets = []
    if use_capcut:
        targets.append("CapCut")
    if use_vn:
        targets.append("VN")
    target_label = " & ".join(targets) + " Drafts"

    longform_clips, shortform_clips, approved = preview_storyboard_gui(longform_clips, shortform_clips, target_label)
    if not approved:
        print("[BOT] Cancelled from storyboard preview. Exiting.")
        return

    folder_slug = make_folder_slug(source_dir)
    longform_draft_name = f"{folder_slug}_longform"
    shortform_draft_name = f"{folder_slug}_shortform"

    # 1. CapCut Desktop (Default — instant JSON draft build + Daily Food CTA overlay)
    if use_capcut:
        if CAPCUT_DRAFTS_DIR.exists():
            capcut = CapCutBot(CAPCUT_DRAFTS_DIR)
            if longform_clips:
                capcut.build_project(
                    longform_draft_name, longform_clips, MAX_LONGFORM_SEC,
                    is_vertical=False, include_cta=include_cta,
                )
            if shortform_clips:
                capcut.build_project(
                    shortform_draft_name, shortform_clips, MAX_SHORTFORM_SEC,
                    is_vertical=True, include_cta=include_cta,
                )
        else:
            print(f"[CAPCUT] Drafts folder not found: {CAPCUT_DRAFTS_DIR}")
            print("[CAPCUT] Open CapCut Desktop -> Settings -> Project -> Save to, and update CAPCUT_DRAFTS_DIR.")

    # 2. VN Video Editor (Optional — 3x faster CPU staging)
    if use_vn:
        vn_bot = VNEditorBot(ffmpeg_exe=ffmpeg_exe)
        vn_long_dir = vn_bot.prepare_vn_staging(f"{folder_slug}_longform", longform_clips, is_vertical=False) if longform_clips else None
        vn_short_dir = vn_bot.prepare_vn_staging(f"{folder_slug}_shortform", shortform_clips, is_vertical=True) if shortform_clips else None

        if AUTO_LAUNCH_VN_GUI:
            if vn_short_dir:
                vn_bot.auto_upload_to_vn_gui(vn_short_dir, label=f"{shortform_draft_name}")
            if vn_long_dir:
                input(f"\nSave your '{shortform_draft_name}' project in VN, then press Enter here to load '{longform_draft_name}'...")
                vn_bot.auto_upload_to_vn_gui(vn_long_dir, label=f"{longform_draft_name}")


if __name__ == "__main__":
    run_bot()
