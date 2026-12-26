"""Síntesis de voz natural (Edge TTS / ElevenLabs / OpenAI) y subtítulos dinámicos TikTok."""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import requests

from laec.config import VideoConfig
from laec.content.models import NarrationSegment

logger = logging.getLogger("laec.content.tts")

RECOMMENDED_EDGE_VOICES: list[tuple[str, str]] = [
    ("es-CO-SalomeNeural", "Salomé (Colombia — muy cálida, fluida y expresiva)"),
    ("es-MX-DaliaNeural", "Dalia (México — clara, natural y dinámica)"),
    ("es-PE-CamilaNeural", "Camila (Perú — acento peruano local)"),
]


@dataclass
class WordTiming:
    text: str
    start_sec: float
    end_sec: float


@dataclass
class SynthesizedSegment:
    segment: NarrationSegment
    audio_path: Path
    duration_sec: float
    words: list[WordTiming]


def get_ffmpeg_executable() -> str:
    """Devuelve el binario de FFmpeg empaquetado por imageio-ffmpeg (o `ffmpeg` del sistema)."""
    try:
        import imageio_ffmpeg

        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        return "ffmpeg"


def probe_audio_duration(audio_path: Path, ffmpeg_exe: str | None = None) -> float:
    """Obtiene la duración exacta (en segundos) de un archivo de audio usando FFmpeg."""
    exe = ffmpeg_exe or get_ffmpeg_executable()
    proc = subprocess.run(
        [exe, "-i", str(audio_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not match:
        return 4.0
    hours, minutes, seconds = int(match.group(1)), int(match.group(2)), float(match.group(3))
    return max(0.5, hours * 3600 + minutes * 60 + seconds)


def _format_ass_time(seconds: float) -> str:
    total_cs = max(0, int(round(seconds * 100)))
    cs = total_cs % 100
    total_s = total_cs // 100
    sec = total_s % 60
    total_m = total_s // 60
    minutes = total_m % 60
    hours = total_m // 60
    return f"{hours}:{minutes:02d}:{sec:02d}.{cs:02d}"


def _escape_ass(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def _estimate_word_timings(text: str, duration_sec: float) -> list[WordTiming]:
    """Estima tiempos por palabra ponderados por longitud cuando el motor TTS no da WordBoundary."""
    tokens = [tok for tok in text.split() if tok.strip()]
    if not tokens:
        return []
    weights = [max(len(re.sub(r"\W", "", tok)), 2) for tok in tokens]
    total_weight = float(sum(weights))
    cursor = 0.0
    out: list[WordTiming] = []
    for tok, w in zip(tokens, weights, strict=True):
        span = duration_sec * (w / total_weight)
        out.append(WordTiming(text=tok, start_sec=cursor, end_sec=cursor + span))
        cursor += span
    return out


def build_ass_subtitles(
    synthesized: list[SynthesizedSegment],
    video_cfg: VideoConfig,
    output_path: Path,
    *,
    words_per_chunk: int = 3,
    transition_overlap_sec: float = 0.0,
) -> Path:
    """Genera subtítulos dinámicos estilo TikTok con palabra activa resaltada en ámbar + pop."""
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {video_cfg.width}\n"
        f"PlayResY: {video_cfg.height}\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: TikTok,{video_cfg.subtitle_font},{video_cfg.subtitle_font_size},"
        "&H00FFFFFF,&H0000D7FF,&H000A0A0A,&H90000000,-1,0,0,0,100,100,1,0,1,7,3,2,65,65,430,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events: list[str] = []
    offset = 0.0

    for seg_idx, item in enumerate(synthesized):
        words = item.words or _estimate_word_timings(item.segment.narration, item.duration_sec)
        chunks = [
            words[i : i + words_per_chunk] for i in range(0, len(words), words_per_chunk)
        ]

        for chunk in chunks:
            for active_idx, active_word in enumerate(chunk):
                start = offset + active_word.start_sec
                next_end = (
                    chunk[active_idx + 1].start_sec
                    if active_idx + 1 < len(chunk)
                    else max(active_word.end_sec, active_word.start_sec + 0.28)
                )
                end = offset + max(next_end, active_word.start_sec + 0.14)

                rendered_words: list[str] = []
                for idx, w in enumerate(chunk):
                    upper_w = _escape_ass(w.text.upper())
                    if idx == active_idx:
                        # Palabra activa en amarillo dorado brillante con ligero énfasis
                        rendered_words.append(
                            f"{{\\c&H000BD4FF&\\fscx108\\fscy108}}{upper_w}"
                            f"{{\\c&H00FFFFFF&\\fscx100\\fscy100}}"
                        )
                    else:
                        rendered_words.append(upper_w)

                pop_prefix = (
                    "{\\fscx92\\fscy92\\t(0,75,\\fscx100\\fscy100)}" if active_idx == 0 else ""
                )
                line_text = pop_prefix + " ".join(rendered_words)
                events.append(
                    f"Dialogue: 0,{_format_ass_time(start)},{_format_ass_time(end)},"
                    f"TikTok,,0,0,0,,{line_text}"
                )

        # Ajustar offset si el video usa xfade overlap entre segmentos
        effective_step = item.duration_sec
        if seg_idx < len(synthesized) - 1 and transition_overlap_sec > 0:
            effective_step = max(0.5, item.duration_sec - transition_overlap_sec)
        offset += effective_step

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return output_path


class EdgeTtsSynthesizer:
    """Sintetiza cada segmento con Microsoft Edge TTS (Salomé / Dalia / Camila)."""

    def __init__(self, video_cfg: VideoConfig) -> None:
        self._cfg = video_cfg

    async def _synth_one_async(
        self, text: str, audio_path: Path, voice_override: str | None = None
    ) -> list[WordTiming]:
        import edge_tts

        communicate = edge_tts.Communicate(
            text=text,
            voice=voice_override or self._cfg.voice,
            rate=self._cfg.voice_rate,
            pitch=self._cfg.voice_pitch,
        )
        words: list[WordTiming] = []
        audio_path.parent.mkdir(parents=True, exist_ok=True)
        with audio_path.open("wb") as out_file:
            async for chunk in communicate.stream():
                chunk_type = chunk.get("type")
                if chunk_type == "audio":
                    out_file.write(chunk["data"])
                elif chunk_type == "WordBoundary":
                    start_s = float(chunk["offset"]) / 10_000_000.0
                    dur_s = float(chunk["duration"]) / 10_000_000.0
                    word_text = str(chunk.get("text") or "").strip()
                    if word_text:
                        words.append(
                            WordTiming(text=word_text, start_sec=start_s, end_sec=start_s + dur_s)
                        )
        return words

    def generate_voice_preview(self, voice_id: str, sample_text: str, out_path: Path) -> Path:
        asyncio.run(self._synth_one_async(sample_text, out_path, voice_override=voice_id))
        return out_path

    def synthesize_segments(
        self, segments: list[NarrationSegment], work_dir: Path
    ) -> list[SynthesizedSegment]:
        ffmpeg_exe = get_ffmpeg_executable()
        results: list[SynthesizedSegment] = []

        for seg in segments:
            audio_path = work_dir / f"{seg.key}.mp3"
            words = asyncio.run(self._synth_one_async(seg.narration, audio_path))
            duration = probe_audio_duration(audio_path, ffmpeg_exe=ffmpeg_exe)
            results.append(
                SynthesizedSegment(
                    segment=seg,
                    audio_path=audio_path,
                    duration_sec=duration,
                    words=words,
                )
            )
            logger.info("Audio EdgeTTS (%s | %s): %.2fs", self._cfg.voice, seg.key, duration)
        return results


class ElevenLabsSynthesizer:
    """Sintetiza locución ultra-humana vía ElevenLabs API (capa gratis 10k chars/mes)."""

    def __init__(
        self,
        *,
        api_key: str,
        voice_id: str = "EXAVITQu4vr4xnSDxMaL",
        model_id: str = "eleven_multilingual_v2",
        session: requests.Session | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("LAEC_ELEVENLABS_API_KEY no está configurado en `.env`.")
        self._api_key = api_key.strip()
        self._voice_id = voice_id.strip()
        self._model_id = model_id.strip()
        self._session = session or requests.Session()

    def synthesize_segments(
        self, segments: list[NarrationSegment], work_dir: Path
    ) -> list[SynthesizedSegment]:
        ffmpeg_exe = get_ffmpeg_executable()
        work_dir.mkdir(parents=True, exist_ok=True)
        results: list[SynthesizedSegment] = []

        url = f"https://api.elevenlabs.io/v1/text-to-speech/{self._voice_id}"
        headers = {
            "xi-api-key": self._api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }
        for seg in segments:
            audio_path = work_dir / f"{seg.key}.mp3"
            resp = self._session.post(
                url,
                headers=headers,
                json={
                    "text": seg.narration,
                    "model_id": self._model_id,
                    "voice_settings": {
                        "stability": 0.45,
                        "similarity_boost": 0.78,
                        "style": 0.35,
                        "use_speaker_boost": True,
                    },
                },
                timeout=45,
            )
            if resp.status_code != 200:
                raise RuntimeError(
                    f"ElevenLabs API HTTP {resp.status_code}: {resp.text[:250]}"
                )
            audio_path.write_bytes(resp.content)
            duration = probe_audio_duration(audio_path, ffmpeg_exe=ffmpeg_exe)
            results.append(
                SynthesizedSegment(
                    segment=seg,
                    audio_path=audio_path,
                    duration_sec=duration,
                    words=_estimate_word_timings(seg.narration, duration),
                )
            )
            logger.info("Audio ElevenLabs (%s): %.2fs", seg.key, duration)
        return results


class OpenAiTtsSynthesizer:
    """Sintetiza locución muy natural vía OpenAI Audio Speech API (`nova` / `shimmer`)."""

    def __init__(
        self,
        *,
        api_key: str,
        voice: str = "nova",
        model: str = "gpt-4o-mini-tts",
        session: requests.Session | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("LAEC_OPENAI_API_KEY no está configurado en `.env`.")
        self._api_key = api_key.strip()
        self._voice = voice.strip()
        self._model = model
        self._session = session or requests.Session()

    def synthesize_segments(
        self, segments: list[NarrationSegment], work_dir: Path
    ) -> list[SynthesizedSegment]:
        ffmpeg_exe = get_ffmpeg_executable()
        work_dir.mkdir(parents=True, exist_ok=True)
        results: list[SynthesizedSegment] = []

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        for seg in segments:
            audio_path = work_dir / f"{seg.key}.mp3"
            resp = self._session.post(
                "https://api.openai.com/v1/audio/speech",
                headers=headers,
                json={"model": self._model, "voice": self._voice, "input": seg.narration},
                timeout=45,
            )
            if resp.status_code != 200:
                raise RuntimeError(f"OpenAI TTS HTTP {resp.status_code}: {resp.text[:250]}")
            audio_path.write_bytes(resp.content)
            duration = probe_audio_duration(audio_path, ffmpeg_exe=ffmpeg_exe)
            results.append(
                SynthesizedSegment(
                    segment=seg,
                    audio_path=audio_path,
                    duration_sec=duration,
                    words=_estimate_word_timings(seg.narration, duration),
                )
            )
        return results


class SilentTestSynthesizer:
    """Sintetizador silencioso local con FFmpeg para pruebas offline/unitarias sin red."""

    def __init__(self, seconds_per_segment: float = 1.5) -> None:
        self._seconds = seconds_per_segment

    def synthesize_segments(
        self, segments: list[NarrationSegment], work_dir: Path
    ) -> list[SynthesizedSegment]:
        ffmpeg_exe = get_ffmpeg_executable()
        work_dir.mkdir(parents=True, exist_ok=True)
        results: list[SynthesizedSegment] = []

        for seg in segments:
            audio_path = work_dir / f"{seg.key}.mp3"
            subprocess.run(
                [
                    ffmpeg_exe,
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=44100:cl=stereo",
                    "-t",
                    str(self._seconds),
                    "-q:a",
                    "9",
                    "-acodec",
                    "libmp3lame",
                    str(audio_path),
                ],
                capture_output=True,
                check=True,
            )
            results.append(
                SynthesizedSegment(
                    segment=seg,
                    audio_path=audio_path,
                    duration_sec=self._seconds,
                    words=[],
                )
            )
        return results
