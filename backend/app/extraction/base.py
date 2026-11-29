"""Interfaz común de los extractores de campos (patrón Strategy).

Cada extractor recibe el texto de una referencia y devuelve sus campos. El
resto del pipeline solo conoce esta interfaz: puede usar AnyStyle o spaCy, y el
Laboratorio puede compararlos, sin saber cómo trabaja cada uno.
"""

import logging
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from enum import Enum

from app.extraction.editors import drop_editors
from app.pipeline.patterns import UNDATED, YEAR_IN_PARENS

logger = logging.getLogger(__name__)

EXTRACTION_FAILED = "No se pudieron extraer los campos de esta referencia."


class Engine(str, Enum):
    """Valores del tipo motor_extraccion de la base de datos."""

    ANYSTYLE = "anystyle"
    SPACY = "spacy"


@dataclass(frozen=True)
class Author:
    family: str  # apellido, o el nombre completo de una organización
    given: str = ""  # nombres o iniciales; vacío en una organización


@dataclass(frozen=True)
class ExtractedFields:
    authors: tuple[Author, ...] = ()
    year: int | None = None
    title: str | None = None
    container: str | None = None  # revista, libro, congreso o sitio que contiene la obra
    publisher: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    doi: str | None = None


@dataclass(frozen=True)
class Extraction:
    """Resultado de extraer una referencia: sus campos o el motivo del fallo."""

    fields: ExtractedFields | None
    elapsed_ms: int
    error: str | None = None


class ExtractionError(Exception):
    """El extractor no pudo procesar una o varias referencias."""


class ReferenceExtractor(ABC):
    engine: Engine

    @abstractmethod
    def extract(self, reference: str) -> ExtractedFields:
        """Campos de una referencia. Lanza ExtractionError si no puede procesarla."""

    def available(self) -> bool:
        """Si el motor se puede usar en esta máquina."""
        return True

    def version(self) -> str | None:
        """Versión del motor, para guardarla con cada medición; None si no se conoce."""
        return None

    def extract_all(self, references: list[str]) -> list[Extraction]:
        """Campos de cada referencia, en el mismo orden.

        Si falla con una referencia, se registra, se marca solo esa y se sigue
        con las demás: un error nunca detiene el documento.
        """
        return [self._extract_one(position, text) for position, text in enumerate(references, 1)]

    def _extract_one(self, position: int, reference: str) -> Extraction:
        start = time.perf_counter()
        try:
            fields = self.extract(reference)
        except Exception:  # cualquier fallo afecta solo a esta referencia
            logger.exception("%s no pudo extraer la referencia %d", self.engine.value, position)
            return Extraction(None, elapsed_ms(start), EXTRACTION_FAILED)
        return Extraction(tidy_fields(reference, fields), elapsed_ms(start))


def tidy_fields(reference: str, fields: ExtractedFields) -> ExtractedFields:
    """Arreglos comunes a los dos motores, antes de guardar los campos."""
    fields = title_after_corporate_author(reference, drop_editors(reference, fields))
    fields = split_volume_and_issue(tidy_pages(fields))
    return year_from_reference(reference, close_title_parenthesis(reference, fields))


# Número escrito junto al volumen, como en IEEE en español: "vol. 8, n.º 2" deja el
# volumen como "8, n.o 2"; también "núm. 31", "nº 5" o "no. 3".
VOLUME_WITH_ISSUE = re.compile(
    r"^\s*(\w+)\s*,\s*(?:n\.?\s?[oº°]\.?|n[uú]m\.?|no\.)\s*(\w+)\s*$", re.IGNORECASE
)
# Separador de miles que Word pone en un número largo: "pág. 112 551", "135 493".
THOUSANDS_SPACE = re.compile(r"(?<=\d)[\s  ](?=\d{3}(?!\d))")
# Fecha "día-mes-año" que el extractor lee como páginas sin el mes: "20– –2025".
DATE_AS_PAGES = re.compile(r"^\s*\d{1,2}\s*[–-]\s*[–-]\s*(?:19|20)\d{2}\s*$")


def split_volume_and_issue(fields: ExtractedFields) -> ExtractedFields:
    """Separa el número que el extractor dejó dentro del volumen ("8, n.o 2")."""
    match = VOLUME_WITH_ISSUE.match(fields.volume or "")
    if not match:
        return fields
    return replace(fields, volume=match.group(1), issue=fields.issue or match.group(2))


def tidy_pages(fields: ExtractedFields) -> ExtractedFields:
    """Quita el separador de miles y la coma final de las páginas ("112 551," -> "112551").

    Si las "páginas" son una fecha de consulta ("20-oct-2025", que el extractor deja
    como "20– –2025"), se quitan: la referencia es de una página web, no de un artículo.
    """
    if not fields.pages:
        return fields
    if DATE_AS_PAGES.match(fields.pages):
        return replace(fields, pages=None)
    pages = THOUSANDS_SPACE.sub("", fields.pages).rstrip(" ,;.")
    return fields if pages == fields.pages else replace(fields, pages=pages or None)


