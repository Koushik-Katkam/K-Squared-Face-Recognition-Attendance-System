"""
K² FRS — Universal Demo Testing API Endpoints.
Provides ground-truth visualizer endpoints for branch-agnostic evaluation,
enforcing privacy sanitization and role-scoped permissions.
"""

from dataclasses import dataclass
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse

from app.api.dependencies import get_correlation_id, get_optional_current_user, require_roles
from app.core.config import settings
from app.core.errors import PermissionDeniedError
from app.domain.enums import UserRole
from app.domain.models.academic import User
from app.schemas.common import ResponseEnvelope
from app.schemas.demo import (
    DemoAnalysisResponse,
    DemoEnrolledStudentSummary,
    DemoModelsResponse,
    DemoSelectModelRequest,
)
from app.services.demo_service import DemoService

router = APIRouter(prefix="/demo", tags=["Universal Demo Testing"])

DEMO_AUTHORIZED_ROLES = [
    UserRole.SUPER_ADMIN,
    UserRole.ADMIN,
    UserRole.SUB_ADMIN,
    UserRole.FACULTY,
]


@router.get("/models", response_model=ResponseEnvelope[DemoModelsResponse])
def get_available_demo_models(
    correlation_id: str = Depends(get_correlation_id),
):
    """
    Returns the register of available face recognition models (Option 1, Option 3, Fine-Tuned).
    Allows easy switching between models in mobile and web visualizers.
    """
    data = DemoService.get_models_info()
    return ResponseEnvelope(data=data, correlation_id=correlation_id)


@router.post("/models/select", response_model=ResponseEnvelope[DemoModelsResponse])
def select_active_demo_model(
    payload: DemoSelectModelRequest,
    _admin_user: User = Depends(require_roles([UserRole.ADMIN, UserRole.SUPER_ADMIN])),
    correlation_id: str = Depends(get_correlation_id),
):
    """
    Switches the system-wide active demo model (Option 1 ArcFace 512-D, Option 3 SFace 128-D, etc.).
    """
    try:
        data = DemoService.set_active_model(payload.model_id)
        return ResponseEnvelope(data=data, correlation_id=correlation_id)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        ) from e


def _authorize_demo_scope(
    current_user: Optional[User],
    department_code: Optional[str],
    disabled_detail: str = "Demo endpoints are disabled in this environment.",
    unauth_detail: str = "Authenticated institutional faculty or administrator required.",
) -> tuple[bool, Optional[str]]:
    is_authorized = bool(current_user and current_user.role in DEMO_AUTHORIZED_ROLES)
    if not settings.DEMO_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=disabled_detail,
        )
    if settings.ENVIRONMENT in ("production", "staging") and not is_authorized:
        raise PermissionDeniedError(unauth_detail)

    scoped_dept = department_code
    if current_user and current_user.role in (UserRole.ADMIN, UserRole.SUB_ADMIN, UserRole.FACULTY):
        if current_user.department:
            if scoped_dept and scoped_dept.strip().upper() not in (current_user.department.code.upper(), "ALL", ""):
                raise PermissionDeniedError(
                    f"Authorized solely for department {current_user.department.code}"
                )
            scoped_dept = current_user.department.code
    return is_authorized, scoped_dept


@router.get("/enrolled-students", response_model=ResponseEnvelope[List[DemoEnrolledStudentSummary]])
def list_demo_students(
    department_code: Optional[str] = None,
    academic_year: Optional[int] = None,
    cohort_mode: Optional[str] = None,
    model_id: Optional[str] = None,
    current_user: Optional[User] = Depends(get_optional_current_user),
    correlation_id: str = Depends(get_correlation_id),
):
    """
    Returns the enrolled students with registered face profiles, optionally filtered by department,
    academic year (Year 1-4), cohort mode ('standard', 'mixed', 'all'), and model option.
    Sanitizes private biometric portraits and roll numbers for unauthenticated callers (SEC-02).
    """
    is_authorized, department_code = _authorize_demo_scope(
        current_user,
        department_code,
        unauth_detail="Authenticated institutional faculty or administrator required in production.",
    )

    students = DemoService.list_enrolled_demo_students(
        department_code=department_code,
        academic_year=academic_year,
        cohort_mode=cohort_mode,
        is_authorized=is_authorized,
        model_id=model_id,
    )
    return ResponseEnvelope(data=students, correlation_id=correlation_id)


@dataclass
class _DemoAnalyzeParams:
    file: UploadFile
    match_threshold: float
    margin_threshold: float
    blur_threshold: float
    department_code: Optional[str]
    academic_year: Optional[int]
    cohort_mode: Optional[str]
    model_id: Optional[str]
    current_user: Optional[User]
    correlation_id: str


