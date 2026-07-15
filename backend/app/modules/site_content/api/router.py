"""
Site Content Module — API Router (CMS del sitio público).

Endpoints:
  IMÁGENES:   POST /api/v1/site/uploads/image (retorna URL para usar en image_url)
  BANNERS:    CRUD /api/v1/site/banners
  HISTORIAS:  CRUD /api/v1/site/stories
  SERVICIOS:  CRUD /api/v1/site/web-services
  TESTIMONIOS: CRUD /api/v1/site/testimonials
  BLOG:       CRUD /api/v1/site/blog-posts
  CONTACTO:   GET+PATCH /api/v1/site/contact-leads
  TÉRMINOS:   GET+POST /api/v1/site/legal/{type}
  CONFIG:     GET+PUT /api/v1/site/settings
"""

import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

import bleach
from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, func, select

from app.api.dependencies import AnyPermissionChecker, CurrentAdminId, DbSession, PermissionChecker
from app.config import get_settings
from app.infrastructure.storage.supabase_storage import SupabaseStorage
from app.shared.domain.exceptions import EntityNotFoundError, ValidationError

# Únicos tipos de documento legal soportados (ya sembrados en la BD).
LegalDocType = Literal["terms_and_conditions", "privacy_policy"]

router = APIRouter(prefix="/site", tags=["CMS — Contenido Web"])

IMAGE_CONTENT_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024  # 5MB, igual al límite configurado en el bucket

# Cualquiera de estos permisos de "create" habilita subir una imagen: el mismo
# endpoint sirve a los 4 tipos de contenido que usan image_url.
IMAGE_UPLOAD_PERMISSIONS = [
    ("banners", "create"),
    ("historias", "create"),
    ("servicios_web", "create"),
    ("testimonios", "create"),
    ("blog", "create"),
]

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")

# HTML whitelist (S-20: previene XSS en editor WYSIWYG)
ALLOWED_TAGS = [
    "p",
    "br",
    "strong",
    "em",
    "u",
    "s",
    "h1",
    "h2",
    "h3",
    "h4",
    "ul",
    "ol",
    "li",
    "a",
    "img",
    "blockquote",
    "hr",
    "span",
]
ALLOWED_ATTRS = {
    "a": ["href", "target"],
    "img": ["src", "alt", "width", "height"],
    "span": ["style"],
}


def sanitize_html(html: str) -> str:
    """Sanitiza HTML eliminando tags/atributos no permitidos."""
    return bleach.clean(html, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRS, strip=True)


# ============================================================
# SCHEMAS
# ============================================================


BANNER_AUDIENCES = {"web", "app", "ambos"}


class BannerRequest(BaseModel):
    image_url: str
    title: str | None = None
    link_url: str | None = None
    is_active: bool = True
    sort_order: int = 0
    audience: str = Field(
        default="web",
        description=(
            "web | app | ambos. Determina dónde se muestra el banner y cambia el "
            "significado de link_url: para 'web'/'ambos' es una ruta del sitio "
            "Next.js (ej. '/servicios'); para 'app' es una ruta interna de la app "
            "(ej. '/(client)/new-order')."
        ),
    )

    @field_validator("audience")
    @classmethod
    def validate_audience(cls, value: str) -> str:
        if value not in BANNER_AUDIENCES:
            raise ValueError(f"audience inválido: '{value}' (web | app | ambos)")
        return value


class UpdateBannerRequest(BaseModel):
    image_url: str | None = None
    title: str | None = None
    link_url: str | None = None
    is_active: bool | None = None
    sort_order: int | None = None
    audience: str | None = None

    @field_validator("audience")
    @classmethod
    def validate_audience(cls, value: str | None) -> str | None:
        if value is not None and value not in BANNER_AUDIENCES:
            raise ValueError(f"audience inválido: '{value}' (web | app | ambos)")
        return value


class BannerResponse(BaseModel):
    id: UUID
    image_url: str
    title: str | None
    link_url: str | None
    is_active: bool
    sort_order: int
    audience: str


class StoryRequest(BaseModel):
    image_url: str
    description: str  # HTML
    is_active: bool = True
    sort_order: int = 0


class UpdateStoryRequest(BaseModel):
    image_url: str | None = None
    description: str | None = None  # HTML
    is_active: bool | None = None
    sort_order: int | None = None


class StoryResponse(BaseModel):
    id: UUID
    image_url: str
    description: str
    is_active: bool
    sort_order: int


