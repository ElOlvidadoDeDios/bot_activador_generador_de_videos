"""Renderizador dinámico estilo TikTok 9:16 (Pixabay/Local/Pexels + Ken Burns + xfade + barra)."""

from __future__ import annotations

import hashlib
import logging
import subprocess
import textwrap
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

from laec.config import ContentConfig
from laec.content.models import NarrationSegment
from laec.content.tts_subtitles import (
    SynthesizedSegment,
    build_ass_subtitles,
    get_ffmpeg_executable,
)

logger = logging.getLogger("laec.content.renderer")

_TRANSITION_CYCLE = ("fade", "slideleft", "smoothup", "wipeleft", "fadeblack")


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        return (11, 17, 32)
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def render_branded_card(
    segment: NarrationSegment,
    content_cfg: ContentConfig,
    output_path: Path,
    *,
    transparent_overlay: bool = False,
    scene_number: int = 0,
    total_scenes: int = 4,
) -> Path:
    """Genera fondo dinámico o capa overlay minimalista estilo TikTok (1080x1920)."""
    w, h = content_cfg.video.width, content_cfg.video.height
    primary = _hex_to_rgb(content_cfg.brand.primary_color_hex)
    accent = _hex_to_rgb(content_cfg.brand.accent_color_hex)
    dark_bg = _hex_to_rgb(content_cfg.brand.dark_bg_hex)

    # Escala proporcional para que funcione igual de limpio en 360x640 (tests) o 1080x1920
    sx = w / 1080.0
    sy = h / 1920.0

    def px(val: float) -> int:
        return max(1, int(round(val * sx)))

    def py(val: float) -> int:
        return max(1, int(round(val * sy)))

    if transparent_overlay:
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    else:
        img = Image.new("RGBA", (w, h), (*dark_bg, 255))

    draw = ImageDraw.Draw(img)

    if not transparent_overlay:
        # Degradado moderno nocturno con acento diagonal sutil de ingeniería
        step = max(2, py(6))
        for y in range(0, h, step):
            ratio = y / max(1, h)
            r = int(dark_bg[0] * (1 - ratio * 0.45) + primary[0] * (ratio * 0.45))
            g = int(dark_bg[1] * (1 - ratio * 0.45) + primary[1] * (ratio * 0.45))
            b = int(dark_bg[2] * (1 - ratio * 0.45) + primary[2] * (ratio * 0.45))
            draw.rectangle([(0, y), (w, y + step)], fill=(r, g, b, 255))

        # Resplandor ambiental geométrico (círculos translúcidos estilo blueprint moderno)
        glow_x = px(820) if scene_number % 2 == 0 else px(240)
        glow_y = py(520) if scene_number % 2 == 0 else py(760)
        draw.ellipse(
            [(glow_x - px(420), glow_y - py(420)), (glow_x + px(420), glow_y + py(420))],
            fill=(*accent, 22),
        )
        draw.ellipse(
            [(px(120), py(1120)), (px(960), py(1860))],
            fill=(*primary, 36),
        )

        # Retícula sutil tipo plano CAD
        grid = px(90)
        for x in range(grid, w, grid):
            draw.line([(x, 0), (x, h)], fill=(255, 255, 255, 16), width=1)
        for y in range(grid, h, grid):
            draw.line([(0, y), (w, y)], fill=(255, 255, 255, 16), width=1)

    else:
        # Viñeta superior e inferior suave para que el texto siempre tenga contraste sobre video
        for i in range(0, py(560), max(2, py(8))):
            alpha = int(175 * (1 - i / max(1, py(560))))
            draw.rectangle([(0, i), (w, i + max(2, py(8)))], fill=(0, 0, 0, alpha))
        for i in range(0, py(620), max(2, py(8))):
            alpha = int(190 * (i / max(1, py(620))))
            y0 = h - py(620) + i
            draw.rectangle([(0, y0), (w, y0 + max(2, py(8)))], fill=(0, 0, 0, alpha))

    # Encabezado minimalista de marca (zona segura TikTok)
    font_brand = _load_font(px(30), bold=True)
    draw.rounded_rectangle(
        [(px(64), py(135)), (px(640), py(205))],
        radius=px(32),
        fill=(*primary, 220),
    )
    draw.text(
        (px(96), py(152)),
        content_cfg.brand.watermark,
        font=font_brand,
        fill=(255, 255, 255, 255),
    )

    # Etiqueta de paso / dato clave en ámbar brillante
    badge_text = segment.key_fact.strip().upper()[:38]
    if not badge_text and not segment.is_hook and not segment.is_cta:
        badge_text = f"CLAVE {scene_number}/{total_scenes}"
    if badge_text:
        font_pill = _load_font(px(28), bold=True)
        pill_w = min(w - px(128), px(72 + len(badge_text) * 19))
        draw.rounded_rectangle(
            [(px(64), py(235)), (px(64) + pill_w, py(298))],
            radius=px(28),
            fill=(*accent, 240),
        )
        draw.text((px(92), py(250)), badge_text, font=font_pill, fill=(11, 17, 32, 255))

    # Titular limpio y grande con sombra proyectada (estilo reel moderno, sin caja pesada)
    font_title = _load_font(px(74 if segment.is_hook else 66), bold=True)
    wrapped = textwrap.wrap(segment.headline.strip(), width=18)[:4]
    text_y = py(355)
    for line in wrapped:
        # Sombra suave
        draw.text((px(70), text_y + py(5)), line, font=font_title, fill=(0, 0, 0, 200))
        draw.text((px(64), text_y), line, font=font_title, fill=(255, 255, 255, 255))
        text_y += py(92)

    # Acento visual debajo del titular
    draw.rounded_rectangle(
        [(px(64), text_y + py(14)), (px(240), text_y + py(26))],
        radius=px(6),
        fill=(*accent, 245),
    )

    if segment.is_cta:
        font_cta = _load_font(px(36), bold=False)
        cta_lines = textwrap.wrap(content_cfg.brand.community_invite_cta, width=32)[:2]
        cta_y = text_y + py(60)
        for line in cta_lines:
            draw.text((px(64), cta_y), line, font=font_cta, fill=(226, 232, 240, 255))
            cta_y += py(50)

    # Firma discreta
    font_tag = _load_font(px(26), bold=True)
    draw.text(
        (px(64), h - py(125)),
        content_cfg.brand.short_tag,
        font=font_tag,
        fill=(226, 232, 240, 215),
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="PNG")
    return output_path


