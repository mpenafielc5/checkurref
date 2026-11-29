"""Los editores de un libro no cuentan como autores de su capítulo."""

from app.extraction.base import (
    Author,
    ExtractedFields,
    close_title_parenthesis,
    title_after_corporate_author,
)
from app.extraction.editors import drop_editors

CHAPTER = (
    "Lara, A., & Prado, S. (2022). Referencias estructuradas desde artículos en PDF. En "
    "G. Salinas, O. Cordero, P. Mena, G. M. Di Nardo, K. Gómez, N. Fierro, & A. Pozo (Eds.), "
    "Teoría y práctica de bibliotecas digitales (Vol. 13541, pp. 425–432). Editorial Andina."
)
# Caso real (datos cambiados): el extractor tomó a los editores como autores por el
# "En" en español.
MIXED = ExtractedFields(
    authors=(
        Author("Lara", "A."),
        Author("Prado", "S."),
        Author("Salinas", "G."),
        Author("Cordero", "O."),
        Author("Nardo", "G. M. Di"),
    )
)


def test_quita_a_los_editores_que_van_despues_del_anio() -> None:
    fields = drop_editors(CHAPTER, MIXED)

    assert [author.family for author in fields.authors] == ["Lara", "Prado"]


def test_sin_marca_de_editores_no_toca_nada() -> None:
    text = CHAPTER.replace(" (Eds.)", "")

    assert drop_editors(text, MIXED) is MIXED


def test_el_autor_que_es_editor_del_libro_completo_se_conserva() -> None:
    text = "Salas, D. (Ed.). (2012). Marco de autorización para servicios web (RFC 9999)."
    fields = ExtractedFields(authors=(Author("Salas", "D."),))

    assert drop_editors(text, fields) is fields


def test_sin_anio_entre_parentesis_no_toca_nada() -> None:
    text = "[3] A. Lara and S. Prado, in G. Salinas (Eds.), Teoría y práctica, 2022."

    assert drop_editors(text, MIXED) is MIXED


REPORT = (
    "Salas, D. (Ed.). (2012). Marco de autorización para servicios web (RFC 9999). "
    "Editorial Técnica. https://doi.org/10.5555/RFC9999"
)


def test_cierra_el_parentesis_que_el_extractor_dejo_fuera_del_titulo() -> None:
    # Caso real (datos cambiados): el extractor cortó el título antes del cierre del
    # número de informe.
    fields = ExtractedFields(title="Marco de autorización para servicios web (RFC 9999")

    closed = close_title_parenthesis(REPORT, fields)

    assert closed.title == "Marco de autorización para servicios web (RFC 9999)"


def test_no_agrega_un_cierre_que_la_referencia_no_trae() -> None:
    fields = ExtractedFields(title="Redes (una revisión")

    assert close_title_parenthesis("Pérez, M. (2020). Redes (una revisión. Ed.", fields) is fields


# Caso real (datos cambiados): el extractor dejó sin autores y tomó al organismo como
# título; el título verdadero y su número de informe quedaron como contenedor.
CORPORATE = (
    "Instituto Nacional de Normas. (2024). Marco de ciberseguridad 2.0 (INN CSWP 29; "
    "p. INN CSWP 29). Instituto Nacional de Normas. https://doi.org/10.1234/inn.cswp.29"
)


def test_toma_el_titulo_que_sigue_al_anio_si_el_titulo_es_el_autor_institucional() -> None:
    fields = ExtractedFields(
        title="Instituto Nacional de Normas", container="2.0 (INN CSWP 29", year=2024
    )

    fixed = title_after_corporate_author(CORPORATE, fields)

    assert fixed.title == "Marco de ciberseguridad 2.0 (INN CSWP 29; p. INN CSWP 29)"
    assert fixed.container is None


def test_no_cambia_un_titulo_que_no_es_el_autor() -> None:
    reference = "Pérez, M. (2020). Redes neuronales. Revista Andina, 8(1), 10-25."
    fields = ExtractedFields(title="Redes neuronales", container="Revista Andina")

    assert title_after_corporate_author(reference, fields) is fields
    assert title_after_corporate_author(CORPORATE, ExtractedFields()) == ExtractedFields()