class WebServiceRequest(BaseModel):
    title: str = Field(max_length=255)
    description: str  # HTML
    image_url: str | None = None
    is_active: bool = True
    sort_order: int = 0


class UpdateWebServiceRequest(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    description: str | None = None  # HTML
    image_url: str | None = None
    is_active: bool | None = None
    sort_order: int | None = None


class WebServiceResponse(BaseModel):
    id: UUID
    title: str
    description: str
    image_url: str | None
    is_active: bool
    sort_order: int


class TestimonialRequest(BaseModel):
    name: str = Field(max_length=200)
    position: str | None = None
    company: str | None = None
    content: str  # HTML
    image_url: str | None = None
    is_active: bool = True
    sort_order: int = 0


class UpdateTestimonialRequest(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    position: str | None = None
    company: str | None = None
    content: str | None = None  # HTML
    image_url: str | None = None
    is_active: bool | None = None
    sort_order: int | None = None


class TestimonialResponse(BaseModel):
    id: UUID
    name: str
    position: str | None
    company: str | None
    content: str
    image_url: str | None
    is_active: bool
    sort_order: int


class BlogPostRequest(BaseModel):
    title: str = Field(max_length=255)
    slug: str | None = Field(
        default=None,
        description="Si se omite, se genera automáticamente a partir del título.",
    )
    excerpt: str | None = Field(default=None, max_length=500)
    content: str  # HTML
    image_url: str | None = None
    is_active: bool = True
    is_published: bool = Field(
        default=True,
        description="Si es true, fija published_at=ahora (o lo conserva si ya existía).",
    )


class UpdateBlogPostRequest(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    slug: str | None = None
    excerpt: str | None = Field(default=None, max_length=500)
    content: str | None = None  # HTML
    image_url: str | None = None
    is_active: bool | None = None
    is_published: bool | None = None


class BlogPostResponse(BaseModel):
    id: UUID
    title: str
    slug: str
    excerpt: str | None
    content: str
    image_url: str | None
    is_active: bool
    published_at: str | None
    created_at: str


def _slugify(title: str) -> str:
    slug = title.strip().lower()
    slug = (
        slug.replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
        .replace("ñ", "n")
    )
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")
    return slug or "post"


async def _unique_slug(session: DbSession, base_slug: str, exclude_id: UUID | None = None) -> str:
    """Desambigua colisiones agregando -2, -3... — mismo criterio que
    cualquier generador de slug: nunca pisa un post existente."""
    from app.modules.site_content.infrastructure.models import BlogPostModel

    candidate = base_slug
    suffix = 2
    while True:
        stmt = select(BlogPostModel).where(
            and_(BlogPostModel.organization_id == DEFAULT_ORG, BlogPostModel.slug == candidate)
        )
        if exclude_id is not None:
            stmt = stmt.where(BlogPostModel.id != exclude_id)
        result = await session.execute(stmt)
        if result.scalar_one_or_none() is None:
            return candidate
        candidate = f"{base_slug}-{suffix}"
        suffix += 1


def _blog_post_to_response(model) -> "BlogPostResponse":  # noqa: ANN001
    return BlogPostResponse(
        id=model.id,
        title=model.title,
        slug=model.slug,
        excerpt=model.excerpt,
        content=model.content,
        image_url=model.image_url,
        is_active=model.is_active,
        published_at=model.published_at.isoformat() if model.published_at else None,
        created_at=model.created_at.isoformat(),
    )


class BlogCommentResponse(BaseModel):
    id: UUID
    blog_post_id: UUID
    name: str
    email: str
    content: str
    status: str
    created_at: str


class UpdateBlogCommentStatusRequest(BaseModel):
    status: Literal["pendiente", "aprobado", "rechazado"]


def _blog_comment_to_response(model) -> "BlogCommentResponse":  # noqa: ANN001
    return BlogCommentResponse(
        id=model.id,
        blog_post_id=model.blog_post_id,
        name=model.name,
        email=model.email,
        content=model.content,
        status=model.status,
        created_at=model.created_at.isoformat(),
    )


class ContactLeadResponse(BaseModel):
    id: UUID
    name: str
    phone: str | None
    email: str | None
    message: str
    status: str
    origin: str
    created_at: str


class UpdateLeadStatusRequest(BaseModel):
    status: Literal["nuevo", "contactado", "descartado"]


class LegalVersionResponse(BaseModel):
    id: UUID
    version_number: int
    content: str
    is_published: bool
    published_at: str | None
    created_at: str


class CreateLegalVersionRequest(BaseModel):
    content: str  # HTML
    publish: bool = False


class SettingResponse(BaseModel):
    key: str
    value: str


class UpdateSettingsRequest(BaseModel):
    settings: dict[str, str]


class UploadImageResponse(BaseModel):
    url: str


# ============================================================
# UPLOADS
# ============================================================


@router.post(
    "/uploads/image",
    response_model=UploadImageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Subir imagen (banners, historias, servicios web, testimonios)",
    description=(
        "Sube una imagen (JPEG, PNG o WEBP; máx. 5MB) a Supabase Storage y retorna "
        "su URL pública, para usarla luego en `image_url` al crear/actualizar contenido."
    ),
    dependencies=[Depends(AnyPermissionChecker(IMAGE_UPLOAD_PERMISSIONS))],
)
async def upload_site_image(file: UploadFile = File(...)) -> UploadImageResponse:
    if file.content_type not in IMAGE_CONTENT_TYPES:
        raise ValidationError(
            f"Tipo de archivo no permitido: '{file.content_type}'. Use JPEG, PNG o WEBP."
        )

    content = await file.read()
    if len(content) > MAX_IMAGE_SIZE_BYTES:
        raise ValidationError("El archivo excede el tamaño máximo permitido (5MB).")

    extension = IMAGE_CONTENT_TYPES[file.content_type]
    path = f"images/{uuid4()}.{extension}"

    storage = SupabaseStorage(bucket=get_settings().supabase_images_bucket)
    url = await storage.upload(content, path, file.content_type)
    return UploadImageResponse(url=url)


# ============================================================
# BANNERS
# ============================================================


@router.get(
    "/banners",
    response_model=list[BannerResponse],
    dependencies=[Depends(PermissionChecker("banners", "view"))],
)
async def list_banners(session: DbSession) -> list[BannerResponse]:
    from app.modules.site_content.infrastructure.models import BannerModel

    stmt = (
        select(BannerModel)
        .where(and_(BannerModel.organization_id == DEFAULT_ORG, BannerModel.deleted_at.is_(None)))
        .order_by(BannerModel.sort_order)
    )
    result = await session.execute(stmt)
    return [
        BannerResponse(
            id=m.id,
            image_url=m.image_url,
            title=m.title,
            link_url=m.link_url,
            is_active=m.is_active,
            sort_order=m.sort_order,
            audience=m.audience,
        )
        for m in result.scalars().all()
    ]


@router.post(
    "/banners",
    response_model=BannerResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(PermissionChecker("banners", "create"))],
)
async def create_banner(body: BannerRequest, session: DbSession) -> BannerResponse:
    from app.modules.site_content.infrastructure.models import BannerModel

    model = BannerModel(
        organization_id=DEFAULT_ORG,
        image_url=body.image_url,
        title=body.title,
        link_url=body.link_url,
        is_active=body.is_active,
        sort_order=body.sort_order,
        audience=body.audience,
    )
    session.add(model)
    await session.flush()
    await session.refresh(model)
    return BannerResponse(
        id=model.id,
        image_url=model.image_url,
        title=model.title,
        link_url=model.link_url,
        is_active=model.is_active,
        sort_order=model.sort_order,
        audience=model.audience,
    )


@router.patch(
    "/banners/{banner_id}",
    response_model=BannerResponse,
    dependencies=[Depends(PermissionChecker("banners", "edit"))],
)
async def update_banner(
    banner_id: UUID, body: UpdateBannerRequest, session: DbSession
) -> BannerResponse:
    from app.modules.site_content.infrastructure.models import BannerModel

    model = await session.get(BannerModel, banner_id)
    if model is None or model.deleted_at is not None:
        raise EntityNotFoundError("Banner", str(banner_id))
    if body.image_url is not None:
        model.image_url = body.image_url
    if body.title is not None:
        model.title = body.title
    if body.link_url is not None:
        model.link_url = body.link_url
    if body.is_active is not None:
        model.is_active = body.is_active
    if body.sort_order is not None:
        model.sort_order = body.sort_order
    if body.audience is not None:
        model.audience = body.audience
    await session.flush()
    return BannerResponse(
        id=model.id,
        image_url=model.image_url,
        title=model.title,
        link_url=model.link_url,
        is_active=model.is_active,
        sort_order=model.sort_order,
        audience=model.audience,
    )


@router.delete(
    "/banners/{banner_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(PermissionChecker("banners", "delete"))],
)
async def delete_banner(banner_id: UUID, session: DbSession) -> None:
    from app.modules.site_content.infrastructure.models import BannerModel

    model = await session.get(BannerModel, banner_id)
    if model is None:
        raise EntityNotFoundError("Banner", str(banner_id))
    model.deleted_at = datetime.now(UTC)
    await session.flush()


# ============================================================
# STORIES
# ============================================================


@router.get(
    "/stories",
    response_model=list[StoryResponse],
    dependencies=[Depends(PermissionChecker("historias", "view"))],
)
async def list_stories(session: DbSession) -> list[StoryResponse]:
    from app.modules.site_content.infrastructure.models import StoryModel

    stmt = (
        select(StoryModel)
        .where(and_(StoryModel.organization_id == DEFAULT_ORG, StoryModel.deleted_at.is_(None)))
        .order_by(StoryModel.sort_order)
    )
    result = await session.execute(stmt)
    return [
        StoryResponse(
            id=m.id,
            image_url=m.image_url,
            description=m.description,
            is_active=m.is_active,
            sort_order=m.sort_order,
        )
        for m in result.scalars().all()
    ]


@router.post(
    "/stories",
    response_model=StoryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(PermissionChecker("historias", "create"))],
)
async def create_story(body: StoryRequest, session: DbSession) -> StoryResponse:
    from app.modules.site_content.infrastructure.models import StoryModel

    model = StoryModel(
        organization_id=DEFAULT_ORG,
        image_url=body.image_url,
        description=sanitize_html(body.description),
        is_active=body.is_active,
        sort_order=body.sort_order,
    )
    session.add(model)
    await session.flush()
    await session.refresh(model)
    return StoryResponse(
        id=model.id,
        image_url=model.image_url,
        description=model.description,
        is_active=model.is_active,
        sort_order=model.sort_order,
    )


@router.patch(
    "/stories/{story_id}",
    response_model=StoryResponse,
    dependencies=[Depends(PermissionChecker("historias", "edit"))],
)
async def update_story(
    story_id: UUID, body: UpdateStoryRequest, session: DbSession
) -> StoryResponse:
    from app.modules.site_content.infrastructure.models import StoryModel

    model = await session.get(StoryModel, story_id)
    if model is None or model.deleted_at is not None:
        raise EntityNotFoundError("Story", str(story_id))
    if body.image_url is not None:
        model.image_url = body.image_url
    if body.description is not None:
        model.description = sanitize_html(body.description)
    if body.is_active is not None:
        model.is_active = body.is_active
    if body.sort_order is not None:
        model.sort_order = body.sort_order
    await session.flush()
    return StoryResponse(
        id=model.id,
        image_url=model.image_url,
        description=model.description,
        is_active=model.is_active,
        sort_order=model.sort_order,
    )


@router.delete(
    "/stories/{story_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(PermissionChecker("historias", "delete"))],
)
async def delete_story(story_id: UUID, session: DbSession) -> None:
    from app.modules.site_content.infrastructure.models import StoryModel

    model = await session.get(StoryModel, story_id)
    if model is None:
        raise EntityNotFoundError("Story", str(story_id))
    model.deleted_at = datetime.now(UTC)
    await session.flush()


# ============================================================
# WEB SERVICES (contenido, no catálogo)
# ============================================================


@router.get(
    "/web-services",
    response_model=list[WebServiceResponse],
    dependencies=[Depends(PermissionChecker("servicios_web", "view"))],
)
async def list_web_services(session: DbSession) -> list[WebServiceResponse]:
    from app.modules.site_content.infrastructure.models import WebServiceModel

    stmt = (
        select(WebServiceModel)
        .where(
            and_(
                WebServiceModel.organization_id == DEFAULT_ORG, WebServiceModel.deleted_at.is_(None)
            )
        )
        .order_by(WebServiceModel.sort_order)
    )
    result = await session.execute(stmt)
    return [
        WebServiceResponse(
            id=m.id,
            title=m.title,
            description=m.description,
            image_url=m.image_url,
            is_active=m.is_active,
            sort_order=m.sort_order,
        )
        for m in result.scalars().all()
    ]


@router.post(
    "/web-services",
    response_model=WebServiceResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(PermissionChecker("servicios_web", "create"))],
)
async def create_web_service(body: WebServiceRequest, session: DbSession) -> WebServiceResponse:
    from app.modules.site_content.infrastructure.models import WebServiceModel

    model = WebServiceModel(
        organization_id=DEFAULT_ORG,
        title=body.title,
        description=sanitize_html(body.description),
        image_url=body.image_url,
        is_active=body.is_active,
        sort_order=body.sort_order,
    )
    session.add(model)
    await session.flush()
    await session.refresh(model)
    return WebServiceResponse(
        id=model.id,
        title=model.title,
        description=model.description,
        image_url=model.image_url,
        is_active=model.is_active,
        sort_order=model.sort_order,
    )


