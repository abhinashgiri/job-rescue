from __future__ import annotations

from fastapi import APIRouter

from .. import config
from ..models import Filters
from .deps import clean_words, rematch

router = APIRouter(prefix="/filters")


@router.get("")
def get_filters() -> Filters:
    return config.get_filters()


@router.put("")
async def put_filters(filters: Filters) -> Filters:
    for name in ("companies_include", "companies_exclude", "locations", "title_exclude"):
        setattr(filters, name, clean_words(getattr(filters, name)))
    filters.pay_currency = filters.pay_currency.strip().upper() or "INR"
    saved = config.save_filters(filters)
    await rematch()
    return saved
