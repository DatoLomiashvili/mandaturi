"""Money is always an int in tetri (1 GEL = 100 tetri). This module only formats it."""

from __future__ import annotations

NBSP = " "


def format_gel(tetri: int) -> str:
    """Format tetri for Georgian UI text: 125000 -> '1 250,00 ₾' (non-breaking spaces)."""
    if tetri < 0:
        raise ValueError("amounts are never negative")
    lari, rest = divmod(tetri, 100)
    lari_text = f"{lari:,}".replace(",", NBSP)
    return f"{lari_text},{rest:02d}{NBSP}₾"
