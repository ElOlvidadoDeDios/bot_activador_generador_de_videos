"""Renderizado Jinja2 seguro y construcción de enlaces rápidos wa.me."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote

from jinja2 import Environment, FileSystemLoader, select_autoescape


class TemplateRenderer:
    def __init__(self, templates_dir: Path) -> None:
        if not templates_dir.exists():
            raise FileNotFoundError(
                f"No se encontró el directorio de plantillas en {templates_dir}"
            )
        self._env = Environment(
            loader=FileSystemLoader(str(templates_dir)),
            autoescape=select_autoescape(enabled_extensions=("html", "xml")),
        )

    def render_html(self, template_name: str, context: dict[str, object]) -> str:
        tpl = self._env.get_template(f"{template_name}.html")
        return tpl.render(**context)

    def render_text(self, filename: str, context: dict[str, object]) -> str:
        tpl = self._env.get_template(filename)
        return tpl.render(**context).strip()


def build_wa_me_link(phone_e164: str | None, message: str) -> str:
    """Genera un enlace clickeable `https://wa.me/51XXXXXXXXX?text=...`."""
    if not phone_e164:
        return ""
    digits = re.sub(r"\D", "", phone_e164)
    if not digits:
        return ""
    encoded = quote(message.strip(), safe="")
    return f"https://wa.me/{digits}?text={encoded}"