class StockMediaFetcher:
    """Obtiene clips HD desde: 1) `assets/clips/` locales, 2) Pixabay API gratis, 3) Pexels API."""

    def __init__(
        self,
        *,
        pixabay_api_key: str = "",
        pexels_api_key: str = "",
        local_clips_dir: Path = Path("assets/clips"),
        cache_dir: Path = Path("data/media_cache"),
        session: requests.Session | None = None,
    ) -> None:
        self._pixabay_key = pixabay_api_key.strip()
        self._pexels_key = pexels_api_key.strip()
        self._local_dir = local_clips_dir
        self._cache_dir = cache_dir
        self._session = session or requests.Session()
        self._local_index = 0

    def fetch_clip(self, query: str) -> Path | None:
        # 1) Clips locales propios en assets/clips/*.mp4
        local_clip = self._next_local_clip()
        if local_clip is not None:
            return local_clip

        # 2) Pixabay Video API (gratuita e instantánea)
        if self._pixabay_key:
            clip = self._fetch_from_pixabay(query)
            if clip is not None:
                return clip

        # 3) Pexels Video API (si se dispone de clave)
        if self._pexels_key:
            return self._fetch_from_pexels(query)

        return None

    def _next_local_clip(self) -> Path | None:
        if not self._local_dir.exists():
            return None
        clips = sorted(
            p for p in self._local_dir.iterdir() if p.suffix.lower() in (".mp4", ".mov", ".webm")
        )
        if not clips:
            return None
        chosen = clips[self._local_index % len(clips)]
        self._local_index += 1
        return chosen

    def _fetch_from_pixabay(self, query: str) -> Path | None:
        raw_key = f"pixabay:{query.strip().lower()}".encode()
        key_hash = hashlib.sha256(raw_key).hexdigest()[:12]
        cached = self._cache_dir / f"pixabay_{key_hash}.mp4"
        if cached.exists() and cached.stat().st_size > 10_000:
            return cached

        try:
            resp = self._session.get(
                "https://pixabay.com/api/videos/",
                params={"key": self._pixabay_key, "q": query, "per_page": 15},
                timeout=20,
            )
            if resp.status_code != 200:
                logger.warning("Pixabay HTTP %d para '%s'", resp.status_code, query)
                return None

            hits = resp.json().get("hits") or []
            download_url = self._pick_best_pixabay_url(hits)
            if not download_url:
                return None

            self._cache_dir.mkdir(parents=True, exist_ok=True)
            with self._session.get(download_url, stream=True, timeout=60) as r:
                r.raise_for_status()
                with cached.open("wb") as fh:
                    for chunk in r.iter_content(chunk_size=128 * 1024):
                        fh.write(chunk)
            return cached
        except Exception as exc:
            logger.warning("Error Pixabay para '%s': %s", query, exc)
            return None

    @staticmethod
    def _pick_best_pixabay_url(hits: list[dict[str, object]]) -> str | None:
        # Priorizar videos verticales (height > width); si no hay, usar HD recortable a 9:16
        vertical_urls: list[str] = []
        fallback_urls: list[str] = []
        for hit in hits:
            videos = hit.get("videos")
            if not isinstance(videos, dict):
                continue
            variant = videos.get("medium") or videos.get("large") or videos.get("small")
            if not isinstance(variant, dict) or not variant.get("url"):
                continue
            w = int(variant.get("width") or 0)
            h = int(variant.get("height") or 0)
            url = str(variant["url"])
            if h > w:
                vertical_urls.append(url)
            else:
                fallback_urls.append(url)
        if vertical_urls:
            return vertical_urls[0]
        return fallback_urls[0] if fallback_urls else None

    def _fetch_from_pexels(self, query: str) -> Path | None:
        raw_key = f"pexels:{query.strip().lower()}".encode()
        key_hash = hashlib.sha256(raw_key).hexdigest()[:12]
        cached = self._cache_dir / f"pexels_{key_hash}.mp4"
        if cached.exists() and cached.stat().st_size > 10_000:
            return cached

        try:
            resp = self._session.get(
                "https://api.pexels.com/videos/search",
                headers={"Authorization": self._pexels_key},
                params={"query": query, "orientation": "portrait", "per_page": 5},
                timeout=20,
            )
            if resp.status_code != 200:
                return None
            videos = resp.json().get("videos") or []
            for video in videos:
                files = video.get("video_files")
                if not isinstance(files, list):
                    continue
                mp4s = [
                    f
                    for f in files
                    if isinstance(f, dict) and f.get("file_type") == "video/mp4" and f.get("link")
                ]
                mp4s.sort(key=lambda f: abs(int(f.get("width") or 720) - 720))
                if mp4s:
                    self._cache_dir.mkdir(parents=True, exist_ok=True)
                    with self._session.get(str(mp4s[0]["link"]), stream=True, timeout=60) as r:
                        r.raise_for_status()
                        with cached.open("wb") as fh:
                            for chunk in r.iter_content(chunk_size=128 * 1024):
                                fh.write(chunk)
                    return cached
            return None
        except Exception as exc:
            logger.warning("Error Pexels para '%s': %s", query, exc)
            return None


