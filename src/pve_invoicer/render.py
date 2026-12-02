"""Render usage statements to HTML and PDF with Jinja2 + WeasyPrint."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from jinja2 import ChoiceLoader, Environment, FileSystemLoader, PackageLoader, select_autoescape

from .config import Config


MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")


def _num(value, places: int = 2) -> str:
    return f"{value:,.{places}f}"


def long_date(d: date) -> str:
    """2026-12-01 -> December 1, 2026, independent of the system locale."""
    return f"{MONTHS[d.month - 1]} {d.day}, {d.year}"


def month_name(period: str) -> str:
    """2026-11 -> November 2026."""
    year, month = period.split("-")
    return f"{MONTHS[int(month) - 1]} {year}"


class Renderer:
    def __init__(self, cfg: Config):
        loaders = []
        if cfg.template_dir:
            loaders.append(FileSystemLoader(str(cfg.template_dir)))
        loaders.append(PackageLoader("pve_invoicer", "templates"))
        self.env = Environment(loader=ChoiceLoader(loaders), autoescape=select_autoescape(["html", "j2"]))
        self.env.filters["num"] = _num
        self.env.filters["long_date"] = long_date
        self.env.filters["month_name"] = month_name
        self.base_url = str(cfg.template_dir or Path(__file__).parent / "templates")

    def html(self, **ctx) -> str:
        return self.env.get_template("invoice.html.j2").render(**ctx)

    def pdf(self, path: Path, **ctx) -> bytes:
        from weasyprint import HTML  # imported lazily: heavy, and not needed for tests of HTML

        data = HTML(string=self.html(**ctx), base_url=self.base_url).write_pdf()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return data

    def email_body(self, **ctx) -> str:
        return self.env.get_template("invoice_email.txt.j2").render(**ctx)