def _parse_demo_analyze_params(
    file: UploadFile = File(...),
    match_threshold: float = Form(0.363),
    margin_threshold: float = Form(0.10),
    blur_threshold: float = Form(25.0),
    department_code: Optional[str] = Form(None),
    academic_year: Optional[int] = Form(None),
    cohort_mode: Optional[str] = Form(None),
    model_id: Optional[str] = Form(None),
    current_user: Optional[User] = Depends(get_optional_current_user),
    correlation_id: str = Depends(get_correlation_id),
) -> _DemoAnalyzeParams:
    return _DemoAnalyzeParams(
        file=file,
        match_threshold=match_threshold,
        margin_threshold=margin_threshold,
        blur_threshold=blur_threshold,
        department_code=department_code,
        academic_year=academic_year,
        cohort_mode=cohort_mode,
        model_id=model_id,
        current_user=current_user,
        correlation_id=correlation_id,
    )


def _prepare_demo_analysis(
    params: _DemoAnalyzeParams,
    *,
    disabled_detail: str,
    unauth_detail: str = "Authenticated institutional faculty or administrator required.",
) -> tuple[bytes, bool, Optional[str]]:
    from app.services.ingress_service import read_upload_bounded

    file_bytes = read_upload_bounded(params.file.file)
    if not file_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Zero-byte image payload rejected.",
        )
    is_authorized, scoped_dept = _authorize_demo_scope(
        params.current_user,
        params.department_code,
        disabled_detail=disabled_detail,
        unauth_detail=unauth_detail,
    )
    return file_bytes, is_authorized, scoped_dept


@router.post("/analyze", response_model=ResponseEnvelope[DemoAnalysisResponse])
def analyze_demo_image(
    params: _DemoAnalyzeParams = Depends(_parse_demo_analyze_params),
):
    """
    Processes a group or individual classroom photograph for ground-truth inspection:
    - Normalizes EXIF orientation so pixel coordinates match visual displays.
    - Executes model pipeline according to selected model (Option 1 ArcFace 512-D, Option 3 SFace 128-D).
    - Applies resolution-adaptive cosine thresholding for distant/crowd faces.
    - Searches against enrolled student identities (optionally scoped to a department, year, or cohort mode).
    - Enforces bipartite mutual exclusivity to eliminate duplicate identity collisions.
    - Sanitizes reference photographs and full names for unauthenticated callers (SEC-02).
    """
    try:
        file_bytes, is_authorized, scoped_dept = _prepare_demo_analysis(
            params,
            disabled_detail="Demo inference is disabled in this environment.",
            unauth_detail="Authenticated institutional faculty or administrator required for production recognition.",
        )

        result = DemoService.analyze_demo_photo(
            image_bytes=file_bytes,
            match_threshold=params.match_threshold,
            margin_threshold=params.margin_threshold,
            blur_threshold=params.blur_threshold,
            department_code=scoped_dept,
            academic_year=params.academic_year,
            cohort_mode=params.cohort_mode,
            is_authorized=is_authorized,
            model_id=params.model_id,
        )
        return ResponseEnvelope(data=result, correlation_id=params.correlation_id)
    except ValueError as ve:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(ve),
        ) from ve
    except PermissionDeniedError:
        raise
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Face analysis pipeline failure: {exc}",
        ) from exc


@router.post("/analyze/stream")
async def analyze_demo_image_stream(
    params: _DemoAnalyzeParams = Depends(_parse_demo_analyze_params),
):
    """Streams real-time SSE progress and final face analysis payload without blocking UI modals."""
    file_bytes, is_authorized, scoped_dept = _prepare_demo_analysis(
        params,
        disabled_detail="Demo endpoints disabled.",
    )

    import asyncio

    async def stream_events():
        yield f"data: {json.dumps({'stage': 'detecting', 'message': 'Detecting faces...', 'correlation_id': params.correlation_id})}\n\n"
        try:
            result = await asyncio.to_thread(
                DemoService.analyze_demo_photo,
                image_bytes=file_bytes,
                match_threshold=params.match_threshold,
                margin_threshold=params.margin_threshold,
                blur_threshold=params.blur_threshold,
                department_code=scoped_dept,
                academic_year=params.academic_year,
                cohort_mode=params.cohort_mode,
                is_authorized=is_authorized,
                model_id=params.model_id,
            )
            payload = {"stage": "complete", "data": result.model_dump(mode="json"), "correlation_id": params.correlation_id}
            yield f"data: {json.dumps(payload)}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'stage': 'error', 'detail': str(exc), 'correlation_id': params.correlation_id})}\n\n"

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )
