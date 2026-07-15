"""
Public Module — API Router.

Endpoints SIN autenticación para la web pública de ICN. NO reusar `/site/*`
(esos son del CMS interno del backoffice y devuelven contenido oculto/borradores).

Endpoints:
  GET  /api/v1/public/banners         → Banners activos
  GET  /api/v1/public/stories         → Historias activas
  GET  /api/v1/public/web-services    → Servicios (contenido web) activos
  GET  /api/v1/public/testimonials    → Testimonios activos
  GET  /api/v1/public/blog-posts      → Posts de blog publicados
  GET  /api/v1/public/blog-posts/{slug} → Detalle de un post por slug
  GET  /api/v1/public/blog-posts/{slug}/comments → Comentarios aprobados
  POST /api/v1/public/blog-posts/{slug}/comments → Dejar un comentario (queda pendiente)
  GET  /api/v1/public/legal/{type}    → Última versión publicada de un doc legal
  GET  /api/v1/public/settings        → Config pública (whitelist de claves)
  POST /api/v1/public/contact-leads   → Formulario de contacto público
"""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import and_, select

from app.api.dependencies import DbSession
from app.modules.accounts.infrastructure.models import AdminModel
from app.modules.notifications.application.use_cases.notify_event import notify_event
from app.modules.site_content.infrastructure.models import (
    BannerModel,
    BlogPostModel,
    ContactLeadModel,
    LegalDocumentModel,
    LegalDocumentVersionModel,
    SiteSettingModel,
    StoryModel,
    TestimonialModel,
    WebServiceModel,
)
from app.shared.domain.exceptions import EntityNotFoundError, ValidationError
from app.shared.rate_limit import limiter

router = APIRouter(prefix="/public", tags=["Público (web)"])

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")

LegalDocType = Literal["terms_and_conditions", "privacy_policy"]

# Whitelist explícita: nunca volcar la tabla site_settings completa (podría
# tener claves internas sin filtrar en el futuro).
PUBLIC_SETTINGS_KEYS = {
    "business_hours",
    "contact_email",
    "contact_phones",
    "social_facebook",
    "social_instagram",
}

CACHE_HEADER = "public, max-age=300"

BANNER_AUDIENCES = {"web", "app", "ambos"}


# ============================================================
# SCHEMAS
# ============================================================


class PublicBannerResponse(BaseModel):
    id: UUID
    image_url: str
    title: str | None = None
    link_url: str | None = None
    sort_order: int
    audience: str


class PublicStoryResponse(BaseModel):
    id: UUID
    image_url: str
    description: str
    sort_order: int


class PublicWebServiceResponse(BaseModel):
    id: UUID
    title: str
    description: str
    image_url: str | None = None
    sort_order: int


class PublicTestimonialResponse(BaseModel):
    id: UUID
    name: str
    position: str | None = None
    company: str | None = None
    content: str
    image_url: str | None = None
    sort_order: int


class PublicBlogPostSummary(BaseModel):
    id: UUID
    title: str
    slug: str
    excerpt: str | None = None
    image_url: str | None = None
    published_at: str | None = None


class PublicBlogPostDetail(BaseModel):
    id: UUID
    title: str
    slug: str
    excerpt: str | None = None
    content: str
    image_url: str | None = None
    published_at: str | None = None


class PublicBlogCommentResponse(BaseModel):
    id: UUID
    name: str
    content: str
    created_at: str


class CreatePublicBlogCommentRequest(BaseModel):
    name: str = Field(max_length=200)
    email: EmailStr
    content: str = Field(max_length=3000)
    # Honeypot, mismo criterio que el formulario de contacto.
    website: str | None = None


class PublicLegalResponse(BaseModel):
    version_number: int
    content: str
    published_at: str | None = None


class CreatePublicContactLeadRequest(BaseModel):
    name: str = Field(max_length=200)
    phone: str | None = Field(default=None, max_length=20)
    email: EmailStr | None = None
    message: str = Field(max_length=5000)
    # Honeypot: campo invisible en el form real. Un bot que lo rellene recibe
    # un 201 falso (para no delatar el filtro) pero no se persiste nada.
    website: str | None = None


class PublicContactLeadResponse(BaseModel):
    id: UUID
    created_at: str


# ============================================================
# ENDPOINTS
# ============================================================


