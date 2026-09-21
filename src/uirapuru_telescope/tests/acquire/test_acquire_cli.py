"""src/uirapuru_telescope/tests/acquire/test_acquire_cli.py

The receiver's command line contract for the payload products: the default
forwards everything the board sends, and a typo costs a readable error instead
of a traceback (the board's four products are the reason the frames carry more
than one spectrum).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import pytest

from uirapuru_acquire.receiver.payload import ALL_PRODUCTS, PRODUCTS, parse_products
from uirapuru_acquire.uirapuru_acquire import build_parser, main


def test_the_cli_forwards_every_product_by_default() -> None:
    args = build_parser().parse_args([])

    assert args.payload_products == ALL_PRODUCTS
    assert parse_products(args.payload_products) == PRODUCTS


def test_the_cli_takes_a_comma_separated_selection() -> None:
    args = build_parser().parse_args(["--payload-products", "yy,re_xy"])

    assert parse_products(args.payload_products) == ("yy", "re_xy")


def test_a_typo_costs_a_clean_error_not_a_traceback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["--payload-products", "stokes_v"])

    assert code == 2
    assert "stokes_v" in capsys.readouterr().err
