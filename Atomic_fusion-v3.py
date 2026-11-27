#!/usr/bin/env python3
"""
Atomic Structure and Nuclear Fusion – Inside the Atom (Ubuntu Edition)
======================================================================
Programmatic 3D scientific documentary generator (1280x720, 24 FPS, ~144s)
engineered for headless execution on Ubuntu Linux (x86_64 & ARM64).
"""

from __future__ import annotations

import gc
import math
import os
import shutil
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

try:
    import numpy as np
except ImportError:
    print("[ERROR] NumPy is missing. Install on Ubuntu via:")
    print("        sudo apt update && sudo apt install -y python3-numpy")
    sys.exit(1)

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    print("[ERROR] Pillow is missing. Install on Ubuntu via:")
    print("        sudo apt update && sudo apt install -y python3-pil")
    sys.exit(1)


# ---------------------------------------------------------------------------
# 1. CONFIGURATION & SCIENTIFIC COLOR PALETTE
# ---------------------------------------------------------------------------
RGB = Tuple[int, int, int]
RGBA = Tuple[int, int, int, int]


@dataclass(frozen=True)
class RenderConfig:
    width: int = 1280
    height: int = 720
    fps: int = 24
    fov_deg: float = 46.0
    output_filename: str = "atomic_structure_and_nuclear_fusion.mp4"
    ffmpeg_preset: str = "medium"
    ffmpeg_threads: int = 0          # 0 lets libx264 automatically use available CPU cores
    ffmpeg_crf: int = 19
    sprite_cache_limit: int = 640
    gc_interval_sec: int = 10


@dataclass(frozen=True)
class Palette:
    bg_top: RGB = (4, 8, 20)
    bg_bottom: RGB = (10, 18, 42)
    proton: RGB = (255, 78, 78)       # +1e positive charge
    neutron: RGB = (95, 175, 255)     # 0 neutral nucleon
    electron: RGB = (60, 255, 215)    # -1e negative charge
    cloud: RGB = (45, 165, 235)       # Quantum probability density
    energy: RGB = (255, 220, 95)      # Fusion energy & strong force
    sun_core: RGB = (255, 245, 200)   # 15M K plasma core
    sun_mid: RGB = (255, 145, 35)     # Convective solar envelope
    text_main: RGB = (242, 247, 255)
    text_sub: RGB = (175, 200, 230)
    accent: RGB = (80, 210, 255)
    panel_bg: RGB = (8, 15, 34)


SCENES: Tuple[Tuple[str, float], ...] = (
    ("SCENE 1: Introduction", 16.0),
    ("SCENE 2: Atomic Structure", 24.0),
    ("SCENE 3: Inside the Nucleus", 22.0),
    ("SCENE 4: Nuclear Fusion Intro", 20.0),
    ("SCENE 5: Nuclear Fusion Reaction", 26.0),
    ("SCENE 6: Fusion in the Sun", 20.0),
    ("SCENE 7: Conclusion", 16.0),
)

CFG = RenderConfig()
PAL = Palette()
TOTAL_DURATION = sum(dur for _, dur in SCENES)
TOTAL_FRAMES = int(round(TOTAL_DURATION * CFG.fps))


# ---------------------------------------------------------------------------
# 2. MATH, EASING & 3D VECTOR UTILITIES
# ---------------------------------------------------------------------------
def clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if val < lo else (hi if val > hi else val)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 == edge0:
        return 0.0
    t = clamp((x - edge0) / (edge1 - edge0))
    return t * t * (3.0 - 2.0 * t)


def ease_in_out_cubic(t: float) -> float:
    t = clamp(t)
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def window_alpha(local_t: float, start_t: float, end_t: float, fade: float = 0.8) -> int:
    if local_t < start_t or local_t > end_t:
        return 0
    fade_in = smoothstep(start_t, start_t + fade, local_t)
    fade_out = 1.0 - smoothstep(end_t - fade, end_t, local_t)
    return int(255 * clamp(fade_in * fade_out))


def rotate_3d(pts: np.ndarray, rx: float = 0.0, ry: float = 0.0, rz: float = 0.0) -> np.ndarray:
    """Applies combined X-Y-Z Euler rotation to an (N, 3) float32 array in one matmul."""
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)

    rot_x = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float32)
    rot_y = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float32)
    rot_z = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)

    mat = rot_z @ rot_y @ rot_x
    return pts @ mat.T


# ---------------------------------------------------------------------------
# 3. 3D CAMERA & RENDER PRIMITIVES
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class Sphere3D:
    pos: np.ndarray
    radius: float
    color: RGB
    glow: float = 0.45
    symbol: str = ""
    alpha: float = 1.0


@dataclass(slots=True)
class Line3D:
    p1: np.ndarray
    p2: np.ndarray
    color: RGBA
    width: int = 2


