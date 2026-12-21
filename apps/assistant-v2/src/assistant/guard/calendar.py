"""Which date a day word means, counted from the day the message was written (preorder, story 3). Never the clock."""

from datetime import date, timedelta

from assistant.decision import BlockReason


def plus_days(created: date, n: int) -> date:
    return created + timedelta(days=n)


def next_weekday(created: date, weekday: int) -> date:
    """The next such day strictly after `created`; the created date's own weekday means one week later."""
    return created + timedelta(days=(weekday - created.weekday() - 1) % 7 + 1)


def day_of_month(created: date, day: int) -> date | None:
    """'ngày D': this month if D is on or after the created day, otherwise next month. None if no such date."""
    year, month = created.year, created.month
    if day < created.day:
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    try:
        return date(year, month, day)
    except ValueError:
        return None


def day_month(created: date, day: int, month: int, year: int | None = None) -> date | None:
    """'D/M' or 'D/M/YYYY', day first. Without a year: this year if on or after `created`, else next year."""
    if year is not None:
        if year < 100:
            year += 2000
        try:
            return date(year, month, day)
        except ValueError:
            return None
    try:
        d = date(created.year, month, day)
    except ValueError:
        return None
    if d < created:
        try:
            d = date(created.year + 1, month, day)
        except ValueError:
            return None
    return d


def check_range(d: date, created: date, max_days_ahead: int) -> BlockReason | None:
    """None when `d` is an acceptable day for an order, else why not."""
    if d < created:
        return "past day"
    if (d - created).days > max_days_ahead:
        return "beyond horizon"
    return None