@router.get("/banners", response_model=list[PublicBannerResponse], summary="Banners activos")
@limiter.limit("120/minute")
async def public_list_banners(
    request: Request,
    response: Response,
    session: DbSession,
    audience: str | None = Query(
        default=None,
        description=(
            "web | app | ambos. Filtra por audiencia: además de los banners con "
            "esa audiencia exacta, siempre incluye los de audience='ambos'. Sin "
            "filtro, devuelve todos (comportamiento previo, para no romper la web)."
        ),
    ),
) -> list[PublicBannerResponse]:
    if audience is not None and audience not in BANNER_AUDIENCES:
        raise ValidationError(f"audience inválido: '{audience}' (web | app | ambos)")

    filters = [
        BannerModel.organization_id == DEFAULT_ORG,
        BannerModel.is_active.is_(True),
        BannerModel.deleted_at.is_(None),
    ]
    if audience is not None and audience != "ambos":
        filters.append(BannerModel.audience.in_([audience, "ambos"]))
    elif audience == "ambos":
        filters.append(BannerModel.audience == "ambos")

    stmt = select(BannerModel).where(and_(*filters)).order_by(BannerModel.sort_order)
    result = await session.execute(stmt)
    response.headers["Cache-Control"] = CACHE_HEADER
    return [
        PublicBannerResponse(
            id=m.id, image_url=m.image_url, title=m.title, link_url=m.link_url,
            sort_order=m.sort_order, audience=m.audience,
        )
        for m in result.scalars().all()
    ]


@router.get("/stories", response_model=list[PublicStoryResponse], summary="Historias activas")
@limiter.limit("120/minute")
async def public_list_stories(
    request: Request, response: Response, session: DbSession
) -> list[PublicStoryResponse]:
    stmt = (
        select(StoryModel)
        .where(
            and_(
                StoryModel.organization_id == DEFAULT_ORG,
                StoryModel.is_active.is_(True),
                StoryModel.deleted_at.is_(None),
            )
        )
        .order_by(StoryModel.sort_order)
    )
    result = await session.execute(stmt)
    response.headers["Cache-Control"] = CACHE_HEADER
    return [
        PublicStoryResponse(
            id=m.id, image_url=m.image_url, description=m.description, sort_order=m.sort_order
        )
        for m in result.scalars().all()
    ]


@router.get(
    "/web-services",
    response_model=list[PublicWebServiceResponse],
    summary="Servicios (contenido web) activos",
)
@limiter.limit("120/minute")
async def public_list_web_services(
    request: Request, response: Response, session: DbSession
) -> list[PublicWebServiceResponse]:
    stmt = (
        select(WebServiceModel)
        .where(
            and_(
                WebServiceModel.organization_id == DEFAULT_ORG,
                WebServiceModel.is_active.is_(True),
                WebServiceModel.deleted_at.is_(None),
            )
        )
        .order_by(WebServiceModel.sort_order)
    )
    result = await session.execute(stmt)
    response.headers["Cache-Control"] = CACHE_HEADER
    return [
        PublicWebServiceResponse(
            id=m.id, title=m.title, description=m.description, image_url=m.image_url,
            sort_order=m.sort_order,
        )
        for m in result.scalars().all()
    ]


@router.get(
    "/testimonials", response_model=list[PublicTestimonialResponse], summary="Testimonios activos"
)
@limiter.limit("120/minute")
async def public_list_testimonials(
    request: Request, response: Response, session: DbSession
) -> list[PublicTestimonialResponse]:
    stmt = (
        select(TestimonialModel)
        .where(
            and_(
                TestimonialModel.organization_id == DEFAULT_ORG,
                TestimonialModel.is_active.is_(True),
                TestimonialModel.deleted_at.is_(None),
            )
        )
        .order_by(TestimonialModel.sort_order)
    )
    result = await session.execute(stmt)
    response.headers["Cache-Control"] = CACHE_HEADER
    return [
        PublicTestimonialResponse(
            id=m.id, name=m.name, position=m.position, company=m.company, content=m.content,
            image_url=m.image_url, sort_order=m.sort_order,
        )
        for m in result.scalars().all()
    ]


@router.get("/blog-posts", response_model=list[PublicBlogPostSummary], summary="Posts de blog publicados")
@limiter.limit("120/minute")
async def public_list_blog_posts(
    request: Request, response: Response, session: DbSession
) -> list[PublicBlogPostSummary]:
    stmt = (
        select(BlogPostModel)
        .where(
            and_(
                BlogPostModel.organization_id == DEFAULT_ORG,
                BlogPostModel.is_active.is_(True),
                BlogPostModel.deleted_at.is_(None),
                BlogPostModel.published_at.is_not(None),
            )
        )
        .order_by(BlogPostModel.published_at.desc())
    )
    result = await session.execute(stmt)
    response.headers["Cache-Control"] = CACHE_HEADER
    return [
        PublicBlogPostSummary(
            id=m.id, title=m.title, slug=m.slug, excerpt=m.excerpt, image_url=m.image_url,
            published_at=m.published_at.isoformat() if m.published_at else None,
        )
        for m in result.scalars().all()
    ]