class Camera3D:
    """Right-handed perspective camera with look-at orthonormal basis."""

    def __init__(
        self,
        pos: Tuple[float, float, float],
        target: Tuple[float, float, float] = (0.0, 0.0, 0.0),
        fov_deg: float = CFG.fov_deg,
    ) -> None:
        self.pos = np.array(pos, dtype=np.float32)
        self.target = np.array(target, dtype=np.float32)
        self.focal = (CFG.width * 0.5) / math.tan(math.radians(fov_deg) * 0.5)

        forward = self.target - self.pos
        norm_f = float(np.linalg.norm(forward))
        self.forward = forward / (norm_f if norm_f > 1e-6 else 1.0)

        world_up = np.array([0.0, 1.0, 0.0], dtype=np.float32)
        right = np.cross(self.forward, world_up)
        norm_r = float(np.linalg.norm(right))
        self.right = np.array([1.0, 0.0, 0.0], dtype=np.float32) if norm_r < 1e-5 else (right / norm_r)
        self.up = np.cross(self.right, self.forward)

    def project(self, pts_3d: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        rel = pts_3d - self.pos[None, :]
        x_cam = rel @ self.right
        y_cam = rel @ self.up
        z_cam = rel @ self.forward

        valid = z_cam > 0.25
        safe_z = np.where(valid, z_cam, 1.0)
        u = CFG.width * 0.5 + (x_cam / safe_z) * self.focal
        v = CFG.height * 0.5 - (y_cam / safe_z) * self.focal
        return u, v, z_cam, valid


# ---------------------------------------------------------------------------
# 4. PROCEDURAL GEOMETRY & SPRITE CACHE
# ---------------------------------------------------------------------------
class AssetFactory:
    """Builds reusable 3D scientific geometry clusters and deep-space backdrops."""

    @staticmethod
    def build_backdrop() -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        y = np.linspace(0.0, 1.0, CFG.height, dtype=np.float32)[:, None, None]
        top = np.array(PAL.bg_top, dtype=np.float32)[None, None, :]
        bot = np.array(PAL.bg_bottom, dtype=np.float32)[None, None, :]
        grad = top * (1.0 - y) + bot * y
        bg = np.broadcast_to(grad, (CFG.height, CFG.width, 3)).astype(np.float32).copy()

        yy, xx = np.mgrid[0:CFG.height, 0:CFG.width].astype(np.float32)
        cx, cy = CFG.width * 0.5, CFG.height * 0.5
        dist = np.sqrt(((xx - cx) / cx) ** 2 + ((yy - cy) / cy) ** 2)
        vig = np.clip(1.08 - 0.35 * (dist ** 1.6), 0.55, 1.0)[:, :, None]
        bg_uint8 = np.clip(bg * vig, 0, 255).astype(np.uint8)

        rng = np.random.default_rng(42)
        count = 260
        stars_3d = np.column_stack([
            rng.uniform(-45.0, 45.0, count),
            rng.uniform(-28.0, 28.0, count),
            rng.uniform(15.0, 85.0, count),
        ]).astype(np.float32)
        brightness = rng.uniform(0.35, 1.0, count).astype(np.float32)
        sizes = rng.choice([1, 1, 1, 2], size=count)
        return bg_uint8, stars_3d, brightness, sizes

    @staticmethod
    def build_nucleus(
        n_protons: int, n_neutrons: int, seed: int = 7, spacing: float = 0.56
    ) -> Tuple[np.ndarray, List[str], np.ndarray]:
        total = n_protons + n_neutrons
        rng = np.random.default_rng(seed)
        positions: List[np.ndarray] = []

        if total == 1:
            positions.append(np.zeros(3, dtype=np.float32))
        elif total == 2:
            positions.append(np.array([-spacing * 0.52, 0.0, 0.0], dtype=np.float32))
            positions.append(np.array([spacing * 0.52, 0.0, 0.0], dtype=np.float32))
        elif total == 3:
            r = spacing * 0.60
            for k in range(3):
                ang = k * (2.0 * math.pi / 3.0)
                positions.append(np.array([r * math.cos(ang), r * math.sin(ang), 0.0], dtype=np.float32))
        elif total == 4:
            s = spacing * 0.42
            for vec in ((1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)):
                positions.append(np.array(vec, dtype=np.float32) * s)
        else:
            golden = math.pi * (3.0 - math.sqrt(5.0))
            placed, shell = 0, 0
            while placed < total:
                cap = 1 if shell == 0 else min(total - placed, int(4 * math.pi * (shell ** 1.65) + 4))
                rad = 0.0 if shell == 0 else spacing * (0.88 * shell)
                for i in range(cap):
                    if cap == 1:
                        vec = np.zeros(3, dtype=np.float32)
                    else:
                        y = 1.0 - (i / float(cap - 1)) * 2.0
                        r_xy = math.sqrt(max(0.0, 1.0 - y * y))
                        theta = golden * i + shell * 0.7
                        vec = np.array([math.cos(theta) * r_xy, y, math.sin(theta) * r_xy], dtype=np.float32) * rad
                    positions.append(vec)
                    placed += 1
                shell += 1

        nucleon_types: List[str] = []
        p_rem, n_rem = n_protons, n_neutrons
        while p_rem > 0 or n_rem > 0:
            if p_rem >= n_rem and p_rem > 0:
                nucleon_types.append("p")
                p_rem -= 1
            elif n_rem > 0:
                nucleon_types.append("n")
                n_rem -= 1

        phases = rng.uniform(0.0, 2.0 * math.pi, size=(total, 3)).astype(np.float32)
        return np.array(positions, dtype=np.float32), nucleon_types, phases

    @staticmethod
    def build_orbital_cloud(n_points: int = 380, seed: int = 101) -> Tuple[np.ndarray, np.ndarray]:
        rng = np.random.default_rng(seed)
        n1 = int(n_points * 0.65)
        r1 = rng.gamma(shape=3.0, scale=1.45, size=n1)
        phi1 = rng.uniform(0, 2 * math.pi, n1)
        cos_t1 = rng.uniform(-1, 1, n1)
        sin_t1 = np.sqrt(1 - cos_t1 ** 2)
        pts1 = np.column_stack([r1 * sin_t1 * np.cos(phi1), r1 * cos_t1, r1 * sin_t1 * np.sin(phi1)])

        n2 = n_points - n1
        r2 = rng.gamma(shape=4.0, scale=1.55, size=n2)
        phi2 = rng.uniform(0, 2 * math.pi, n2)
        cos_t2 = rng.choice([-1.0, 1.0], size=n2) * (rng.uniform(0.35, 1.0, n2) ** 0.5)
        sin_t2 = np.sqrt(1 - cos_t2 ** 2)
        pts2 = np.column_stack([
            r2 * sin_t2 * np.cos(phi2) * 1.15,
            r2 * cos_t2 * 0.85,
            r2 * sin_t2 * np.sin(phi2) * 1.15,
        ])

        pts = np.vstack([pts1, pts2]).astype(np.float32)
        weights = rng.uniform(0.25, 0.95, size=n_points).astype(np.float32)
        return pts, weights


class SpriteCache:
    """
    Caches Blinn-Phong shaded 3D sphere sprites with quantized opacity steps,
    eliminating per-frame NumPy array conversions during compositing.
    """

    def __init__(self, max_entries: int = CFG.sprite_cache_limit) -> None:
        self._cache: Dict[Tuple, Tuple[Image.Image, int]] = {}
        self.max_entries = max_entries

    def get_sphere(
        self,
        color_rgb: RGB,
        radius_px: float,
        glow_strength: float = 0.45,
        symbol: str = "",
        alpha_scale: float = 1.0,
    ) -> Tuple[Optional[Image.Image], int]:
        a_step = max(0, min(20, int(round(alpha_scale * 20))))
        if a_step == 0:
            return None, 0

        r_int = max(3, int(round(radius_px)))
        glow_q = round(glow_strength, 2)
        key = (color_rgb, r_int, glow_q, symbol, a_step)
        if key in self._cache:
            return self._cache[key]

        base_key = (color_rgb, r_int, glow_q, symbol, 20)
        if base_key in self._cache:
            base_img, center = self._cache[base_key]
        else:
            base_img, center = self._render_base_sphere(color_rgb, r_int, glow_strength, symbol)
            self._store(base_key, (base_img, center))

        if a_step == 20:
            return base_img, center

        factor = a_step / 20.0
        r, g, b, a = base_img.split()
        a_scaled = a.point(lambda p: int(p * factor))
        scaled_img = Image.merge("RGBA", (r, g, b, a_scaled))
        self._store(key, (scaled_img, center))
        return scaled_img, center

    def _store(self, key: Tuple, value: Tuple[Image.Image, int]) -> None:
        if len(self._cache) >= self.max_entries:
            self._cache.clear()
        self._cache[key] = value

    @staticmethod
    def _render_base_sphere(
        color_rgb: RGB, r_int: int, glow_strength: float, symbol: str
    ) -> Tuple[Image.Image, int]:
        pad = int(r_int * (1.40 if glow_strength > 0 else 0.15))
        size = (r_int + pad) * 2 + 1
        center = r_int + pad

        y, x = np.mgrid[-center : size - center, -center : size - center].astype(np.float32)
        dist = np.sqrt(x * x + y * y)
        inv_r = 1.0 / max(1.0, float(r_int))
        norm_r = dist * inv_r

        rgba = np.zeros((size, size, 4), dtype=np.float32)
        base_col = np.array(color_rgb, dtype=np.float32)

        if glow_strength > 0.0:
            g_mask = (norm_r >= 0.85) & (norm_r <= 2.30)
            g_t = np.clip((2.30 - norm_r[g_mask]) / 1.45, 0.0, 1.0)
            rgba[g_mask, :3] = np.minimum(255.0, base_col * 1.15)
            rgba[g_mask, 3] = (g_t ** 2.4) * glow_strength * 255.0

        s_mask = norm_r <= 1.04
        nx = x[s_mask] * inv_r
        ny = y[s_mask] * inv_r
        nz = np.sqrt(np.clip(1.0 - (nx * nx + ny * ny), 0.0, 1.0))

        diff = np.clip(nx * (-0.55) + ny * (-0.55) + nz * 0.63, 0.0, 1.0)
        spec = np.clip(nx * (-0.32) + ny * (-0.32) + nz * 0.89, 0.0, 1.0) ** 28
        rim = ((1.0 - nz) ** 2.6) * 0.42
        shade = 0.24 + 0.76 * diff + rim

        for c in range(3):
            rgba[s_mask, c] = np.clip(base_col[c] * shade + 235.0 * spec * 0.72, 0.0, 255.0)

        edge_aa = np.clip((1.04 - norm_r[s_mask]) / 0.06, 0.0, 1.0)
        rgba[s_mask, 3] = np.maximum(rgba[s_mask, 3], edge_aa * 255.0)

        img = Image.fromarray(rgba.astype(np.uint8), mode="RGBA")

        if symbol and r_int >= 12:
            draw = ImageDraw.Draw(img)
            lw = max(2, r_int // 7)
            s_len = max(4, int(r_int * 0.36))
            draw.line([(center - s_len, center), (center + s_len, center)], fill=(255, 255, 255, 230), width=lw)
            if symbol == "+":
                draw.line([(center, center - s_len), (center, center + s_len)], fill=(255, 255, 255, 230), width=lw)

        return img, center


# ---------------------------------------------------------------------------
# 5. DOCUMENTARY TYPOGRAPHY & HUD OVERLAYS (UBUNTU FONT PATHS)
# ---------------------------------------------------------------------------
class DocumentaryHUD:
    """Handles readable scientific typography, callout lines, and glass info panels."""

    def __init__(self) -> None:
        self.fonts = self._load_fonts()

    @staticmethod
    def _load_fonts() -> Dict[str, ImageFont.ImageFont]:
        bold_paths = (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        )
        reg_paths = (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        )
        bold_file = next((p for p in bold_paths if os.path.exists(p)), None)
        reg_file = next((p for p in reg_paths if os.path.exists(p)), None)

        def load(path: Optional[str], size: int) -> ImageFont.ImageFont:
            if path:
                try:
                    return ImageFont.truetype(path, size)
                except Exception:
                    pass
            return ImageFont.load_default()

        return {
            "hero": load(bold_file, 58),
            "title": load(bold_file, 34),
            "subtitle": load(reg_file, 22),
            "body": load(reg_file, 20),
            "body_bold": load(bold_file, 20),
            "label": load(bold_file, 17),
            "small": load(reg_file, 15),
            "equation": load(bold_file, 36),
        }

    def centered_text(self, draw: ImageDraw.ImageDraw, y: int, text: str, font_key: str, color: RGB, alpha: int) -> None:
        if alpha <= 5 or not text:
            return
        font = self.fonts[font_key]
        bbox = draw.textbbox((0, 0), text, font=font)
        x = (CFG.width - (bbox[2] - bbox[0])) // 2
        draw.text((x + 2, y + 2), text, font=font, fill=(0, 4, 12, int(alpha * 0.85)))
        draw.text((x, y), text, font=font, fill=(*color, alpha))

    def callout(
        self,
        draw: ImageDraw.ImageDraw,
        anchor: Tuple[float, float],
        elbow: Tuple[float, float],
        end: Tuple[float, float],
        title: str,
        subtitle: str,
        color: RGB,
        alpha: int,
        align: str = "left",
    ) -> None:
        if alpha <= 5:
            return
        ax, ay = int(anchor[0]), int(anchor[1])
        ex, ey = int(elbow[0]), int(elbow[1])
        tx, ty = int(end[0]), int(end[1])

        line_col = (*color, alpha)
        sub_col = (*PAL.text_sub, alpha)

        draw.ellipse([ax - 6, ay - 6, ax + 6, ay + 6], outline=line_col, width=2)
        draw.ellipse([ax - 3, ay - 3, ax + 3, ay + 3], fill=(255, 255, 255, alpha))
        draw.line([(ax, ay), (ex, ey), (tx, ty)], fill=line_col, width=2)

        if align == "left":
            draw.text((tx + 8, ty - 22), title, font=self.fonts["label"], fill=line_col)
            if subtitle:
                draw.text((tx + 8, ty - 2), subtitle, font=self.fonts["small"], fill=sub_col)
        else:
            w1 = draw.textbbox((0, 0), title, font=self.fonts["label"])[2]
            draw.text((tx - w1 - 8, ty - 22), title, font=self.fonts["label"], fill=line_col)
            if subtitle:
                w2 = draw.textbbox((0, 0), subtitle, font=self.fonts["small"])[2]
                draw.text((tx - w2 - 8, ty - 2), subtitle, font=self.fonts["small"], fill=sub_col)

    def info_panel(
        self,
        draw: ImageDraw.ImageDraw,
        box: Tuple[int, int, int, int],
        lines: Sequence[Tuple[str, str, RGB]],
        alpha: int,
        border_color: RGB = PAL.accent,
    ) -> None:
        if alpha <= 5:
            return
        x0, y0, x1, y1 = box
        draw.rounded_rectangle(
            [x0, y0, x1, y1],
            radius=12,
            fill=(*PAL.panel_bg, int(alpha * 0.76)),
            outline=(*border_color, int(alpha * 0.85)),
            width=2,
        )
        cy = y0 + 14
        for text, font_key, col in lines:
            draw.text((x0 + 18, cy), text, font=self.fonts[font_key], fill=(*col, alpha))
            cy += 27 if font_key in ("body", "body_bold") else 23

    def header_and_progress(
        self, draw: ImageDraw.ImageDraw, scene_idx: int, scene_title: str, local_t: float, dur: float, frame_idx: int
    ) -> None:
        a = window_alpha(local_t, 0.2, dur - 0.3, 0.6)
        if a > 5:
            tag = f"0{scene_idx + 1}  |  {scene_title.upper()}"
            draw.text((42, 28), tag, font=self.fonts["small"], fill=(120, 195, 245, int(a * 0.9)))
            draw.line([(42, 50), (350, 50)], fill=(80, 180, 240, int(a * 0.5)), width=1)

        prog_w = int((frame_idx / max(1, TOTAL_FRAMES - 1)) * CFG.width)
        draw.rectangle([0, CFG.height - 4, prog_w, CFG.height], fill=(*PAL.accent, 180))


# ---------------------------------------------------------------------------
# 6. SCENE DIRECTOR & 3D COMPOSITOR
# ---------------------------------------------------------------------------
class AtomicDocumentary:
    """Orchestrates all 7 scientific scenes and renders sequential RGB frames."""

    def __init__(self) -> None:
        self.bg_base, self.stars_3d, self.star_bright, self.star_sizes = AssetFactory.build_backdrop()
        self.sprites = SpriteCache()
        self.hud = DocumentaryHUD()

        self.c12_pos, self.c12_types, self.c12_phases = AssetFactory.build_nucleus(6, 6, seed=12, spacing=0.55)
        self.cloud_pts, self.cloud_weights = AssetFactory.build_orbital_cloud(n_points=380, seed=99)
        self.d1_pos, self.d1_types, _ = AssetFactory.build_nucleus(1, 1, seed=21, spacing=0.58)
        self.d2_pos, self.d2_types, _ = AssetFactory.build_nucleus(1, 1, seed=22, spacing=0.58)
        self.he3_pos, self.he3_types, _ = AssetFactory.build_nucleus(2, 1, seed=31, spacing=0.58)
        self.he4_pos, self.he4_types, _ = AssetFactory.build_nucleus(2, 2, seed=44, spacing=0.52)

        rng = np.random.default_rng(77)
        phi = rng.uniform(0, 2 * math.pi, 280)
        cos_t = rng.uniform(-1, 1, 280)
        sin_t = np.sqrt(1 - cos_t ** 2)
        rad = rng.uniform(2.6, 4.3, 280)
        self.sun_pts = np.column_stack([rad * sin_t * np.cos(phi), rad * cos_t, rad * sin_t * np.sin(phi)]).astype(
            np.float32
        )

    def _draw_stars(self, draw: ImageDraw.ImageDraw, cam: Camera3D, t: float) -> None:
        u, v, _, valid = cam.project(self.stars_3d)
        in_bounds = valid & (u >= 0) & (u < CFG.width) & (v >= 0) & (v < CFG.height)
        for idx in np.flatnonzero(in_bounds):
            sx, sy = int(u[idx]), int(v[idx])
            twinkle = 0.78 + 0.22 * math.sin(t * 2.1 + idx * 1.7)
            a = int(210 * self.star_bright[idx] * twinkle)
            r = int(self.star_sizes[idx])
            draw.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(210, 230, 255, a))

    def _compose_3d(
        self,
        frame_img: Image.Image,
        draw: ImageDraw.ImageDraw,
        cam: Camera3D,
        spheres: Sequence[Sphere3D],
        lines: Optional[Sequence[Line3D]] = None,
    ) -> None:
        if lines:
            for ln in lines:
                u, v, _, valid = cam.project(np.vstack([ln.p1, ln.p2]))
                if valid[0] and valid[1]:
                    draw.line([(float(u[0]), float(v[0])), (float(u[1]), float(v[1]))], fill=ln.color, width=ln.width)

        if not spheres:
            return

        coords = np.array([s.pos for s in spheres], dtype=np.float32)
        u, v, z, valid = cam.project(coords)
        in_view = valid & (u >= -180) & (u <= CFG.width + 180) & (v >= -180) & (v <= CFG.height + 180)
        visible_indices = np.flatnonzero(in_view)
        if len(visible_indices) == 0:
            return

        sorted_indices = visible_indices[np.argsort(-z[visible_indices])]
        for idx in sorted_indices:
            sp = spheres[idx]
            radius_px = (sp.radius / float(z[idx])) * cam.focal
            if radius_px < 1.2:
                continue

            sprite, center = self.sprites.get_sphere(
                sp.color, radius_px, glow_strength=sp.glow, symbol=sp.symbol, alpha_scale=sp.alpha
            )
            if sprite is not None:
                frame_img.paste(sprite, (int(round(float(u[idx]) - center)), int(round(float(v[idx]) - center))), sprite)

    def _build_atom(
        self,
        t: float,
        nucleus_scale: float = 1.0,
        cloud_alpha: float = 0.55,
        electron_count: int = 6,
        show_symbols: bool = False,
        jitter_amp: float = 0.035,
    ) -> List[Sphere3D]:
        objs: List[Sphere3D] = []

        objs.append(
            Sphere3D(
                pos=np.zeros(3, dtype=np.float32),
                radius=1.85 * nucleus_scale,
                color=PAL.accent,
                glow=0.35,
                alpha=0.18,
            )
        )

        rot_pos = rotate_3d(self.c12_pos * nucleus_scale, rx=t * 0.28, ry=t * 0.42, rz=t * 0.15)
        for i, ptype in enumerate(self.c12_types):
            vib = np.sin(t * 5.5 + self.c12_phases[i]) * jitter_amp * nucleus_scale
            is_p = ptype == "p"
            objs.append(
                Sphere3D(
                    pos=rot_pos[i] + vib,
                    radius=0.44 * nucleus_scale,
                    color=PAL.proton if is_p else PAL.neutron,
                    glow=0.42,
                    symbol=("+" if is_p else "") if show_symbols else "",
                )
            )

        if cloud_alpha > 0.01:
            c_rot = rotate_3d(self.cloud_pts, rx=t * 0.08, ry=-t * 0.14)
            for i in range(len(c_rot)):
                pulse = 0.75 + 0.25 * math.sin(t * 2.4 + i * 0.37)
                objs.append(
                    Sphere3D(
                        pos=c_rot[i],
                        radius=0.09,
                        color=PAL.cloud,
                        glow=0.65,
                        alpha=clamp(cloud_alpha * float(self.cloud_weights[i]) * pulse, 0.0, 0.85),
                    )
                )

        for e_idx in range(electron_count):
            incl = (e_idx * math.pi / max(1, electron_count)) + 0.35
            azim = e_idx * 2.0 * math.pi / max(1, electron_count)
            orbit_r = 4.6 + (e_idx % 2) * 1.35
            ang = t * (1.85 - (e_idx % 2) * 0.35) + e_idx * 1.15
            r_mod = orbit_r + 0.32 * math.sin(t * 3.1 + e_idx * 2.1)
            raw = np.array(
                [[r_mod * math.cos(ang), r_mod * math.sin(ang) * math.sin(incl), r_mod * math.sin(ang) * math.cos(incl)]],
                dtype=np.float32,
            )
            epos = rotate_3d(raw, ry=azim)[0]
            objs.append(
                Sphere3D(
                    pos=epos,
                    radius=0.22,
                    color=PAL.electron,
                    glow=1.15,
                    symbol="-" if show_symbols else "",
                    alpha=0.95,
                )
            )

        return objs

    def _scene_1(self, local_t: float, dur: float, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        prog = ease_in_out_cubic(local_t / dur)
        cam = Camera3D(pos=(math.sin(local_t * 0.25) * 1.4, lerp(3.5, 1.1, prog), lerp(29.0, 15.2, prog)))
        self._draw_stars(draw, cam, local_t)

        appear = smoothstep(0.5, 4.5, local_t)
        objs = self._build_atom(local_t, nucleus_scale=lerp(0.2, 1.0, appear), cloud_alpha=0.52 * appear)
        self._compose_3d(img, draw, cam, objs)

        a_title = window_alpha(local_t, 1.2, 8.8, 1.1)
        self.hud.centered_text(draw, 115, "INSIDE THE ATOM", "hero", PAL.text_main, a_title)
        self.hud.centered_text(draw, 186, "ATOMIC STRUCTURE  &  NUCLEAR FUSION", "subtitle", PAL.accent, a_title)

        a_sub = window_alpha(local_t, 7.5, dur - 0.6, 1.0)
        self.hud.centered_text(draw, CFG.height - 95, "Everything around us is made of atoms.", "title", PAL.text_main, a_sub)

    def _scene_2(self, local_t: float, dur: float, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        ang = local_t * 0.22
        cam = Camera3D(pos=(math.sin(ang) * 14.5, 2.2, math.cos(ang) * 14.5), target=(0.0, -0.2, 0.0))
        self._draw_stars(draw, cam, local_t)

        objs = self._build_atom(local_t, nucleus_scale=1.05, cloud_alpha=0.58, show_symbols=True)
        self._compose_3d(img, draw, cam, objs)

        rot_pos = rotate_3d(self.c12_pos * 1.05, rx=local_t * 0.28, ry=local_t * 0.42, rz=local_t * 0.15)
        p_idx = next(i for i, t_ in enumerate(self.c12_types) if t_ == "p")
        n_idx = next(i for i, t_ in enumerate(self.c12_types) if t_ == "n")
        e_anchor = objs[-1].pos

        u, v, _, _ = cam.project(np.vstack([rot_pos[p_idx], rot_pos[n_idx], e_anchor]))
        a_lbl = window_alpha(local_t, 1.2, dur - 1.0, 0.9)
        self.hud.callout(
            draw, (u[0], v[0]), (u[0] - 95, v[0] - 75), (u[0] - 165, v[0] - 75),
            "PROTON (+1e)", "Positive electric charge", PAL.proton, a_lbl, align="right"
        )
        self.hud.callout(
            draw, (u[1], v[1]), (u[1] - 95, v[1] + 85), (u[1] - 165, v[1] + 85),
            "NEUTRON (0)", "Electrically neutral nucleon", PAL.neutron, a_lbl, align="right"
        )
        self.hud.callout(
            draw, (u[2], v[2]), (u[2] + 85, v[2] - 55), (u[2] + 150, v[2] - 55),
            "ELECTRON (-1e)", "Negative charge in orbital cloud", PAL.electron, a_lbl, align="left"
        )

        a_note = window_alpha(local_t, 5.5, dur - 0.6, 1.0)
        self.hud.info_panel(
            draw,
            (42, CFG.height - 122, CFG.width - 42, CFG.height - 34),
            [
                ("Quantum Mechanical Model:", "body_bold", PAL.accent),
                (
                    "Electrons do not follow fixed planetary tracks; the surrounding cloud shows where an electron is most likely to be found.",
                    "body",
                    PAL.text_main,
                ),
            ],
            a_note,
        )

    def _scene_3(self, local_t: float, dur: float, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        zoom_t = smoothstep(0.0, 3.8, local_t)
        cam_dist = lerp(14.5, 5.6, zoom_t)
        ang = local_t * 0.34
        cam = Camera3D(pos=(math.sin(ang) * cam_dist - 1.3, 1.1, math.cos(ang) * cam_dist), target=(-1.3, -0.1, 0.0))
        self._draw_stars(draw, cam, local_t)

        cloud_fade = 0.45 * (1.0 - smoothstep(0.0, 3.0, local_t))
        objs = self._build_atom(
            local_t,
            nucleus_scale=1.22,
            cloud_alpha=cloud_fade,
            electron_count=6 if cloud_fade > 0.05 else 0,
            show_symbols=True,
            jitter_amp=0.045,
        )

        rot_pos = rotate_3d(self.c12_pos * 1.22, rx=local_t * 0.28, ry=local_t * 0.42, rz=local_t * 0.15)
        pulse_a = int(115 + 55 * math.sin(local_t * 4.5))
        force_lines = [
            Line3D(rot_pos[i], rot_pos[j], (*PAL.energy, pulse_a), 2)
            for i in range(len(rot_pos))
            for j in range(i + 1, len(rot_pos))
            if float(np.linalg.norm(rot_pos[i] - rot_pos[j])) < 1.25
        ]
        self._compose_3d(img, draw, cam, objs, lines=force_lines)

        self.hud.info_panel(
            draw,
            (650, 92, CFG.width - 42, 265),
            [
                ("1. Protons Define the Element", "body_bold", PAL.proton),
                ("The proton count (atomic number Z)", "body", PAL.text_main),
                ("uniquely determines chemical identity", "body", PAL.text_main),
                ("(e.g., 1 = Hydrogen, 6 = Carbon).", "body", PAL.text_sub),
            ],
            window_alpha(local_t, 2.0, dur - 0.6, 0.9),
            border_color=PAL.proton,
        )
        self.hud.info_panel(
            draw,
            (650, 285, CFG.width - 42, 435),
            [
                ("2. Neutrons & Nuclear Stability", "body_bold", PAL.neutron),
                ("Neutrons add mass and act as nuclear", "body", PAL.text_main),
                ("buffers that prevent instability.", "body", PAL.text_main),
            ],
            window_alpha(local_t, 5.2, dur - 0.6, 0.9),
            border_color=PAL.neutron,
        )
        self.hud.info_panel(
            draw,
            (650, 455, CFG.width - 42, 635),
            [
                ("3. Strong Nuclear Force", "body_bold", PAL.energy),
                ("At ~1 femtometer range, the strong", "body", PAL.text_main),
                ("force binds protons and neutrons", "body", PAL.text_main),
                ("despite electrostatic repulsion.", "body", PAL.text_sub),
            ],
            window_alpha(local_t, 8.5, dur - 0.6, 0.9),
            border_color=PAL.energy,
        )

    def _scene_4(self, local_t: float, dur: float, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        cam = Camera3D(pos=(0.0, 1.3, 12.2), target=(0.0, -0.1, 0.0))
        self._draw_stars(draw, cam, local_t)

        approach = ease_in_out_cubic(clamp(local_t / (dur * 0.85)))
        sep = lerp(4.6, 1.55, approach)

        objs: List[Sphere3D] = []
        d1_rot = rotate_3d(self.d1_pos, rx=local_t * 0.7, ry=local_t * 0.9)
        for i, ptype in enumerate(self.d1_types):
            objs.append(
                Sphere3D(
                    pos=d1_rot[i] + np.array([-sep, 0.15 * math.sin(local_t * 2.5), 0.0], dtype=np.float32),
                    radius=0.56,
                    color=PAL.proton if ptype == "p" else PAL.neutron,
                    glow=0.55,
                    symbol="+" if ptype == "p" else "",
                )
            )

        d2_rot = rotate_3d(self.d2_pos, rx=-local_t * 0.8, ry=local_t * 0.65)
        for i, ptype in enumerate(self.d2_types):
            objs.append(
                Sphere3D(
                    pos=d2_rot[i] + np.array([sep, -0.15 * math.sin(local_t * 2.5), 0.0], dtype=np.float32),
                    radius=0.56,
                    color=PAL.proton if ptype == "p" else PAL.neutron,
                    glow=0.55,
                    symbol="+" if ptype == "p" else "",
                )
            )

        rep_lines: List[Line3D] = []
        barrier = smoothstep(4.2, 1.6, sep)
        if barrier > 0.05:
            a_rep = int(190 * barrier)
            for k in (-1, 0, 1):
                y_off = k * 0.42
                rep_lines.append(
                    Line3D(
                        np.array([-sep + 0.75, y_off, 0.0], dtype=np.float32),
                        np.array([sep - 0.75, y_off, 0.0], dtype=np.float32),
                        (255, 110, 90, a_rep),
                        2,
                    )
                )

        self._compose_3d(img, draw, cam, objs, lines=rep_lines)

        u, v, _, _ = cam.project(np.array([[-sep, 0.8, 0.0], [sep, 0.8, 0.0]], dtype=np.float32))
        a_lbl = window_alpha(local_t, 0.8, dur - 0.8, 0.8)
        self.hud.callout(
            draw, (u[0], v[0]), (u[0] - 45, v[0] - 65), (u[0] - 110, v[0] - 65),
            "DEUTERIUM (²H)", "1 Proton + 1 Neutron", PAL.accent, a_lbl, align="right"
        )
        self.hud.callout(
            draw, (u[1], v[1]), (u[1] + 45, v[1] - 65), (u[1] + 110, v[1] - 65),
            "DEUTERIUM (²H)", "1 Proton + 1 Neutron", PAL.accent, a_lbl, align="left"
        )

        self.hud.info_panel(
            draw,
            (110, CFG.height - 155, CFG.width - 110, CFG.height - 42),
            [
                ("What is Nuclear Fusion?", "body_bold", PAL.accent),
                ("Nuclear fusion is the process in which two light atomic nuclei combine to form a heavier nucleus.", "body", PAL.text_main),
            ],
            window_alpha(local_t, 1.5, 10.5, 0.9),
        )
        self.hud.info_panel(
            draw,
            (110, CFG.height - 165, CFG.width - 110, CFG.height - 38),
            [
                ("Overcoming Electrostatic Repulsion (Coulomb Barrier)", "body_bold", PAL.proton),
                ("Both nuclei are positively charged and strongly repel each other. Extreme temperatures (millions of °C)", "body", PAL.text_main),
                ("and high pressure give nuclei enough kinetic energy to get close enough for the strong force to bind them.", "body", PAL.text_sub),
            ],
            window_alpha(local_t, 10.2, dur - 0.5, 0.9),
            border_color=PAL.proton,
        )

    def _scene_5(self, local_t: float, dur: float, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        cam = Camera3D(pos=(0.0, 1.1, 11.8), target=(0.0, -0.15, 0.0))
        self._draw_stars(draw, cam, local_t)

        t_collide = 6.5
        objs: List[Sphere3D] = []

        if local_t < t_collide:
            p = ease_in_out_cubic(local_t / t_collide)
            sep = lerp(4.2, 0.32, p)
            d1_rot = rotate_3d(self.d1_pos, rx=local_t * 1.4, ry=local_t * 1.8)
            d2_rot = rotate_3d(self.d2_pos, rx=-local_t * 1.5, ry=local_t * 1.3)

            for i, ptype in enumerate(self.d1_types):
                objs.append(
                    Sphere3D(
                        pos=d1_rot[i] + np.array([-sep, 0.0, 0.0], dtype=np.float32),
                        radius=0.56,
                        color=PAL.proton if ptype == "p" else PAL.neutron,
                        glow=0.65,
                        symbol="+" if ptype == "p" else "",
                    )
                )
            for i, ptype in enumerate(self.d2_types):
                objs.append(
                    Sphere3D(
                        pos=d2_rot[i] + np.array([sep, 0.0, 0.0], dtype=np.float32),
                        radius=0.56,
                        color=PAL.proton if ptype == "p" else PAL.neutron,
                        glow=0.65,
                        symbol="+" if ptype == "p" else "",
                    )
                )
        else:
            dt = local_t - t_collide
            recoil_p = smoothstep(0.0, 5.5, dt)

            he3_center = np.array([lerp(-0.15, -1.55, recoil_p), 0.15, 0.0], dtype=np.float32)
            he3_rot = rotate_3d(self.he3_pos, rx=dt * 0.45, ry=dt * 0.65)
            for i, ptype in enumerate(self.he3_types):
                objs.append(
                    Sphere3D(
                        pos=he3_rot[i] + he3_center,
                        radius=0.58,
                        color=PAL.proton if ptype == "p" else PAL.neutron,
                        glow=0.72,
                        symbol="+" if ptype == "p" else "",
                    )
                )

            n_pos = np.array([lerp(0.25, 3.65, recoil_p), lerp(0.0, 0.65, recoil_p), 0.1], dtype=np.float32)
            objs.append(Sphere3D(pos=n_pos, radius=0.54, color=PAL.neutron, glow=1.15))

            p_branch_alpha = smoothstep(1.5, 4.0, dt) * 0.48
            if p_branch_alpha > 0.02:
                p_pos = np.array([lerp(0.25, 3.25, recoil_p), lerp(0.0, -1.15, recoil_p), -0.3], dtype=np.float32)
                objs.append(
                    Sphere3D(pos=p_pos, radius=0.44, color=PAL.proton, glow=0.75, symbol="+", alpha=p_branch_alpha)
                )

            cx_px, cy_px = CFG.width // 2, CFG.height // 2 - 15
            for wave_i in range(4):
                w_age = dt - wave_i * 0.55
                if 0.0 < w_age < 5.5:
                    rad_px = int(w_age * 165)
                    w_alpha = int(220 * ((1.0 - w_age / 5.5) ** 1.6))
                    draw.ellipse(
                        [cx_px - rad_px, cy_px - rad_px, cx_px + rad_px, cy_px + rad_px],
                        outline=(*PAL.energy, w_alpha),
                        width=4 if wave_i == 0 else 2,
                    )

            if dt < 1.8:
                flash_a = int(235 * ((1.0 - dt / 1.8) ** 2))
                r_flash = int(35 + dt * 110)
                draw.ellipse(
                    [cx_px - r_flash, cy_px - r_flash, cx_px + r_flash, cy_px + r_flash],
                    fill=(255, 245, 195, flash_a),
                )

            a_prod = window_alpha(local_t, 8.2, dur - 0.8, 0.8)
            u_p, v_p, _, _ = cam.project(np.vstack([he3_center, n_pos]))
            self.hud.callout(
                draw, (u_p[0], v_p[0] - 25), (u_p[0] - 55, v_p[0] - 85), (u_p[0] - 125, v_p[0] - 85),
                "HELIUM-3 (³He)", "2 Protons + 1 Neutron", PAL.energy, a_prod, align="right"
            )
            self.hud.callout(
                draw, (u_p[1], v_p[1] - 18), (u_p[1] + 45, v_p[1] - 75), (u_p[1] + 105, v_p[1] - 75),
                "RELEASED NEUTRON (¹n)", "Carries kinetic fusion energy", PAL.neutron, a_prod, align="left"
            )

        self._compose_3d(img, draw, cam, objs)

        self.hud.centered_text(
            draw, 78, "²H  +  ²H   →   ³He  +  ¹n   (+ Energy)", "equation", PAL.energy, window_alpha(local_t, 2.0, dur - 0.5, 0.9)
        )
        self.hud.info_panel(
            draw,
            (85, CFG.height - 188, CFG.width - 85, CFG.height - 66),
            [
                ("Mass-Energy Equivalence:   E = mc²", "body_bold", PAL.energy),
                ("The fused products (³He + ¹n) have slightly less total mass than the original two ²H nuclei.", "body", PAL.text_main),
                ("This missing mass (Δm) is converted directly into kinetic and radiant energy (3.27 MeV per reaction).", "body", PAL.text_sub),
            ],
            window_alpha(local_t, 9.5, dur - 0.5, 0.9),
            border_color=PAL.energy,
        )
        self.hud.centered_text(
            draw,
            CFG.height - 36,
            "Note: Simplified conceptual schematic illustrating nuclear rearrangement — not a literal optical microscope view.",
            "small",
            PAL.text_sub,
            window_alpha(local_t, 1.0, dur - 0.3, 0.8),
        )

    def _scene_6(self, local_t: float, dur: float, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        zoom = ease_in_out_cubic(clamp(local_t / 6.5))
        cam = Camera3D(pos=(0.0, 0.4, lerp(17.5, 7.2, zoom)))
        self._draw_stars(draw, cam, local_t)

        objs: List[Sphere3D] = []
        shell_alpha = lerp(0.88, 0.14, zoom)
        sun_rot = rotate_3d(self.sun_pts, rx=local_t * 0.12, ry=local_t * 0.22)
        for i in range(len(sun_rot)):
            objs.append(
                Sphere3D(
                    pos=sun_rot[i],
                    radius=0.48,
                    color=PAL.sun_core if (i % 3 == 0) else PAL.sun_mid,
                    glow=0.85,
                    alpha=shell_alpha,
                )
            )

        objs.append(
            Sphere3D(
                pos=np.zeros(3, dtype=np.float32),
                radius=lerp(2.6, 1.8, zoom),
                color=PAL.energy,
                glow=1.35,
                alpha=lerp(0.85, 0.25, zoom),
            )
        )

        core_vis = smoothstep(2.5, 5.5, local_t)
        if core_vis > 0.02:
            cycle_t = (local_t * 0.55) % 4.0
            he4_rot = rotate_3d(self.he4_pos, rx=local_t * 0.8, ry=local_t * 1.1)
            for i, ptype in enumerate(self.he4_types):
                objs.append(
                    Sphere3D(
                        pos=he4_rot[i],
                        radius=0.45,
                        color=PAL.proton if ptype == "p" else PAL.neutron,
                        glow=0.9,
                        alpha=core_vis,
                    )
                )

            for k in range(12):
                ang = k * (2.0 * math.pi / 12.0) + local_t * 1.15
                rad = 2.6 - 1.3 * ((cycle_t + k * 0.3) % 1.0)
                y_wobble = math.sin(local_t * 2.5 + k) * 0.85
                objs.append(
                    Sphere3D(
                        pos=np.array([rad * math.cos(ang), y_wobble, rad * math.sin(ang)], dtype=np.float32),
                        radius=0.28,
                        color=PAL.proton,
                        glow=0.95,
                        alpha=core_vis * 0.9,
                    )
                )

        self._compose_3d(img, draw, cam, objs)

        self.hud.centered_text(draw, 76, "Fusion powers the stars.", "hero", PAL.sun_core, window_alpha(local_t, 1.2, dur - 0.6, 0.9))
        self.hud.info_panel(
            draw,
            (95, CFG.height - 168, CFG.width - 95, CFG.height - 42),
            [
                ("Solar Core Proton-Proton Chain  (Core Temp: ~15 Million °C)", "body_bold", PAL.energy),
                ("Deep inside the Sun, intense gravitational pressure fuses hydrogen nuclei (¹H) step-by-step into helium (⁴He),", "body", PAL.text_main),
                ("releasing the light and heat that sustain life on Earth.", "body", PAL.text_sub),
            ],
            window_alpha(local_t, 4.8, dur - 0.6, 0.9),
            border_color=PAL.sun_mid,
        )

    def _scene_7(self, local_t: float, dur: float, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        zoom_out = ease_in_out_cubic(clamp(local_t / 4.5))
        cam = Camera3D(pos=(lerp(-3.5, -4.4, zoom_out), 1.4, lerp(7.5, 16.8, zoom_out)), target=(-2.2, 0.0, 0.0))
        self._draw_stars(draw, cam, local_t)

        objs = self._build_atom(local_t, nucleus_scale=1.05, cloud_alpha=0.58)
        self._compose_3d(img, draw, cam, objs)

        self.hud.info_panel(
            draw,
            (615, 105, CFG.width - 45, 515),
            [
                ("KEY SCIENTIFIC TAKEAWAYS", "body_bold", PAL.accent),
                ("•  Atoms build all ordinary matter.", "body", PAL.text_main),
                ("•  Protons determine element identity.", "body", PAL.proton),
                ("•  Neutrons add mass & nuclear stability.", "body", PAL.neutron),
                ("•  Electrons occupy quantum orbitals.", "body", PAL.electron),
                ("•  Nuclear fusion combines light nuclei,", "body", PAL.energy),
                ("    converting mass into stellar energy.", "body", PAL.text_sub),
            ],
            window_alpha(local_t, 1.4, dur - 2.8, 0.9),
        )
        self.hud.centered_text(
            draw, CFG.height - 96, "THE UNIVERSE BEGINS WITH THE ATOM.", "title", PAL.text_main, window_alpha(local_t, 4.5, dur, 1.1)
        )

    def render_frame(self, frame_idx: int) -> np.ndarray:
        t = frame_idx / float(CFG.fps)
        elapsed = 0.0
        scene_idx, local_t, scene_dur, scene_name = 0, 0.0, SCENES[0][1], SCENES[0][0]

        for idx, (name, dur) in enumerate(SCENES):
            if t < elapsed + dur or idx == len(SCENES) - 1:
                scene_idx, local_t, scene_dur, scene_name = idx, max(0.0, t - elapsed), dur, name
                break
            elapsed += dur

        frame_img = Image.fromarray(self.bg_base.copy(), mode="RGB")
        draw = ImageDraw.Draw(frame_img, "RGBA")

        handlers = (
            self._scene_1,
            self._scene_2,
            self._scene_3,
            self._scene_4,
            self._scene_5,
            self._scene_6,
            self._scene_7,
        )
        handlers[scene_idx](local_t, scene_dur, frame_img, draw)
        self.hud.header_and_progress(draw, scene_idx, scene_name, local_t, scene_dur, frame_idx)

        fade_in = smoothstep(0.0, 0.45, local_t)
        fade_out = 1.0 - smoothstep(scene_dur - 0.45, scene_dur, local_t)
        brightness = fade_in * fade_out

        arr = np.asarray(frame_img, dtype=np.uint8)
        if brightness < 0.995:
            return (arr.astype(np.float32) * brightness).astype(np.uint8)
        return arr


# ---------------------------------------------------------------------------
# 7. STREAMING VIDEO ENCODER WITH TEMP-FRAME FALLBACK
# ---------------------------------------------------------------------------
class VideoEncoder:
    """Streams RGB24 frames to FFmpeg via stdin pipe with automatic fallback."""

    @staticmethod
    def _print_progress(prefix: str, frame_idx: int, start_time: float) -> None:
        if (frame_idx + 1) % CFG.fps != 0 and frame_idx != TOTAL_FRAMES - 1:
            return
        elapsed = time.time() - start_time
        pct = ((frame_idx + 1) / TOTAL_FRAMES) * 100.0
        fps_actual = (frame_idx + 1) / max(0.001, elapsed)
        eta = (TOTAL_FRAMES - (frame_idx + 1)) / max(0.001, fps_actual)
        sys.stdout.write(
            f"\r[{prefix}] {pct:5.1f}%  ({frame_idx + 1}/{TOTAL_FRAMES} frames)  "
            f"|  Speed: {fps_actual:4.1f} fps  |  ETA: {int(eta // 60):02d}m {int(eta % 60):02d}s   "
        )
        sys.stdout.flush()

    @classmethod
    def encode_pipe(cls, renderer: AtomicDocumentary, output_path: str, ffmpeg_bin: str) -> None:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-f", "rawvideo",
            "-vcodec", "rawvideo",
            "-s", f"{CFG.width}x{CFG.height}",
            "-pix_fmt", "rgb24",
            "-r", str(CFG.fps),
            "-i", "-",
            "-an",
            "-c:v", "libx264",
            "-preset", CFG.ffmpeg_preset,
            "-threads", str(CFG.ffmpeg_threads),
            "-crf", str(CFG.ffmpeg_crf),
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            output_path,
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        start_time = time.time()

        try:
            for f_idx in range(TOTAL_FRAMES):
                proc.stdin.write(renderer.render_frame(f_idx).tobytes())
                if (f_idx + 1) % (CFG.fps * CFG.gc_interval_sec) == 0:
                    gc.collect()
                cls._print_progress("Rendering", f_idx, start_time)

            proc.stdin.close()
            stderr_out = proc.stderr.read().decode("utf-8", errors="replace")
            if proc.wait() != 0:
                raise RuntimeError(f"FFmpeg error:\n{stderr_out}")
            print()
        except Exception:
            if proc.poll() is None:
                proc.kill()
            raise

    @classmethod
    def encode_fallback(
        cls, renderer: AtomicDocumentary, script_dir: str, output_path: str, ffmpeg_bin: Optional[str]
    ) -> None:
        temp_dir = os.path.join(script_dir, "_temp_atomic_frames")
        os.makedirs(temp_dir, exist_ok=True)
        start_time = time.time()

        try:
            for f_idx in range(TOTAL_FRAMES):
                frame_path = os.path.join(temp_dir, f"frame_{f_idx:05d}.jpg")
                Image.fromarray(renderer.render_frame(f_idx), mode="RGB").save(frame_path, quality=92)
                if (f_idx + 1) % (CFG.fps * CFG.gc_interval_sec) == 0:
                    gc.collect()
                cls._print_progress("Fallback", f_idx, start_time)

            print("\n[Encoding] Assembling frames into MP4...")
            if ffmpeg_bin:
                subprocess.run(
                    [
                        ffmpeg_bin, "-y",
                        "-framerate", str(CFG.fps),
                        "-i", os.path.join(temp_dir, "frame_%05d.jpg"),
                        "-c:v", "libx264", "-preset", CFG.ffmpeg_preset, "-threads", str(CFG.ffmpeg_threads),
                        "-pix_fmt", "yuv420p", output_path,
                    ],
                    check=True,
                )
                return

            try:
                from moviepy.editor import ImageSequenceClip
                files = [os.path.join(temp_dir, f"frame_{i:05d}.jpg") for i in range(TOTAL_FRAMES)]
                ImageSequenceClip(files, fps=CFG.fps).write_videofile(output_path, codec="libx264", audio=False, logger=None)
                return
            except ImportError:
                pass

            try:
                import cv2
                writer = cv2.VideoWriter(output_path, cv2.VideoWriter_fourcc(*"mp4v"), CFG.fps, (CFG.width, CFG.height))
                for i in range(TOTAL_FRAMES):
                    writer.write(cv2.imread(os.path.join(temp_dir, f"frame_{i:05d}.jpg")))
                writer.release()
                return
            except ImportError:
                pass

            raise RuntimeError("No video encoder available. Install FFmpeg via: sudo apt install -y ffmpeg")
        finally:
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 8. ENTRY POINT
# ---------------------------------------------------------------------------
def main() -> None:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    output_path = os.path.join(script_dir, CFG.output_filename)

    print("=" * 68)
    print("  ATOMIC STRUCTURE & NUCLEAR FUSION — 3D DOCUMENTARY GENERATOR")
    print("=" * 68)
    print(f"  Resolution : {CFG.width}x{CFG.height} @ {CFG.fps} FPS")
    print(f"  Duration   : {TOTAL_DURATION:.0f}s ({TOTAL_FRAMES} frames across {len(SCENES)} scenes)")
    print(f"  Output     : {output_path}")
    print("=" * 68)

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        print("[WARNING] 'ffmpeg' not found. Install via: sudo apt install -y ffmpeg")

    try:
        renderer = AtomicDocumentary()
        if ffmpeg_bin:
            try:
                VideoEncoder.encode_pipe(renderer, output_path, ffmpeg_bin)
            except Exception as pipe_err:
                print(f"\n[WARNING] Direct pipe failed ({pipe_err}). Switching to fallback...")
                VideoEncoder.encode_fallback(renderer, script_dir, output_path, ffmpeg_bin)
        else:
            VideoEncoder.encode_fallback(renderer, script_dir, output_path, None)

        size_mb = os.path.getsize(output_path) / (1024 * 1024)
        print("=" * 68)
        print(f"  [SUCCESS] Video saved ({size_mb:.2f} MB):")
        print(f"  {output_path}")
        print("=" * 68)

    except KeyboardInterrupt:
        print("\n[ABORTED] Rendering cancelled by user.")
        sys.exit(130)
    except Exception as exc:
        print(f"\n[FATAL ERROR] {exc}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
