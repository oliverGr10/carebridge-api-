"""
Reports Module — API Router.

Endpoints:
  GET    /api/v1/reports/rol              → Reporte de turnos (JSON calendario)
  GET    /api/v1/reports/rol/export       → Exportar reporte a Excel (.xlsx)
"""

import io
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import DbSession, PermissionChecker
from app.modules.catalog.infrastructure.models import ServiceTypeModel
from app.modules.clients.infrastructure.models import ClientModel, PatientModel
from app.modules.service_orders.infrastructure.models import AppointmentModel, ServiceOrderModel
from app.modules.staff.infrastructure.models import StaffModel, StaffShiftModel

router = APIRouter(prefix="/reports", tags=["Reportes"])

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")


class ShiftEntry(BaseModel):
    staff_id: UUID
    staff_name: str
    profession: str
    date: str
    shift: str
    client_id: UUID | None = None
    client_name: str | None = None
    patient_name: str | None = None
    service_type_name: str | None = None


class RolReport(BaseModel):
    period: str
    total_staff: int
    total_shifts: int
    entries: list[ShiftEntry]


@router.get(
    "/rol",
    response_model=RolReport,
    summary="Reporte Rol (turnos consolidados)",
    description=(
        "Reporte tipo calendario de todos los turnos del personal en un período. "
        "Filtros opcionales: staff_id, client_id "
        "(igual que Clientes/Personal en el sistema legacy)."
    ),
    dependencies=[Depends(PermissionChecker("reportes", "view"))],
)
async def get_rol_report(
    session: DbSession,
    date_from: str = Query(description="YYYY-MM-DD"),
    date_to: str = Query(description="YYYY-MM-DD"),
    staff_id: UUID | None = Query(default=None),
    client_id: UUID | None = Query(default=None),
) -> RolReport:
    entries = await _fetch_rol_data(
        session, date_from, date_to, staff_id=staff_id, client_id=client_id
    )
    staff_ids = {e.staff_id for e in entries}
    return RolReport(
        period=f"{date_from} a {date_to}",
        total_staff=len(staff_ids),
        total_shifts=len(entries),
        entries=entries,
    )


@router.get(
    "/rol/export",
    summary="Exportar Rol a Excel",
    description="Genera un archivo .xlsx descargable con el reporte de turnos.",
    dependencies=[Depends(PermissionChecker("reportes", "view"))],
)
async def export_rol_excel(
    session: DbSession,
    date_from: str = Query(description="YYYY-MM-DD"),
    date_to: str = Query(description="YYYY-MM-DD"),
    staff_id: UUID | None = Query(default=None),
    client_id: UUID | None = Query(default=None),
) -> StreamingResponse:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    entries = await _fetch_rol_data(
        session, date_from, date_to, staff_id=staff_id, client_id=client_id
    )

    wb = Workbook()
    ws = wb.active
    ws.title = "Rol de Turnos"

    headers = ["Personal", "Profesión", "Fecha", "Turno", "Cliente", "Paciente", "Servicio"]
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill

    for row, entry in enumerate(entries, 2):
        ws.cell(row=row, column=1, value=entry.staff_name)
        ws.cell(row=row, column=2, value=entry.profession)
        ws.cell(row=row, column=3, value=entry.date)
        ws.cell(row=row, column=4, value=entry.shift)
        ws.cell(row=row, column=5, value=entry.client_name or "")
        ws.cell(row=row, column=6, value=entry.patient_name or "")
        ws.cell(row=row, column=7, value=entry.service_type_name or "")

    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = max_len + 2

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    filename = f"rol_{date_from}_{date_to}.xlsx"
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


async def _fetch_rol_data(
    session: AsyncSession,
    date_from: str,
    date_to: str,
    *,
    staff_id: UUID | None = None,
    client_id: UUID | None = None,
) -> list[ShiftEntry]:
    from datetime import date as date_type

    d_from = date_type.fromisoformat(date_from)
    d_to = date_type.fromisoformat(date_to)

    filters = [StaffShiftModel.date >= d_from, StaffShiftModel.date <= d_to]
    if staff_id:
        filters.append(StaffShiftModel.staff_id == staff_id)
    if client_id:
        filters.append(StaffShiftModel.client_id == client_id)

    # Jornadas sincronizadas desde una cita (appointment_id no nulo) conocen la
    # orden (paciente) y el tipo de servicio realizado; las jornadas manuales no.
    stmt = (
        select(StaffShiftModel, StaffModel, ClientModel, PatientModel, ServiceTypeModel)
        .join(StaffModel, StaffModel.id == StaffShiftModel.staff_id)
        .outerjoin(ClientModel, ClientModel.id == StaffShiftModel.client_id)
        .outerjoin(AppointmentModel, AppointmentModel.id == StaffShiftModel.appointment_id)
        .outerjoin(ServiceOrderModel, ServiceOrderModel.id == AppointmentModel.order_id)
        .outerjoin(PatientModel, PatientModel.id == ServiceOrderModel.patient_id)
        .outerjoin(ServiceTypeModel, ServiceTypeModel.id == AppointmentModel.service_type_id)
        .where(and_(*filters))
        .order_by(StaffModel.first_name, StaffShiftModel.date)
    )
    result = await session.execute(stmt)

    entries = []
    for shift, staff, client, patient, service_type in result.all():
        client_name = None
        if client is not None:
            client_name = (
                client.business_name
                if client.client_type == "empresa"
                else f"{client.first_name or ''} {client.last_name or ''}".strip()
            )
        patient_name = f"{patient.first_name} {patient.last_name}" if patient else None
        entries.append(
            ShiftEntry(
                staff_id=shift.staff_id,
                staff_name=f"{staff.first_name} {staff.last_name}",
                profession=staff.profession,
                date=shift.date.isoformat(),
                shift=shift.shift,
                client_id=shift.client_id,
                client_name=client_name,
                patient_name=patient_name,
                service_type_name=service_type.name if service_type else None,
            )
        )
    return entries