@router.patch(
    "/web-services/{web_service_id}",
    response_model=WebServiceResponse,
    dependencies=[Depends(PermissionChecker("servicios_web", "edit"))],
)
async def update_web_service(
    web_service_id: UUID, body: UpdateWebServiceRequest, session: DbSession
) -> WebServiceResponse:
    from app.modules.site_content.infrastructure.models import WebServiceModel

    model = await session.get(WebServiceModel, web_service_id)
    if model is None or model.deleted_at is not None:
        raise EntityNotFoundError("WebService", str(web_service_id))
    if body.title is not None:
        model.title = body.title
    if body.description is not None:
        model.description = sanitize_html(body.description)
    if body.image_url is not None:
        model.image_url = body.image_url
    if body.is_active is not None:
        model.is_active = body.is_active
    if body.sort_order is not None:
        model.sort_order = body.sort_order
    await session.flush()
    return WebServiceResponse(
        id=model.id,
        title=model.title,
        description=model.description,
        image_url=model.image_url,
        is_active=model.is_active,
        sort_order=model.sort_order,
    )


@router.delete(
    "/web-services/{web_service_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(PermissionChecker("servicios_web", "delete"))],
)
async def delete_web_service(web_service_id: UUID, session: DbSession) -> None:
    from app.modules.site_content.infrastructure.models import WebServiceModel

    model = await session.get(WebServiceModel, web_service_id)
    if model is None:
        raise EntityNotFoundError("WebService", str(web_service_id))
    model.deleted_at = datetime.now(UTC)
    await session.flush()