@router.get(
    "/blog-posts/{slug}", response_model=PublicBlogPostDetail, summary="Detalle de un post por slug"
)
@limiter.limit("120/minute")
async def public_get_blog_post(
    request: Request, response: Response, slug: str, session: DbSession
) -> PublicBlogPostDetail:
    stmt = select(BlogPostModel).where(
        and_(
            BlogPostModel.organization_id == DEFAULT_ORG,
            BlogPostModel.slug == slug,
            BlogPostModel.is_active.is_(True),
            BlogPostModel.deleted_at.is_(None),
            BlogPostModel.published_at.is_not(None),
        )
    )
    result = await session.execute(stmt)
    model = result.scalar_one_or_none()
    if model is None:
        raise EntityNotFoundError("BlogPost", slug)
    response.headers["Cache-Control"] = CACHE_HEADER
    return PublicBlogPostDetail(
        id=model.id, title=model.title, slug=model.slug, excerpt=model.excerpt,
        content=model.content, image_url=model.image_url,
        published_at=model.published_at.isoformat() if model.published_at else None,
    )


async def _get_published_post_or_404(session: DbSession, slug: str) -> BlogPostModel:
    stmt = select(BlogPostModel).where(
        and_(
            BlogPostModel.organization_id == DEFAULT_ORG,
            BlogPostModel.slug == slug,
            BlogPostModel.is_active.is_(True),
            BlogPostModel.deleted_at.is_(None),
            BlogPostModel.published_at.is_not(None),
        )
    )
    result = await session.execute(stmt)
    model = result.scalar_one_or_none()
    if model is None:
        raise EntityNotFoundError("BlogPost", slug)
    return model


@router.get(
    "/blog-posts/{slug}/comments",
    response_model=list[PublicBlogCommentResponse],
    summary="Comentarios aprobados de un post",
)
@limiter.limit("120/minute")
async def public_list_blog_comments(
    request: Request, response: Response, slug: str, session: DbSession
) -> list[PublicBlogCommentResponse]:
    from app.modules.site_content.infrastructure.models import BlogCommentModel

    post = await _get_published_post_or_404(session, slug)
    stmt = (
        select(BlogCommentModel)
        .where(
            and_(BlogCommentModel.blog_post_id == post.id, BlogCommentModel.status == "aprobado")
        )
        .order_by(BlogCommentModel.created_at.asc())
    )
    result = await session.execute(stmt)
    response.headers["Cache-Control"] = CACHE_HEADER
    return [
        PublicBlogCommentResponse(
            id=m.id, name=m.name, content=m.content, created_at=m.created_at.isoformat()
        )
        for m in result.scalars().all()
    ]


@router.post(
    "/blog-posts/{slug}/comments",
    response_model=PublicBlogCommentResponse,
    status_code=201,
    summary="Dejar un comentario en un post",
    description=(
        "Público, sin auth. Requiere nombre + correo (no se verifica la propiedad del "
        "correo, solo el formato — mismo criterio que WordPress con comentarios de "
        "invitado). Queda en estado 'pendiente' hasta que un admin lo apruebe desde el "
        "backoffice — nunca se publica directo, evita mostrar spam de inmediato. Rate "
        "limit agresivo (5/hora por IP), mismo criterio que el formulario de contacto."
    ),
)
@limiter.limit("5/hour")
async def public_create_blog_comment(
    request: Request, slug: str, body: CreatePublicBlogCommentRequest, session: DbSession
) -> PublicBlogCommentResponse:
    from app.modules.site_content.infrastructure.models import BlogCommentModel

    post = await _get_published_post_or_404(session, slug)

    if body.website:
        # Honeypot relleno → bot. 201 falso, no se persiste nada.
        return PublicBlogCommentResponse(
            id=uuid4(), name=body.name, content=body.content,
            created_at=datetime.now(UTC).isoformat(),
        )

    model = BlogCommentModel(
        blog_post_id=post.id, name=body.name, email=body.email, content=body.content,
        status="pendiente",
    )
    session.add(model)
    await session.flush()
    await session.refresh(model)

    admin_ids_result = await session.execute(
        select(AdminModel.id).where(AdminModel.is_active.is_(True), AdminModel.deleted_at.is_(None))
    )
    await notify_event(
        session,
        event_type="nuevo_comentario_blog",
        title="Nuevo comentario en el blog",
        message=(
            f"{body.name} dejó un comentario en '{post.title}' — pendiente de aprobación."
        ),
        admin_ids=list(admin_ids_result.scalars().all()),
    )

    return PublicBlogCommentResponse(
        id=model.id, name=model.name, content=model.content,
        created_at=model.created_at.isoformat(),
    )


