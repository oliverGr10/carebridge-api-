"""
Shared — Contrato de zona horaria (America/Lima).

Toda fecha/hora de negocio (turno de jornada, filtros date_from/date_to de
listados, límites de un día calendario) se interpreta en hora de Lima
(UTC-5, sin horario de verano), aunque se persista en UTC en la base de
datos. Bug de auditoría corregido: antes esta derivación se hacía en UTC
directo, lo que corría turnos/días cerca de la medianoche (una cita a las
"7pm hora Lima" cae a las 00:00 UTC del día siguiente).
"""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

LIMA_TZ = ZoneInfo("America/Lima")


def to_lima(dt: datetime) -> datetime:
    """Convierte un datetime (naive→asumido UTC, o aware) a hora de Lima."""
    if dt.tzinfo is None:
        from datetime import UTC

        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(LIMA_TZ)


def lima_day_bounds_utc(d: date) -> tuple[datetime, datetime]:
    """Límites [00:00:00, 23:59:59.999999] de un día calendario en Lima,
    devueltos en UTC — listos para comparar contra columnas `timestamptz`."""
    from datetime import UTC

    start_lima = datetime.combine(d, time.min, tzinfo=LIMA_TZ)
    end_lima = datetime.combine(d, time.max, tzinfo=LIMA_TZ)
    return start_lima.astimezone(UTC), end_lima.astimezone(UTC)
