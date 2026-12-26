"""Radar de temas actualizados de ingeniería civil y construcción (Google News RSS)."""

from __future__ import annotations

import hashlib
import logging
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import quote_plus

import requests

from laec.config import RadarConfig
from laec.content.models import TopicCandidate
from laec.domain.normalizer import normalize_text

logger = logging.getLogger("laec.content.radar")


def make_topic_hash(title: str) -> str:
    norm = normalize_text(title)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _clean_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = unescape(raw)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_rss_xml(xml_text: str, query_used: str) -> list[TopicCandidate]:
    candidates: list[TopicCandidate] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        logger.warning("RSS XML inválido para '%s': %s", query_used, exc)
        return candidates

    for item in root.findall(".//item"):
        raw_title = (item.findtext("title") or "").strip()
        if not raw_title:
            continue

        # Google News suele terminar el título con " - NombreDelMedio"
        source_el = item.find("source")
        source_name = (source_el.text or "").strip() if source_el is not None else ""
        clean_title = raw_title
        if source_name and clean_title.endswith(f" - {source_name}"):
            clean_title = clean_title[: -(len(source_name) + 3)].strip()

        link = (item.findtext("link") or "").strip()
        desc = _clean_html(item.findtext("description"))
        pub_raw = (item.findtext("pubDate") or "").strip()
        pub_dt: datetime | None = None
        if pub_raw:
            try:
                pub_dt = parsedate_to_datetime(pub_raw)
                if pub_dt.tzinfo is None:
                    pub_dt = pub_dt.replace(tzinfo=UTC)
            except (TypeError, ValueError):
                pub_dt = None

        candidates.append(
            TopicCandidate(
                topic_hash=make_topic_hash(clean_title),
                title=clean_title,
                summary=desc[:500],
                source_name=source_name or "Google News",
                source_url=link,
                published_at=pub_dt,
                query_used=query_used,
            )
        )
    return candidates


class TopicRadar:
    """Descubre noticias recientes y temas consultados de ingeniería civil en Perú/LATAM."""

    def __init__(
        self,
        config: RadarConfig,
        timeout_seconds: int = 20,
        session: requests.Session | None = None,
    ) -> None:
        self._config = config
        self._timeout = timeout_seconds
        self._session = session or requests.Session()

    def discover(
        self,
        *,
        used_hashes: set[str] | None = None,
        limit: int = 8,
    ) -> list[TopicCandidate]:
        seen = set(used_hashes or set())
        queries = self._rotated_queries()
        cutoff = datetime.now(UTC) - timedelta(days=self._config.max_age_days)
        collected: list[TopicCandidate] = []

        for query in queries:
            if len(collected) >= limit:
                break
            rss_url = (
                f"https://news.google.com/rss/search?"
                f"q={quote_plus(query)}&hl={self._config.language}"
                f"&gl={self._config.country}&ceid={self._config.country}:es-419"
            )
            try:
                resp = self._session.get(
                    rss_url,
                    headers={"User-Agent": "LAEC-ContentRadar/0.1"},
                    timeout=self._timeout,
                )
                if resp.status_code != 200:
                    logger.warning("RSS HTTP %d para '%s'", resp.status_code, query)
                    continue
                items = _parse_rss_xml(resp.text, query)
            except requests.RequestException as exc:
                logger.warning("No se pudo consultar RSS para '%s': %s", query, exc)
                continue

            for item in items:
                if item.topic_hash in seen:
                    continue
                if item.published_at is not None and item.published_at < cutoff:
                    continue
                seen.add(item.topic_hash)
                collected.append(item)
                if len(collected) >= limit:
                    break

        if not collected:
            collected.extend(self._fallback_candidates(seen, limit))

        return collected

    def _rotated_queries(self) -> list[str]:
        queries = list(self._config.queries)
        if not queries:
            return ["ingeniería civil Perú construcción infraestructura"]
        day_offset = datetime.now(UTC).timetuple().tm_yday % len(queries)
        return queries[day_offset:] + queries[:day_offset]

    def _fallback_candidates(self, seen: set[str], limit: int) -> list[TopicCandidate]:
        out: list[TopicCandidate] = []
        for title in self._config.fallback_topics:
            h = make_topic_hash(title)
            if h in seen:
                continue
            seen.add(h)
            out.append(
                TopicCandidate(
                    topic_hash=h,
                    title=title,
                    summary="Tema técnico clave para profesionales de obras públicas y privadas.",
                    source_name="Editorial LAEC",
                    source_url="",
                    published_at=datetime.now(UTC),
                    query_used="fallback",
                )
            )
            if len(out) >= limit:
                break
        return out
