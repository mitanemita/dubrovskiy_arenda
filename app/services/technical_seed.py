"""Contour identifiers and explicit links to accounting records."""
from functools import lru_cache
import re

from app.db.models import Premises
from app.services import karta_service

FLOOR_SUFFIX = re.compile(r"\s*·\s*([12])\s+этаж\s*$", re.I)


@lru_cache(maxsize=1)
def catalogue() -> dict:
    return karta_service._technical_template()[1]


def title(entry: dict) -> str:
    return f"{entry['plan']} №{entry['number']} · {entry['floor']} этаж"


def _room_code(label: str) -> str:
    match = re.fullmatch(r"\s*([A-ZА-ЯЁ]+[0-9]*)\s*[.№]\s*([0-9]{1,6})\s*", label, re.I)
    return karta_service._key(match[1]) + "." + str(int(match[2])) if match else ""


def detach_reference(room: Premises) -> None:
    room.map_contour_id = None


def assign_reference(room: Premises, contour_id: str) -> None:
    room.map_contour_id = contour_id