# ============================================================
# TESTIMONIALS
# ============================================================


@router.get(
    "/testimonials",
    response_model=list[TestimonialResponse],
    dependencies=[Depends(PermissionChecker("testimonios", "view"))],
)
async def list_testimonials(session: DbSession) -> list[TestimonialResponse]:
    from app.modules.site_content.infrastructure.models import TestimonialModel

    stmt = (
        select(TestimonialModel)
        .where(
            and_(
                TestimonialModel.organization_id == DEFAULT_ORG,
                TestimonialModel.deleted_at.is_(None),
            )
        )
        .order_by(TestimonialModel.sort_order)
    )
    result = await session.execute(stmt)
    return [
        TestimonialResponse(
            id=m.id,
            name=m.name,
            position=m.position,
            company=m.company,
            content=m.content,
            image_url=m.image_url,
            is_active=m.is_active,
            sort_order=m.sort_order,
        )
        for m in result.scalars().all()
    ]


@router.post(
    "/testimonials",
    response_model=TestimonialResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(PermissionChecker("testimonios", "create"))],
)
async def create_testimonial(body: TestimonialRequest, session: DbSession) -> TestimonialResponse:
    from app.modules.site_content.infrastructure.models import TestimonialModel

    model = TestimonialModel(
        organization_id=DEFAULT_ORG,
        name=body.name,
        position=body.position,
        company=body.company,
        content=sanitize_html(body.content),
        image_url=body.image_url,
        is_active=body.is_active,
        sort_order=body.sort_order,
    )
    session.add(model)
    await session.flush()
    await session.refresh(model)
    return TestimonialResponse(
        id=model.id,
        name=model.name,
        position=model.position,
        company=model.company,
        content=model.content,
        image_url=model.image_url,
        is_active=model.is_active,
        sort_order=model.sort_order,
    )


