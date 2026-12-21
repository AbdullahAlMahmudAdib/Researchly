#!/usr/bin/env python3
"""Report export helpers: Markdown/HTML/PDF, BibTeX, RIS (stdlib + optional Chrome)."""
from __future__ import annotations

import html
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any


def _year(value: Any) -> str:
    match = re.search(r"\b(19|20)\d{2}\b", str(value or ""))
    return match.group(0) if match else "n.d."


def _authors_list(page: dict[str, Any]) -> list[str]:
    raw = page.get("authors") or page.get("author") or ""
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    return [part.strip() for part in re.split(r"[;,]", str(raw)) if part.strip()]


def _bib_key(page: dict[str, Any], index: int) -> str:
    authors = _authors_list(page)
    first = re.sub(r"[^a-zA-Z]", "", authors[0].split()[-1]) if authors else "source"
    title_word = ""
    for word in re.findall(r"[A-Za-z0-9]+", str(page.get("title") or "")):
        if len(word) > 3:
            title_word = word
            break
    return f"{first.lower() or 'source'}{_year(page.get('published_date'))}{title_word.lower() or index}{index}"


def _bib_escape(value: Any) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text.replace("{", "\\{").replace("}", "\\}").replace("&", "\\&")


def format_bibtex(pages: list[dict[str, Any]]) -> str:
    entries: list[str] = []
    for index, page in enumerate(pages, start=1):
        source_type = str(page.get("source_type") or "unknown")
        entry_type = "article" if page.get("doi") or page.get("venue") else "misc"
        key = _bib_key(page, index)
        authors = " and ".join(_authors_list(page))
        fields = [
            f"  title = {{{_bib_escape(page.get('title') or 'Untitled source')}}}",
            f"  author = {{{_bib_escape(authors)}}}",
            f"  year = {{{_year(page.get('published_date'))}}}",
            f"  url = {{{page.get('url') or ''!s}}}",
            f"  note = {{{source_type} source; accessed {page.get('retrieved_date') or page.get('published_date') or 'unknown'}}}",
        ]
        if page.get("doi"):
            fields.append(f"  doi = {{{_bib_escape(page.get('doi'))}}}")
        if page.get("venue"):
            fields.append(f"  journal = {{{_bib_escape(page.get('venue'))}}}")
        entries.append(f"@{entry_type}{{{key},\n" + ",\n".join(fields) + "\n}")
    return "\n\n".join(entries) + ("\n" if entries else "")


def format_ris(pages: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    for page in pages:
        lines = ["TY  - JOUR" if page.get("doi") or page.get("venue") else "TY  - ELEC"]
        title = re.sub(r"\s+", " ", str(page.get("title") or "Untitled source")).strip()
        lines.append(f"TI  - {title}")
        for author in _authors_list(page):
            lines.append(f"AU  - {author}")
        lines.append(f"PY  - {_year(page.get('published_date'))}")
        if page.get("doi"):
            lines.append(f"DO  - {page.get('doi')}")
        if page.get("venue"):
            lines.append(f"JO  - {page.get('venue')}")
        if page.get("url"):
            lines.append(f"UR  - {page.get('url')}")
        if page.get("abstract"):
            abstract = re.sub(r"\s+", " ", str(page.get("abstract"))).strip()
            lines.append(f"AB  - {abstract[:2000]}")
        lines.append(f"KW  - {page.get('source_type') or 'unknown'}")
        lines.append("ER  - ")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def markdown_to_html(markdown: str, *, title: str = "Research Report") -> str:
    lines = markdown.splitlines()
    output: list[str] = []
    in_list = False
    in_table = False

    def close_blocks() -> None:
        nonlocal in_list, in_table
        if in_list:
            output.append("</ul>")
            in_list = False
        if in_table:
            output.append("</tbody></table>")
            in_table = False

    for line in lines:
        stripped = line.strip()
        if not stripped:
            close_blocks()
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            close_blocks()
            level = len(heading.group(1))
            output.append(f"<h{level}>{html.escape(heading.group(2))}</h{level}>")
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells if cell):
                continue
            if not in_table:
                close_blocks()
                in_table = True
                output.append("<table><thead><tr>" + "".join(f"<th>{html.escape(c)}</th>" for c in cells) + "</tr></thead><tbody>")
            else:
                output.append("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in cells) + "</tr>")
            continue
        bullet = re.match(r"^[-*]\s+(.*)$", stripped)
        if bullet:
            if in_table:
                close_blocks()
            if not in_list:
                output.append("<ul>")
                in_list = True
            output.append(f"<li>{html.escape(bullet.group(1))}</li>")
            continue
        close_blocks()
        output.append(f"<p>{html.escape(stripped)}</p>")
    close_blocks()
    body = "\n".join(output)
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title>"
        "<style>body{font-family:Arial,Helvetica,sans-serif;margin:36px;line-height:1.45;color:#111}"
        "h1{font-size:24px}h2{font-size:18px;margin-top:24px}table{border-collapse:collapse;width:100%;font-size:11px}"
        "th,td{border:1px solid #999;padding:4px;vertical-align:top;word-break:break-word}"
        "th{background:#eee}code{font-family:monospace}</style></head><body>"
        f"{body}</body></html>"
    )


