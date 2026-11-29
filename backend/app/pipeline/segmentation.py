"""Separa la sección de referencias en entradas individuales (T06).

Una línea empieza una referencia nueva cuando:

- lleva su número entre corchetes, [1], [2]... (IEEE);
- la lista usa sangría francesa y la línea está en el margen: las líneas que
  siguen a la primera de cada referencia llevan sangría;
- la lista usa sangría de primera línea (frecuente en los trabajos, aunque APA
  pide la francesa) y la línea tiene sangría;
- la línea empieza con el patrón autor-año, "Apellido, I. (2020)" u
  "Organización. (2020)", y la anterior cerraba una referencia. Es la única
  señal cuando la lista no tiene sangría.

Si la lista usa viñetas ("●", "•"), cada viñeta empieza una referencia y se quita
del texto.

Una línea que empieza con un DOI o una URL nunca empieza una referencia: algunas
revistas dejan el DOI en el margen, fuera de la sangría francesa.

Una entrada cuya separación no se puede confirmar no detiene el análisis: se
registra, se marca con el motivo y se sigue con las demás.
"""

import logging
import re
from dataclasses import dataclass
from enum import Enum

from app.pipeline.norm_detection import Norm, detect_document_norm, detect_reference_norm
from app.pipeline.patterns import IEEE_NUMBER, SURNAME_FIRST, UPPER, YEAR_IN_PARENS
from app.pipeline.pdf_text import TextLine
from app.pipeline.references_section import ReferenceSection

logger = logging.getLogger(__name__)

IEEE_START = re.compile(rf"^{IEEE_NUMBER}")
AUTHOR_YEAR_START = re.compile(rf"^[{UPPER}][^()]{{0,250}}?{YEAR_IN_PARENS}")
# "Apellido, I." al inicio: en una lista de autores larga, el año queda más abajo.
AUTHOR_START = re.compile(rf"^{SURNAME_FIRST}")
URL_START = re.compile(r"^(?:https?://|www\.|doi:|10\.\d{4,9}/)", re.IGNORECASE)
# Viñeta de una lista de Word al inicio de la línea: "● Pérez, M. (2020)...".
BULLET = re.compile(r"^[●•▪◦■□‣⁃○]\s*")
# Desde cuántas líneas con viñeta la lista se separa por viñetas.
MIN_BULLETS = 2
# Una línea que termina así sigue en la siguiente: lista de autores o apellido partidos,
# también entre las iniciales de un autor ("Mora Vera, J." y "A., Rivas...").
OPEN_ENDING = re.compile(rf"(?:[,;:&-]|\s(?:y|e|and)|,\s(?:[{UPPER}]\.\s?)+)$")
# Conector antes del último autor de la lista: "& Vera", "y Vera", "and Vera".
LAST_AUTHOR = re.compile(r"(?:&|\s(?:y|and))\s[^,]+$")
# Una línea que termina así cierra una referencia: en punto o en su DOI o URL.
CLOSED_ENDING = re.compile(r"(?:\.|(?:https?://|doi:)\S*)$", re.IGNORECASE)
# Otra referencia pegada dentro de la entrada, después de un punto o de un DOI o URL.
GLUED_START = re.compile(
    rf"(?:[.)]|(?:https?://|doi:)\S+)\s(?:{IEEE_NUMBER}\s"
    rf"|{SURNAME_FIRST}[^()]{{0,150}}?{YEAR_IN_PARENS})"
)

# Sangría francesa, en puntos (Word usa 1,27 cm = 36 pt).
MIN_INDENT = 10.0
MAX_INDENT = 90.0
# Dos líneas a menos de esta distancia empiezan a la misma altura del renglón.
SAME_X0 = 1.0
# A partir de esta distancia, dos líneas están en columnas distintas.
COLUMN_GAP = 150.0
# Una referencia rara vez pasa de este largo: más suele ser dos unidas.
MAX_ENTRY_CHARS = 900
# Líneas siguientes en las que se busca el año de una lista de autores larga: APA
# lista hasta 20 autores, que ocupan tres o cuatro renglones.
MAX_AUTHOR_LINES = 3

# El sistema no pudo confirmar la separación: el motivo puede ser la escritura de
# la lista o la lectura del PDF, así que el mensaje no culpa al estudiante.
NOT_A_REFERENCE = (
    "El sistema no pudo confirmar que este texto sea una referencia completa: "
    "puede ser parte de otra o un texto fuera de la lista."
)
GLUED = (
    "El sistema no pudo confirmar dónde termina esta referencia: podría contener más de una. "
    "Revisa que cada referencia empiece en su propia línea."
)
TOO_LONG = "El sistema no pudo confirmar que sea una sola referencia: es más larga de lo habitual."