@router.patch(
    "/testimonials/{testimonial_id}",
    response_model=TestimonialResponse,
    dependencies=[Depends(PermissionChecker("testimonios", "edit"))],
)
async def update_testimonial(
    testimonial_id: UUID, body: UpdateTestimonialRequest, session: DbSession
) -> TestimonialResponse:
    from app.modules.site_content.infrastructure.models import TestimonialModel

    model = await session.get(TestimonialModel, testimonial_id)
    if model is None or model.deleted_at is not None:
        raise EntityNotFoundError("Testimonial", str(testimonial_id))
    if body.name is not None:
        model.name = body.name
    if body.position is not None:
        model.position = body.position
    if body.company is not None:
        model.company = body.company
    if body.content is not None:
        model.content = sanitize_html(body.content)
    if body.image_url is not None:
        model.image_url = body.image_url
    if body.is_active is not None:
        model.is_active = body.is_active
    if body.sort_order is not None:
        model.sort_order = body.sort_order
    await session.flush()
    return TestimonialResponse(
        id=model.id,
        name=model.name,
        position=model.position,
        company=model.company,
        content=model.content,
        image_url=model.image_url,
        is_active=model.is_active,
        sort_order=model.sort_order,
    )


@router.delete(
    "/testimonials/{testimonial_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(PermissionChecker("testimonios", "delete"))],
)
async def delete_testimonial(testimonial_id: UUID, session: DbSession) -> None:
    from app.modules.site_content.infrastructure.models import TestimonialModel

    model = await session.get(TestimonialModel, testimonial_id)
    if model is None:
        raise EntityNotFoundError("Testimonial", str(testimonial_id))
    model.deleted_at = datetime.now(UTC)
    await session.flush()


