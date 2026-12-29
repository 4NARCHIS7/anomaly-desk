"""Russian e-commerce promotional calendar (11.11, Black Friday, 23.02, 08.03)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class PromoWindow:
    """Named RF e-commerce peak sale window with expected legitimate uplift bounds."""

    code: str
    title_ru: str
    start_date: date
    end_date: date
    expected_volume_multiplier: Decimal


def _last_friday_of_november(year: int) -> date:
    """Return the calendar date of the last Friday of November for a given year."""
    day = date(year, 11, 30)
    while day.weekday() != 4:  # 4 == Friday
        day -= timedelta(days=1)
    return day


def promo_windows_for_year(year: int) -> tuple[PromoWindow, ...]:
    """Return the canonical RF marketplace sale windows for the given year."""
    black_friday = _last_friday_of_november(year)
    return (
        PromoWindow(
            code="feb_23",
            title_ru="23 февраля — День защитника Отечества",
            start_date=date(year, 2, 18),
            end_date=date(year, 2, 23),
            expected_volume_multiplier=Decimal("1.45"),
        ),
        PromoWindow(
            code="mar_08",
            title_ru="8 марта — Международный женский день",
            start_date=date(year, 3, 3),
            end_date=date(year, 3, 8),
            expected_volume_multiplier=Decimal("1.55"),
        ),
        PromoWindow(
            code="nov_11",
            title_ru="Распродажа 11.11",
            start_date=date(year, 11, 9),
            end_date=date(year, 11, 13),
            expected_volume_multiplier=Decimal("1.65"),
        ),
        PromoWindow(
            code="black_friday",
            title_ru="Чёрная пятница",
            start_date=black_friday - timedelta(days=2),
            end_date=black_friday + timedelta(days=3),
            expected_volume_multiplier=Decimal("1.80"),
        ),
    )


def match_rf_promo(target_date: date) -> PromoWindow | None:
    """Return matching RF promo window for a date, or None if outside promo dates."""
    for window in promo_windows_for_year(target_date.year):
        if window.start_date <= target_date <= window.end_date:
            return window
    return None


def is_rf_promo_date(target_date: date) -> bool:
    """Return True if target_date falls inside a major RF marketplace promo window."""
    return match_rf_promo(target_date) is not None


def detect_promo_context(dates: Iterable[date]) -> str | None:
    """Return comma-separated promo codes matched across a collection of dates, if any."""
    matched: list[str] = []
    seen: set[str] = set()
    for d in dates:
        window = match_rf_promo(d)
        if window is not None and window.code not in seen:
            seen.add(window.code)
            matched.append(window.code)
    if not matched:
        return None
    return ",".join(matched)
