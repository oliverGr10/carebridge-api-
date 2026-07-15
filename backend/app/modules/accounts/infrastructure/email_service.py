"""
Accounts Module — Infrastructure: Servicio de email.

Adaptador para envío de emails usando Resend.
En desarrollo (sin API key), imprime el contenido en logs.

Principio: el dominio no sabe cómo se envían emails (puerto EmailSender),
esta es la implementación concreta de infraestructura.
"""

import logging
from dataclasses import dataclass

from app.config import get_settings

logger = logging.getLogger(__name__)


@dataclass
class EmailMessage:
    """Datos de un email a enviar."""

    to: str
    subject: str
    html: str


class EmailService:
    """
    Envía emails vía Resend API.

    Si no hay API key configurada (desarrollo), loguea el email en consola
    para poder probar el flujo sin dependencias externas.
    """

    def __init__(self) -> None:
        self._settings = get_settings()

    async def send(self, message: EmailMessage) -> bool:
        """Envía un email. Retorna True si se envió correctamente."""
        if not self._settings.resend_api_key:
            logger.warning(
                "📧 EMAIL (dev mode - no Resend API key):\n"
                f"  To: {message.to}\n"
                f"  Subject: {message.subject}\n"
                f"  Body: {message.html}\n"
            )
            return True

        try:
            import resend

            resend.api_key = self._settings.resend_api_key
            resend.Emails.send(
                {
                    "from": self._settings.email_from,
                    "to": [message.to],
                    "subject": message.subject,
                    "html": message.html,
                }
            )
            return True
        except Exception:
            logger.exception(f"Error enviando email a {message.to}")
            return False

    def build_reset_link_email(self, name: str, token: str) -> EmailMessage:
        """Construye el email de recuperación por link."""
        reset_url = f"{self._settings.frontend_url}/reset-password?token={token}"
        return EmailMessage(
            to="",  # Se asigna después
            subject="ICN — Recuperar contraseña",
            html=(
                f"<h2>Hola {name},</h2>"
                f"<p>Recibimos una solicitud para restablecer tu contraseña.</p>"
                f'<p><a href="{reset_url}" style="background:#2563eb;color:white;'
                f'padding:12px 24px;border-radius:6px;text-decoration:none;">'
                f"Restablecer contraseña</a></p>"
                f"<p>Este enlace expira en <strong>1 hora</strong>.</p>"
                f"<p>Si no solicitaste este cambio, ignora este mensaje.</p>"
                f"<hr><p style='color:#666;font-size:12px;'>ICN Intensive Home Care</p>"
            ),
        )

    def build_invite_email(self, name: str, email: str, temporary_password: str) -> EmailMessage:
        """Construye el email de invitación con credenciales de acceso a la app móvil."""
        return EmailMessage(
            to="",  # Se asigna después
            subject="ICN — Acceso a la app móvil",
            html=(
                f"<h2>Hola {name},</h2>"
                f"<p>Ya puedes acceder a la app móvil de ICN con estas credenciales:</p>"
                f"<p><strong>Usuario:</strong> {email}<br>"
                f'<strong>Contraseña temporal:</strong> <span style="font-size:20px;'
                f'font-weight:bold;letter-spacing:2px;color:#2563eb;">{temporary_password}'
                f"</span></p>"
                f"<p>Te recomendamos cambiarla luego de tu primer inicio de sesión.</p>"
                f"<hr><p style='color:#666;font-size:12px;'>ICN Intensive Home Care</p>"
            ),
        )

    def build_otp_email(self, name: str, otp: str) -> EmailMessage:
        """Construye el email con código OTP."""
        return EmailMessage(
            to="",  # Se asigna después
            subject="ICN — Código de verificación",
            html=(
                f"<h2>Hola {name},</h2>"
                f"<p>Tu código de verificación es:</p>"
                f'<p style="font-size:32px;font-weight:bold;letter-spacing:8px;'
                f'color:#2563eb;">{otp}</p>'
                f"<p>Este código expira en <strong>10 minutos</strong>.</p>"
                f"<p>Si no solicitaste este código, ignora este mensaje.</p>"
                f"<hr><p style='color:#666;font-size:12px;'>ICN Intensive Home Care</p>"
            ),
        )