def _minimal_pdf(text: str, path: Path) -> None:
    """Very small valid text-only PDF fallback when Chrome is unavailable."""
    def escape(line: str) -> str:
        return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    raw_lines: list[str] = []
    for source_line in text.splitlines():
        source_line = re.sub(r"^#{1,6}\s+", "", source_line)
        if not source_line.strip():
            raw_lines.append("")
            continue
        for start in range(0, len(source_line), 92):
            raw_lines.append(source_line[start:start + 92])

    pages: list[list[str]] = [raw_lines[index:index + 48] for index in range(0, len(raw_lines), 48)] or [[""]]
    objects: list[bytes] = []
    font_id = 3 + len(pages) * 2
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{3 + index * 2} 0 R" for index in range(len(pages)))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    for index, lines in enumerate(pages):
        page_id = 3 + index * 2
        content_id = page_id + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
        commands = ["BT", "/F1 10 Tf", "40 800 Td", "14 TL"]
        for line in lines:
            commands.append(f"({escape(line)}) Tj T*")
        commands.append("ET")
        stream = "\n".join(commands).encode("latin-1", "replace")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref_pos = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    path.write_bytes(bytes(output))


def export_pdf(markdown: str, path: Path, *, title: str = "Research Report") -> str:
    """Export PDF with headless Chrome when available; fallback minimal PDF."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if chrome:
        with tempfile.TemporaryDirectory() as tmp:
            html_path = Path(tmp) / "report.html"
            html_path.write_text(markdown_to_html(markdown, title=title), encoding="utf-8")
            try:
                subprocess.run(
                    [
                        chrome,
                        "--headless=new",
                        "--no-sandbox",
                        "--disable-gpu",
                        "--disable-dev-shm-usage",
                        f"--print-to-pdf={path}",
                        "--no-pdf-header-footer",
                        html_path.as_uri(),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=40,
                    check=False,
                )
                if path.exists() and path.stat().st_size > 500:
                    return "chrome"
            except (OSError, subprocess.SubprocessError):
                pass
    _minimal_pdf(markdown, path)
    return "minimal"


def export_all(
    state: dict[str, Any],
    reports_dir: Path,
    *,
    stem: str | None = None,
) -> dict[str, Any]:
    topic = str(state.get("topic") or "report")
    run_id = str(state.get("run_id") or "").strip()
    base = stem or (f"{_slug(topic)}-{run_id}" if run_id else _slug(topic))
    reports_dir = Path(reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    markdown = str(state.get("report") or "").rstrip() + "\n"
    md_path = reports_dir / f"{base}.md"
    md_path.write_text(markdown, encoding="utf-8")
    bib_path = reports_dir / f"{base}.bib"
    bib_path.write_text(format_bibtex(list(state.get("pages") or [])), encoding="utf-8")
    ris_path = reports_dir / f"{base}.ris"
    ris_path.write_text(format_ris(list(state.get("pages") or [])), encoding="utf-8")
    pdf_path = reports_dir / f"{base}.pdf"
    engine = export_pdf(markdown, pdf_path, title=topic)
    return {
        "markdown": str(md_path),
        "pdf": str(pdf_path),
        "bibtex": str(bib_path),
        "ris": str(ris_path),
        "pdf_engine": engine,
        "base": base,
    }


def _slug(topic: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (topic or "").lower()).strip("-")
    return slug[:60].rstrip("-") or "report"