# ============================================================
# BLOG
# ============================================================


@router.get(
    "/blog-posts",
    response_model=list[BlogPostResponse],
    dependencies=[Depends(PermissionChecker("blog", "view"))],
)
async def list_blog_posts(session: DbSession) -> list[BlogPostResponse]:
    from app.modules.site_content.infrastructure.models import BlogPostModel

    stmt = (
        select(BlogPostModel)
        .where(
            and_(BlogPostModel.organization_id == DEFAULT_ORG, BlogPostModel.deleted_at.is_(None))
        )
        .order_by(BlogPostModel.created_at.desc())
    )
    result = await session.execute(stmt)
    return [_blog_post_to_response(m) for m in result.scalars().all()]


@router.post(
    "/blog-posts",
    response_model=BlogPostResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(PermissionChecker("blog", "create"))],
)
async def create_blog_post(body: BlogPostRequest, session: DbSession) -> BlogPostResponse:
    from app.modules.site_content.infrastructure.models import BlogPostModel

    base_slug = _slugify(body.slug or body.title)
    slug = await _unique_slug(session, base_slug)
    model = BlogPostModel(
        organization_id=DEFAULT_ORG,
        title=body.title,
        slug=slug,
        excerpt=body.excerpt,
        content=sanitize_html(body.content),
        image_url=body.image_url,
        is_active=body.is_active,
        published_at=datetime.now(UTC) if body.is_published else None,
    )
    session.add(model)
    await session.flush()
    await session.refresh(model)
    return _blog_post_to_response(model)


@router.patch(
    "/blog-posts/{post_id}",
    response_model=BlogPostResponse,
    dependencies=[Depends(PermissionChecker("blog", "edit"))],
)
async def update_blog_post(
    post_id: UUID, body: UpdateBlogPostRequest, session: DbSession
) -> BlogPostResponse:
    from app.modules.site_content.infrastructure.models import BlogPostModel

    model = await session.get(BlogPostModel, post_id)
    if model is None or model.deleted_at is not None:
        raise EntityNotFoundError("BlogPost", str(post_id))
    if body.title is not None:
        model.title = body.title
    if body.slug is not None:
        model.slug = await _unique_slug(session, _slugify(body.slug), exclude_id=post_id)
    if body.excerpt is not None:
        model.excerpt = body.excerpt
    if body.content is not None:
        model.content = sanitize_html(body.content)
    if body.image_url is not None:
        model.image_url = body.image_url
    if body.is_active is not None:
        model.is_active = body.is_active
    if body.is_published is not None:
        if body.is_published and model.published_at is None:
            model.published_at = datetime.now(UTC)
        elif not body.is_published:
            model.published_at = None
    await session.flush()
    return _blog_post_to_response(model)


@router.delete(
    "/blog-posts/{post_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(PermissionChecker("blog", "delete"))],
)
async def delete_blog_post(post_id: UUID, session: DbSession) -> None:
    from app.modules.site_content.infrastructure.models import BlogPostModel

    model = await session.get(BlogPostModel, post_id)
    if model is None:
        raise EntityNotFoundError("BlogPost", str(post_id))
    model.deleted_at = datetime.now(UTC)
    await session.flush()


