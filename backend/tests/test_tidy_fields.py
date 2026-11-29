"""Arreglos de los campos extraídos, comunes a los dos motores (casos de tesis IEEE)."""

import json
import subprocess
import sys
from typing import Any

import pytest

from app.extraction.anystyle import AnyStyleExtractor
from app.extraction.base import (
    Author,
    ExtractedFields,
    split_volume_and_issue,
    tidy_pages,
    year_from_reference,
)

# Casos reales con datos cambiados.
IEEE = (
    '[11] C. Lara, F. Mora y T. Vera, "Detección temprana con redes neuronales," Rev. Andina, '
    "vol. 10, n.o 4, pp. 19033– 19044, 2022, doi: 10.1234/ra.2022.315."
)


@pytest.mark.parametrize(
    ("volume", "expected_volume", "expected_issue"),
    [
        ("8, n.o 2", "8", "2"),
        ("40, núm. 31", "40", "31"),
        ("15, nº 5", "15", "5"),
        ("12", "12", None),
    ],
)
def test_separa_el_numero_que_quedo_dentro_del_volumen(
    volume: str, expected_volume: str, expected_issue: str | None
) -> None:
    fields = split_volume_and_issue(ExtractedFields(volume=volume))

    assert (fields.volume, fields.issue) == (expected_volume, expected_issue)


@pytest.mark.parametrize(
    ("pages", "expected"),
    [("112 551,", "112551"), ("135 493–135 506,", "135493–135506"), ("45–60", "45–60")],
)
def test_quita_el_separador_de_miles_y_la_coma_de_las_paginas(pages: str, expected: str) -> None:
    assert tidy_pages(ExtractedFields(pages=pages)).pages == expected


@pytest.mark.parametrize("pages", ["20– –2025", "08- -2024"])
def test_una_fecha_de_consulta_leida_como_paginas_se_quita(pages: str) -> None:
    # Caso real: "Accedido: 20-oct-2025" queda como páginas "20– –2025".
    assert tidy_pages(ExtractedFields(pages=pages)).pages is None


def test_el_anio_leido_de_las_paginas_se_toma_del_final_de_la_referencia() -> None:
    fields = ExtractedFields(year=1904, pages="19033–19044")

    assert year_from_reference(IEEE, fields).year == 2022


def test_el_anio_que_coincide_con_una_pagina_se_corrige() -> None:
    text = (
        '[39] A. Rivas, "Planificación de redes," Rev. Andina, vol. 31, pp. 1900 – 1914, may 2016.'
    )
    fields = ExtractedFields(year=1914, pages="1900 – 1914")

    assert year_from_reference(text, fields).year == 2016


def test_sin_anio_se_toma_del_texto_sin_contar_la_fecha_de_acceso() -> None:
    text = (
        "[11] Anónimo, «Gestión de la información,» Blog Andino, 28 de agosto del 2015. "
        "[En línea]. Disponible en: https://ejemplo.com/2019/gestion. "
        "[Último acceso: 15 enero 2025]."
    )

    assert year_from_reference(text, ExtractedFields()).year == 2015


def test_una_obra_sin_fecha_sigue_sin_anio() -> None:
    text = "Rivas, A. (s. f.). Guía de redes. Recuperado 22 de noviembre de 2026, de https://ejemplo.com"

    assert year_from_reference(text, ExtractedFields()).year is None


def test_un_anio_bien_extraido_no_cambia() -> None:
    text = "Rivas, A. (2020). Redes 2019: una revisión. Revista Andina, 8(1), 10-25."
    fields = ExtractedFields(year=2020, pages="10-25")

    assert year_from_reference(text, fields) is fields


class AuthorsAnyStyle:
    """Simula anystyle-cli con autores que solo traen el nombre de pila."""

    def __init__(self, authors: list[dict[str, Any]]) -> None:
        self.authors = authors

    def __call__(self, args: list[str], **_options: Any) -> subprocess.CompletedProcess[bytes]:
        item = {"author": self.authors, "title": ["Informe"]}
        return subprocess.CompletedProcess(args, 0, json.dumps([item]).encode("utf-8"), b"")


def authors_of(authors: list[dict[str, Any]]) -> tuple[Author, ...]:
    extractor = AnyStyleExtractor(command=sys.executable, run=AuthorsAnyStyle(authors))
    return extractor.extract("[1] Informe, 2023.").authors


def test_un_nombre_suelto_al_inicio_de_una_lista_se_guarda_como_apellido() -> None:
    # Caso real (datos cambiados): "Wulan y A. Vera", autora con un solo nombre.
    authors = [
        {"given": "Wulan"},
        {"family": "Vera", "given": "A."},
        {"given": "Redes"},
        {"given": "R."},
        {"others": True},
    ]

    # Solo el primero pasa a ser apellido; los siguientes quedan igual.
    assert authors_of(authors) == (
        Author("Wulan"),
        Author("Vera", "A."),
        Author("", "Redes"),
        Author("", "R."),
        Author("", ""),
    )


def test_un_autor_institucional_unico_se_deja_como_estaba() -> None:
    # Caso real (datos cambiados): la obra de una organización que el registro
    # atribuye a las personas que la escribieron.
    assert authors_of([{"given": "O.N.A."}]) == (Author("", "O.N.A."),)