class Layout(Enum):
    """Distribución de la lista: en qué nivel empieza cada referencia."""

    HANGING = "sangría francesa"  # empieza en el margen
    FIRST_LINE = "sangría de primera línea"  # empieza con sangría
    FLAT = "sin sangría"  # solo el patrón autor-año o [n] marcan el inicio
    BULLETED = "con viñetas"  # cada viñeta marca el inicio


@dataclass(frozen=True)
class SplitEntry:
    page: int
    text: str
    issue: str | None = None  # motivo por el que la separación es dudosa


@dataclass(frozen=True)
class SegmentedReference:
    order: int  # posición en la lista, desde 1
    page: int
    text: str
    norm: Norm  # APA, IEEE o DESCONOCIDA
    issue: str | None


@dataclass(frozen=True)
class Segmentation:
    references: list[SegmentedReference]
    norm: Norm  # norma de la lista completa: APA, IEEE, MIXTA o DESCONOCIDA


def segment_references(section: ReferenceSection) -> Segmentation:
    """Entradas de la sección con la norma de cada una y la de la lista."""
    references = [
        SegmentedReference(
            order=order,
            page=entry.page,
            text=entry.text,
            norm=detect_reference_norm(entry.text),
            issue=entry.issue,
        )
        for order, entry in enumerate(split_entries(section.lines), start=1)
    ]
    for reference in references:
        if reference.issue:
            logger.warning(
                "Referencia %d (página %d): %s", reference.order, reference.page, reference.issue
            )
    return Segmentation(
        references=references,
        norm=detect_document_norm([reference.norm for reference in references]),
    )


def split_entries(lines: list[TextLine]) -> list[SplitEntry]:
    bulleted = sum(bool(BULLET.match(line.text)) for line in lines) >= MIN_BULLETS
    if bulleted:
        groups = _bulleted_groups(lines)
        layout = Layout.BULLETED
    else:
        groups = _groups(lines)
        layout = _layout(lines, _indents(lines))

    entries: list[SplitEntry] = []
    for position, group in enumerate(groups):
        text = group[0].text
        for line in group[1:]:
            text = _join(text, line.text)
        # Sin sangría o con viñetas, todas las entradas empiezan con un patrón
        # reconocible salvo, quizá, la primera: el texto que precede a la lista.
        leading_text = (
            position == 0
            and layout in (Layout.FLAT, Layout.BULLETED)
            and not _looks_like_start(text)
            and not (bulleted and BULLET.match(group[0].text))
        )
        text = BULLET.sub("", text)
        for piece in _split_inline_numbers(text):
            entries.append(SplitEntry(group[0].page, piece, _issue(piece, leading_text)))
    return entries


def _groups(lines: list[TextLine]) -> list[list[TextLine]]:
    indents = _indents(lines)
    layout = _layout(lines, indents)
    groups: list[list[TextLine]] = []
    for index, line in enumerate(lines):
        following = [later.text for later in lines[index + 1 : index + 1 + MAX_AUTHOR_LINES]]
        if not groups or _starts_entry(
            line, lines[index - 1].text, following, indents[index], layout
        ):
            groups.append([line])
        else:
            groups[-1].append(line)
    return groups


def _bulleted_groups(lines: list[TextLine]) -> list[list[TextLine]]:
    """Con viñetas, cada una empieza una referencia; la sangría no se usa: el texto que
    precede a la lista puede estar a otra altura y confundir el margen."""
    groups: list[list[TextLine]] = []
    for line in lines:
        if not groups or BULLET.match(line.text) or IEEE_START.match(line.text):
            groups.append([line])
        else:
            groups[-1].append(line)
    return groups


def _indents(lines: list[TextLine]) -> list[float]:
    """Sangría de cada línea respecto del margen de su columna en la página."""
    page_x0: dict[int, list[float]] = {}
    for line in lines:
        page_x0.setdefault(line.page, []).append(line.x0)
    _inherit_margins(lines, page_x0)
    return [
        line.x0 - min(x0 for x0 in page_x0[line.page] if line.x0 - COLUMN_GAP < x0 <= line.x0)
        for line in lines
    ]