# ============================================================
# BLOG — COMENTARIOS (moderación)
# ============================================================


@router.get(
    "/blog-comments",
    response_model=list[BlogCommentResponse],
    dependencies=[Depends(PermissionChecker("blog", "view"))],
    summary="Listar comentarios de blog (moderación)",
)
async def list_blog_comments(
    session: DbSession,
    comment_status: str | None = Query(default=None, alias="status"),
    post_id: UUID | None = Query(default=None),
) -> list[BlogCommentResponse]:
    from app.modules.site_content.infrastructure.models import BlogCommentModel

    filters = []
    if comment_status is not None:
        filters.append(BlogCommentModel.status == comment_status)
    if post_id is not None:
        filters.append(BlogCommentModel.blog_post_id == post_id)
    stmt = select(BlogCommentModel).order_by(BlogCommentModel.created_at.desc())
    if filters:
        stmt = stmt.where(and_(*filters))
    result = await session.execute(stmt)
    return [_blog_comment_to_response(m) for m in result.scalars().all()]


@router.patch(
    "/blog-comments/{comment_id}",
    response_model=BlogCommentResponse,
    dependencies=[Depends(PermissionChecker("blog", "edit"))],
    summary="Aprobar/rechazar un comentario",
)
async def update_blog_comment_status(
    comment_id: UUID, body: UpdateBlogCommentStatusRequest, session: DbSession
) -> BlogCommentResponse:
    from app.modules.site_content.infrastructure.models import BlogCommentModel

    model = await session.get(BlogCommentModel, comment_id)
    if model is None:
        raise EntityNotFoundError("BlogComment", str(comment_id))
    model.status = body.status
    await session.flush()
    return _blog_comment_to_response(model)


# ============================================================
# CONTACT LEADS
# ============================================================


@router.get(
    "/contact-leads",
    response_model=list[ContactLeadResponse],
    dependencies=[Depends(PermissionChecker("contacto", "view"))],
)
async def list_contact_leads(
    session: DbSession, lead_status: str | None = Query(default=None, alias="status")
) -> list[ContactLeadResponse]:
    from app.modules.site_content.infrastructure.models import ContactLeadModel

    filters = [ContactLeadModel.organization_id == DEFAULT_ORG]
    if lead_status:
        filters.append(ContactLeadModel.status == lead_status)
    stmt = select(ContactLeadModel).where(*filters).order_by(ContactLeadModel.created_at.desc())
    result = await session.execute(stmt)
    return [
        ContactLeadResponse(
            id=m.id,
            name=m.name,
            phone=m.phone,
            email=m.email,
            message=m.message,
            status=m.status,
            origin=m.origin,
            created_at=m.created_at.isoformat(),
        )
        for m in result.scalars().all()
    ]


@router.patch(
    "/contact-leads/{lead_id}",
    response_model=ContactLeadResponse,
    dependencies=[Depends(PermissionChecker("contacto", "edit"))],
)
async def update_lead_status(
    lead_id: UUID, body: UpdateLeadStatusRequest, session: DbSession
) -> ContactLeadResponse:
    from app.modules.site_content.infrastructure.models import ContactLeadModel

    model = await session.get(ContactLeadModel, lead_id)
    if model is None:
        raise EntityNotFoundError("ContactLead", str(lead_id))
    model.status = body.status
    await session.flush()
    return ContactLeadResponse(
        id=model.id,
        name=model.name,
        phone=model.phone,
        email=model.email,
        message=model.message,
        status=model.status,
        origin=model.origin,
        created_at=model.created_at.isoformat(),
    )


# ============================================================
# LEGAL DOCUMENTS (Términos versionados)
# ============================================================


