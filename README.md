# Video Auto Bot

An automated Python video editing pipeline that turns raw folders of photos and videos into ready-to-polish **Longform (16:9, up to 10 min)** and **Shortform (9:16, up to 3 min)** drafts for **CapCut Desktop** and **VN Video Editor**.

## Key Features
- **Smart Media Curation:** Uses optical flow, sharpness scoring, and burst-photo deduplication to pick the clearest photos and highest-action video segments.
- **Automated Framing & Scaling:** Handles portrait-to-landscape rotation and scaling (`177%` for Longform, `100%` for Shortform) while keeping overlays properly sized.
- **Intro & Branding Support:** Automatically prepends `intro_vid` to Longform drafts (excluded from the 10-minute curated clip budget) and places transparent CTA overlays.
- **Interactive Dark-Slate UI:** Includes style presets (*Cinematic Recap*, *Fast Reel*, *Photo-Heavy Slideshow*), persistent settings, and a visual storyboard preview before generating drafts.
- **Non-Overwriting Drafts:** Saves CapCut projects as `<folder_name>_longform` and `<folder_name>_shortform`.

## Optional Assets
Place any of these inside the project folder to enable extra automation:
- `intro_vid.mp4` (or `.mov` / `.mkv`) — Prepended to the start of Longform drafts.
- `overlays/subscribe_overlay_transparent.mov` — Branded call-to-action overlay.
- `music/` — Background audio tracks.
- `sfx/` — Transition sound effects (`whoosh`, `shutter`).

## How to Run
1. Install Python dependencies (`opencv-python`, `numpy`, `pillow`, `pycapcut`, `pyautogui`, `pyperclip`, `imageio-ffmpeg`).
2. Double-click **`Run_Video_Bot.bat`**.
3. Choose an editing preset, select your media folder, review the storyboard preview, and click **Build**.
4. Open **CapCut Desktop** to view and export your generated drafts.