def _inherit_margins(lines: list[TextLine], page_x0: dict[int, list[float]]) -> None:
    """Una página que solo trae el final de una referencia no tiene líneas en el margen:
    todas llevan la sangría francesa. Esa página toma el margen de la anterior, para que
    su primera línea no parezca el inicio de otra referencia."""
    pages_with_starts = {
        line.page for line in lines if _looks_like_start(line.text) or AUTHOR_START.match(line.text)
    }
    pages = list(page_x0)  # en orden de lectura
    for previous, page in zip(pages, pages[1:], strict=False):
        if page in pages_with_starts:
            continue
        margin, start = min(page_x0[previous]), min(page_x0[page])
        # Solo si sus líneas están justo en la sangría francesa de la página anterior:
        # un texto centrado o una carta después de la lista no la continúan.
        same_indent = any(abs(x0 - start) <= SAME_X0 for x0 in page_x0[previous])
        if same_indent and MIN_INDENT <= start - margin <= MAX_INDENT:
            page_x0[page].append(margin)


def _layout(lines: list[TextLine], indents: list[float]) -> Layout:
    """Las referencias empiezan en el nivel (margen o sangría) donde más se reconoce su inicio."""
    at_margin = [line for line, indent in zip(lines, indents, strict=True) if indent < MIN_INDENT]
    indented = [
        line
        for line, indent in zip(lines, indents, strict=True)
        if MIN_INDENT <= indent <= MAX_INDENT
    ]
    if not at_margin or not indented:
        return Layout.FLAT
    margin_share, indented_share = _start_share(at_margin), _start_share(indented)
    if margin_share == indented_share:
        return Layout.FLAT
    return Layout.HANGING if margin_share > indented_share else Layout.FIRST_LINE


def _start_share(lines: list[TextLine]) -> float:
    starts = sum(
        _looks_like_start(line.text) or bool(AUTHOR_START.match(line.text)) for line in lines
    )
    return starts / len(lines)


def _looks_like_start(text: str) -> bool:
    return bool(IEEE_START.match(text) or AUTHOR_YEAR_START.match(text))


def _starts_entry(
    line: TextLine, previous: str, following: list[str], indent: float, layout: Layout
) -> bool:
    if IEEE_START.match(line.text):
        return True
    if URL_START.match(line.text):
        return False
    if layout is not Layout.FLAT:
        if (indent < MIN_INDENT) == (layout is Layout.HANGING):
            return True
        # Fuera de su nivel, solo si la anterior cerraba y esta empieza como referencia.
        if not CLOSED_ENDING.search(previous):
            return False
    if OPEN_ENDING.search(previous) or _open_author_list(previous):
        return False
    # Una lista de autores larga deja el año en una de las líneas siguientes.
    text = line.text
    for later in following:
        if not (OPEN_ENDING.search(text) or _open_author_list(text)):
            break
        text = _join(text, later)
    return bool(AUTHOR_YEAR_START.match(text))


def _open_author_list(text: str) -> bool:
    """Lista de autores que sigue en la línea siguiente: ya llegó al último autor
    ("& Vera"), pero su apellido o sus iniciales y el año pasaron a la otra
    línea, que entonces empieza como si fuera otra referencia ("Torres, L.
    (2025)...")."""
    return bool(
        AUTHOR_START.match(text)
        and LAST_AUTHOR.search(text)
        and not re.search(YEAR_IN_PARENS, text)
        and not CLOSED_ENDING.search(text)
    )


def _join(text: str, continuation: str) -> str:
    # Un apellido compuesto o una URL partidos al final de la línea se unen sin espacio.
    if text.endswith(("-", "/")):
        return text + continuation
    return f"{text} {continuation}"


def _split_inline_numbers(text: str) -> list[str]:
    """Separa las referencias IEEE que quedaron en una misma línea: "... [3] ... [4] ..."."""
    match = IEEE_START.match(text)
    if not match:
        return [text]
    pieces: list[str] = []
    number = int(match.group(1))
    while marker := re.search(rf"\s\[{number + 1}\]\s", text):
        pieces.append(text[: marker.start()])
        text = text[marker.start() + 1 :]
        number += 1
    pieces.append(text)
    return pieces


def _issue(text: str, leading_text: bool) -> str | None:
    if leading_text:
        return NOT_A_REFERENCE
    if GLUED_START.search(text):
        return GLUED
    if len(text) > MAX_ENTRY_CHARS:
        return TOO_LONG
    return None