@router.get(
    "/legal/{doc_type}",
    response_model=list[LegalVersionResponse],
    dependencies=[Depends(PermissionChecker("terminos", "view"))],
)
async def list_legal_versions(
    doc_type: LegalDocType, session: DbSession
) -> list[LegalVersionResponse]:
    from app.modules.site_content.infrastructure.models import (
        LegalDocumentModel,
        LegalDocumentVersionModel,
    )

    doc_stmt = select(LegalDocumentModel).where(
        and_(
            LegalDocumentModel.organization_id == DEFAULT_ORG,
            LegalDocumentModel.document_type == doc_type,
        )
    )
    doc_result = await session.execute(doc_stmt)
    doc = doc_result.scalar_one_or_none()
    if doc is None:
        return []
    stmt = (
        select(LegalDocumentVersionModel)
        .where(LegalDocumentVersionModel.document_id == doc.id)
        .order_by(LegalDocumentVersionModel.version_number.desc())
    )
    result = await session.execute(stmt)
    return [
        LegalVersionResponse(
            id=v.id,
            version_number=v.version_number,
            content=v.content,
            is_published=v.is_published,
            published_at=v.published_at.isoformat() if v.published_at else None,
            created_at=v.created_at.isoformat(),
        )
        for v in result.scalars().all()
    ]


@router.post(
    "/legal/{doc_type}",
    response_model=LegalVersionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(PermissionChecker("terminos", "edit"))],
)
async def create_legal_version(
    doc_type: LegalDocType,
    body: CreateLegalVersionRequest,
    admin_id: CurrentAdminId,
    session: DbSession,
) -> LegalVersionResponse:
    from app.modules.site_content.infrastructure.models import (
        LegalDocumentModel,
        LegalDocumentVersionModel,
    )

    doc_stmt = select(LegalDocumentModel).where(
        and_(
            LegalDocumentModel.organization_id == DEFAULT_ORG,
            LegalDocumentModel.document_type == doc_type,
        )
    )
    doc_result = await session.execute(doc_stmt)
    doc = doc_result.scalar_one_or_none()
    if doc is None:
        doc = LegalDocumentModel(organization_id=DEFAULT_ORG, document_type=doc_type)
        session.add(doc)
        await session.flush()
        await session.refresh(doc)

    max_stmt = select(func.max(LegalDocumentVersionModel.version_number)).where(
        LegalDocumentVersionModel.document_id == doc.id
    )
    max_ver = (await session.execute(max_stmt)).scalar() or 0

    if body.publish:
        from sqlalchemy import update

        await session.execute(
            update(LegalDocumentVersionModel)
            .where(LegalDocumentVersionModel.document_id == doc.id)
            .values(is_published=False)
        )

    version = LegalDocumentVersionModel(
        document_id=doc.id,
        content=sanitize_html(body.content),
        version_number=max_ver + 1,
        is_published=body.publish,
        published_at=datetime.now(UTC) if body.publish else None,
        created_by=admin_id,
    )
    session.add(version)
    await session.flush()
    await session.refresh(version)
    return LegalVersionResponse(
        id=version.id,
        version_number=version.version_number,
        content=version.content,
        is_published=version.is_published,
        published_at=version.published_at.isoformat() if version.published_at else None,
        created_at=version.created_at.isoformat(),
    )


# ============================================================
# SITE SETTINGS
# ============================================================


@router.get(
    "/settings",
    response_model=list[SettingResponse],
    dependencies=[Depends(PermissionChecker("configuracion", "view"))],
)
async def list_settings(session: DbSession) -> list[SettingResponse]:
    from app.modules.site_content.infrastructure.models import SiteSettingModel

    stmt = select(SiteSettingModel).where(SiteSettingModel.organization_id == DEFAULT_ORG)
    result = await session.execute(stmt)
    return [SettingResponse(key=m.key, value=m.value) for m in result.scalars().all()]


@router.put(
    "/settings",
    response_model=list[SettingResponse],
    dependencies=[Depends(PermissionChecker("configuracion", "edit"))],
)
async def update_settings(
    body: UpdateSettingsRequest, admin_id: CurrentAdminId, session: DbSession
) -> list[SettingResponse]:
    from app.modules.site_content.infrastructure.models import SiteSettingModel

    for key, value in body.settings.items():
        stmt = select(SiteSettingModel).where(
            and_(SiteSettingModel.organization_id == DEFAULT_ORG, SiteSettingModel.key == key)
        )
        result = await session.execute(stmt)
        model = result.scalar_one_or_none()
        if model:
            model.value = value
            model.updated_by = admin_id
        else:
            session.add(
                SiteSettingModel(
                    organization_id=DEFAULT_ORG, key=key, value=value, updated_by=admin_id
                )
            )
    await session.flush()
    all_stmt = select(SiteSettingModel).where(SiteSettingModel.organization_id == DEFAULT_ORG)
    all_result = await session.execute(all_stmt)
    return [SettingResponse(key=m.key, value=m.value) for m in all_result.scalars().all()]