@router.get(
    "/legal/{doc_type}",
    response_model=PublicLegalResponse,
    summary="Última versión publicada de un documento legal",
)
@limiter.limit("120/minute")
async def public_get_legal(
    request: Request, response: Response, doc_type: LegalDocType, session: DbSession
) -> PublicLegalResponse:
    doc_stmt = select(LegalDocumentModel).where(
        and_(
            LegalDocumentModel.organization_id == DEFAULT_ORG,
            LegalDocumentModel.document_type == doc_type,
        )
    )
    doc = (await session.execute(doc_stmt)).scalar_one_or_none()
    if doc is None:
        raise EntityNotFoundError("LegalDocument", doc_type)

    version_stmt = (
        select(LegalDocumentVersionModel)
        .where(
            and_(
                LegalDocumentVersionModel.document_id == doc.id,
                LegalDocumentVersionModel.is_published.is_(True),
            )
        )
        .order_by(LegalDocumentVersionModel.version_number.desc())
        .limit(1)
    )
    version = (await session.execute(version_stmt)).scalar_one_or_none()
    if version is None:
        raise EntityNotFoundError("LegalDocumentVersion", f"{doc_type} (sin versión publicada)")

    response.headers["Cache-Control"] = CACHE_HEADER
    return PublicLegalResponse(
        version_number=version.version_number,
        content=version.content,
        published_at=version.published_at.isoformat() if version.published_at else None,
    )


@router.get("/settings", summary="Configuración pública (whitelist)")
@limiter.limit("120/minute")
async def public_get_settings(
    request: Request, response: Response, session: DbSession
) -> dict[str, str]:
    stmt = select(SiteSettingModel).where(
        and_(
            SiteSettingModel.organization_id == DEFAULT_ORG,
            SiteSettingModel.key.in_(PUBLIC_SETTINGS_KEYS),
        )
    )
    result = await session.execute(stmt)
    response.headers["Cache-Control"] = CACHE_HEADER
    return {m.key: m.value for m in result.scalars().all()}


@router.post(
    "/contact-leads",
    response_model=PublicContactLeadResponse,
    status_code=201,
    summary="Enviar formulario de contacto",
    description=(
        "Público, sin auth. Rate limit agresivo (5/hora por IP) por ser el "
        "principal vector de spam. `status` y `origin` los fija el backend "
        "(`nuevo`/`web`), cualquier valor enviado en el body se ignora."
    ),
)
@limiter.limit("5/hour")
async def public_create_contact_lead(
    request: Request, body: CreatePublicContactLeadRequest, session: DbSession
) -> PublicContactLeadResponse:
    if body.website:
        # Honeypot relleno → casi seguro un bot. 201 falso para no delatar el
        # filtro, pero no se persiste nada.
        return PublicContactLeadResponse(id=uuid4(), created_at=datetime.now(UTC).isoformat())

    if not body.phone and not body.email:
        raise ValidationError("Debes indicar al menos un teléfono o un correo de contacto")

    model = ContactLeadModel(
        organization_id=DEFAULT_ORG,
        name=body.name,
        phone=body.phone,
        email=body.email,
        message=body.message,
        status="nuevo",
        origin="web",
    )
    session.add(model)
    await session.flush()
    await session.refresh(model)

    admin_ids_result = await session.execute(
        select(AdminModel.id).where(AdminModel.is_active.is_(True), AdminModel.deleted_at.is_(None))
    )
    await notify_event(
        session,
        event_type="nuevo_contacto",
        title="Nuevo mensaje de contacto",
        message=f"{body.name} envió un mensaje desde el formulario de contacto de la web.",
        admin_ids=list(admin_ids_result.scalars().all()),
    )

    return PublicContactLeadResponse(id=model.id, created_at=model.created_at.isoformat())