# Año suelto en el texto de la referencia (no parte de un número más largo).
LOOSE_YEAR = re.compile(r"(?<![\d.:/-])(19\d{2}|20\d{2})(?![\d])")
# Partes del texto cuyo año no es el de la obra: enlaces, DOI y fechas de acceso.
NOT_PUBLICATION_DATE = re.compile(
    r"https?://\S+|www\.\S+|doi:\s*\S+|\b10\.\d{4,9}/\S+"
    r"|\[?(?:[uú]ltimo acceso|accedido|consultado|recuperado|accessed|retrieved)[^\]]*\]?",
    re.IGNORECASE,
)
UNDATED_WORK = re.compile(rf"(?<![\w.])(?:{UNDATED})(?!\w)", re.IGNORECASE)


def year_from_reference(reference: str, fields: ExtractedFields) -> ExtractedFields:
    """Toma el año del texto si el extractor no lo sacó o lo sacó de las páginas.

    En IEEE el año va al final ("pp. 19033-19044, 2022.") y el extractor a veces lee
    el comienzo de las páginas ("1904") o no lo encuentra ("28 de agosto del 2015").
    Se toma el último año suelto de la referencia, sin contar las páginas, los
    enlaces, los DOI ni la fecha de acceso. Una obra sin fecha ("s. f.") se deja así.
    """
    year = fields.year
    # Leído de las páginas: es un pedazo de un número más largo ("1904" en "19044") y
    # no aparece suelto, o está dentro de las páginas extraídas.
    from_pages = year is not None and (
        (
            re.search(rf"\d{year}|{year}\d", reference) is not None
            and not re.search(rf"(?<!\d){year}(?!\d)", reference)
        )
        or bool(fields.pages and re.search(rf"(?<!\d){year}(?!\d)", fields.pages))
    )
    if year is not None and not from_pages:
        return fields
    if year is None and UNDATED_WORK.search(reference):
        return fields
    text = NOT_PUBLICATION_DATE.sub(" ", reference)
    if fields.pages:
        text = text.replace(fields.pages, " ")
    years = LOOSE_YEAR.findall(re.sub(r"(\d)\s*[-–]\s*(\d)", r"\1-\2", text))
    found = int(years[-1]) if years else None
    return fields if found == year else replace(fields, year=found)


def title_after_corporate_author(reference: str, fields: ExtractedFields) -> ExtractedFields:
    """Toma el título que sigue al año cuando el extractor tomó como título al autor
    institucional.

    En "Instituto Nacional de Normas. (2024). Marco de ciberseguridad 2.0 (INN
    CSWP 29). ..." el extractor puede dejar sin autores y con el nombre del
    organismo como título. Solo se corrige si el
    título es exactamente el texto que va antes del año: el título verdadero es la
    frase que sigue al año. Si el contenedor era un pedazo de ese título, se quita.
    """
    title = fields.title
    year = re.search(YEAR_IN_PARENS, reference)
    if not title or not year or _plain(reference[: year.start()]) != _plain(title):
        return fields
    real_title = _first_sentence(reference[year.end() :].lstrip(" ."))
    if not real_title:
        return fields
    container = fields.container
    if container and _plain(container) in _plain(real_title):
        container = None
    return replace(fields, title=real_title, container=container)


def _first_sentence(text: str) -> str:
    """Texto hasta el primer punto seguido de espacio que no esté entre paréntesis."""
    depth = 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(depth - 1, 0)
        elif char == "." and depth == 0 and (index + 1 == len(text) or text[index + 1] == " "):
            return text[:index].strip()
    return text.strip()


def _plain(text: str) -> str:
    return re.sub(r"\W", "", text.lower())


def close_title_parenthesis(reference: str, fields: ExtractedFields) -> ExtractedFields:
    """Devuelve al título el paréntesis de cierre que el extractor dejó fuera.

    El número de informe va entre paréntesis tras el título ("Marco de
    autorización (Informe n.° 12)") y el extractor a veces corta el título antes
    del cierre. Solo se cierra si la referencia trae el título con su paréntesis.
    """
    title = fields.title
    if not title or title.count("(") <= title.count(")"):
        return fields
    closed = f"{title.rstrip()})"
    return replace(fields, title=closed) if closed in reference else fields


def elapsed_ms(start: float) -> int:
    """Milisegundos desde `start` (un valor de time.perf_counter)."""
    return round((time.perf_counter() - start) * 1000)