def _escape_ffmpeg_filter_path(path: Path) -> str:
    resolved = str(path.resolve()).replace("\\", "/")
    return resolved.replace(":", "\\:")


class VideoRenderer:
    """Ensambla video vertical TikTok (Ken Burns / B-roll + xfade + barra progreso + .ass)."""

    def __init__(
        self,
        content_cfg: ContentConfig,
        pixabay_api_key: str = "",
        pexels_api_key: str = "",
        local_clips_dir: Path = Path("assets/clips"),
        background_music_path: Path | None = None,
    ) -> None:
        self._cfg = content_cfg
        self._stock = StockMediaFetcher(
            pixabay_api_key=pixabay_api_key,
            pexels_api_key=pexels_api_key,
            local_clips_dir=local_clips_dir,
        )
        self._bg_music = background_music_path

    def render(
        self,
        synthesized: list[SynthesizedSegment],
        output_dir: Path,
        *,
        use_stock: bool = True,
        use_pexels: bool = True,
    ) -> tuple[Path, Path, float]:
        """Retorna `(video_mp4_path, cover_png_path, total_duration_sec)`."""
        allow_stock = use_stock and use_pexels
        ffmpeg_exe = get_ffmpeg_executable()
        work_dir = output_dir / "_work"
        work_dir.mkdir(parents=True, exist_ok=True)

        w, h, fps = self._cfg.video.width, self._cfg.video.height, self._cfg.video.fps
        min_seg_dur = self._cfg.video.transition_duration_sec + 0.35
        use_xfade = (
            len(synthesized) > 1
            and self._cfg.video.transition_duration_sec > 0
            and all(s.duration_sec > min_seg_dur for s in synthesized)
        )
        trans_dur = self._cfg.video.transition_duration_sec if use_xfade else 0.0

        ass_path = build_ass_subtitles(
            synthesized,
            self._cfg.video,
            work_dir / "subtitles.ass",
            words_per_chunk=3,
            transition_overlap_sec=trans_dur,
        )

        segment_clips: list[Path] = []
        cover_path = output_dir / "cover.png"
        total_scenes = max(1, len(synthesized) - 2)

        for idx, item in enumerate(synthesized):
            clip_out = work_dir / f"{item.segment.key}.mp4"
            stock_clip = self._stock.fetch_clip(item.segment.visual_query) if allow_stock else None

            if idx == 0:
                render_branded_card(
                    item.segment,
                    self._cfg,
                    cover_path,
                    transparent_overlay=False,
                    scene_number=0,
                    total_scenes=total_scenes,
                )

            if stock_clip is not None:
                overlay_png = work_dir / f"{item.segment.key}_overlay.png"
                render_branded_card(
                    item.segment,
                    self._cfg,
                    overlay_png,
                    transparent_overlay=True,
                    scene_number=idx,
                    total_scenes=total_scenes,
                )
                filter_complex = (
                    f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
                    f"crop={w}:{h},eq=brightness=-0.10:contrast=1.06:saturation=1.08,fps={fps}[bg];"
                    f"[bg][1:v]overlay=0:0[v]"
                )
                cmd = [
                    ffmpeg_exe,
                    "-y",
                    "-stream_loop",
                    "-1",
                    "-i",
                    str(stock_clip),
                    "-i",
                    str(overlay_png),
                    "-i",
                    str(item.audio_path),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[v]",
                    "-map",
                    "2:a",
                    "-t",
                    f"{item.duration_sec:.3f}",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(clip_out),
                ]
            else:
                card_png = work_dir / f"{item.segment.key}_card.png"
                render_branded_card(
                    item.segment,
                    self._cfg,
                    card_png,
                    transparent_overlay=False,
                    scene_number=idx,
                    total_scenes=total_scenes,
                )
                frames = max(15, int(round(item.duration_sec * fps)))
                if self._cfg.video.enable_ken_burns:
                    # Zoom suave alternado (zoom-in en pares, zoom-out en impares) para dinamismo
                    zoom_expr = (
                        "min(zoom+0.0007,1.10)"
                        if idx % 2 == 0
                        else "if(eq(on,1),1.08,max(1.0,zoom-0.0007))"
                    )
                    vf = (
                        f"scale={w}:{h},"
                        f"zoompan=z='{zoom_expr}':d={frames}:"
                        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}"
                    )
                else:
                    vf = f"scale={w}:{h},fps={fps}"

                cmd = [
                    ffmpeg_exe,
                    "-y",
                    "-loop",
                    "1",
                    "-i",
                    str(card_png),
                    "-i",
                    str(item.audio_path),
                    "-t",
                    f"{item.duration_sec:.3f}",
                    "-vf",
                    vf,
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    str(clip_out),
                ]

            self._run_ffmpeg(cmd)
            segment_clips.append(clip_out)

        # Unir segmentos con transiciones suaves `xfade` + `acrossfade`
        merged_raw = work_dir / "merged_raw.mp4"
        if use_xfade:
            durs = [s.duration_sec for s in synthesized]
            total_duration = self._merge_with_xfade(
                ffmpeg_exe, segment_clips, durs, trans_dur, merged_raw
            )
        else:
            total_duration = sum(s.duration_sec for s in synthesized)
            concat_list = work_dir / "concat.txt"
            concat_lines = [f"file '{p.resolve().as_posix()}'" for p in segment_clips]
            concat_list.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
            self._run_ffmpeg(
                [
                    ffmpeg_exe,
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_list),
                    "-c",
                    "copy",
                    str(merged_raw),
                ]
            )

        # Paso final: subtítulos dinámicos .ass + barra de progreso animada + normalización audio
        final_mp4 = output_dir / "video_tiktok.mp4"
        ass_escaped = _escape_ffmpeg_filter_path(ass_path)
        accent_hex = self._cfg.brand.accent_color_hex.strip().lstrip("#")
        bar_h = max(4, int(round(h * 0.007)))
        bar_filter = (
            f",drawbox=x=0:y=0:w='iw*min(1,t/{max(0.5, total_duration):.3f})':"
            f"h={bar_h}:color=0x{accent_hex}@0.95:t=fill"
            if self._cfg.video.enable_progress_bar
            else ""
        )
        video_chain = f"ass='{ass_escaped}'{bar_filter}"

        if self._bg_music is not None and self._bg_music.exists():
            vol = self._cfg.video.background_music_volume
            cmd_final = [
                ffmpeg_exe,
                "-y",
                "-i",
                str(merged_raw),
                "-stream_loop",
                "-1",
                "-i",
                str(self._bg_music),
                "-filter_complex",
                (
                    f"[0:v]{video_chain}[v];"
                    "[0:a]loudnorm=I=-16:TP=-1.5:LRA=11[voice];"
                    f"[1:a]volume={vol}[bg];"
                    "[voice][bg]amix=inputs=2:duration=first:dropout_transition=2[a]"
                ),
                "-map",
                "[v]",
                "-map",
                "[a]",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "21",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                str(final_mp4),
            ]
        else:
            cmd_final = [
                ffmpeg_exe,
                "-y",
                "-i",
                str(merged_raw),
                "-vf",
                video_chain,
                "-af",
                "loudnorm=I=-16:TP=-1.5:LRA=11",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "21",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                str(final_mp4),
            ]

        self._run_ffmpeg(cmd_final)
        return final_mp4, cover_path, total_duration

    def _merge_with_xfade(
        self,
        ffmpeg_exe: str,
        clips: list[Path],
        durations: list[float],
        trans_dur: float,
        out_path: Path,
    ) -> float:
        cmd: list[str] = [ffmpeg_exe, "-y"]
        for c in clips:
            cmd.extend(["-i", str(c)])

        v_filters: list[str] = []
        a_filters: list[str] = []
        prev_v = "[0:v]"
        prev_a = "[0:a]"
        cumulative = durations[0]

        for i in range(1, len(clips)):
            offset = max(0.1, cumulative - trans_dur)
            trans_name = _TRANSITION_CYCLE[(i - 1) % len(_TRANSITION_CYCLE)]
            next_v = f"[v{i}]"
            next_a = f"[a{i}]"
            v_filters.append(
                f"{prev_v}[{i}:v]xfade=transition={trans_name}:"
                f"duration={trans_dur:.3f}:offset={offset:.3f}{next_v}"
            )
            a_filters.append(f"{prev_a}[{i}:a]acrossfade=d={trans_dur:.3f}{next_a}")
            prev_v = next_v
            prev_a = next_a
            cumulative = offset + durations[i]

        filter_complex = ";".join(v_filters + a_filters)
        cmd.extend(
            [
                "-filter_complex",
                filter_complex,
                "-map",
                prev_v,
                "-map",
                prev_a,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-ar",
                "44100",
                "-ac",
                "2",
                str(out_path),
            ]
        )
        self._run_ffmpeg(cmd)
        return cumulative

    @staticmethod
    def _run_ffmpeg(cmd: list[str]) -> None:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg falló (code={proc.returncode}): {proc.stderr[-600:]}"
            )
