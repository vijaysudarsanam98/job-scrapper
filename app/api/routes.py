import secrets

from fastapi import APIRouter, Header, HTTPException, Query, status

from app.config.settings import get_settings
from app.services.pipeline import GreenhousePipeline, JobDiscoveryPipeline, PipelineRunResult

router = APIRouter()


@router.get("/health", tags=["operations"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.post(
    "/api/v1/runs/greenhouse",
    response_model=PipelineRunResult,
    tags=["runs"],
)
async def run_greenhouse(
    send_email: bool = Query(default=False),
    x_api_key: str | None = Header(default=None),
) -> PipelineRunResult:
    settings = get_settings()
    if settings.api_key and (
        x_api_key is None or not secrets.compare_digest(x_api_key, settings.api_key)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key",
        )

    try:
        return await GreenhousePipeline(settings).run(send_email=send_email)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.post(
    "/api/v1/runs/all",
    response_model=PipelineRunResult,
    tags=["runs"],
)
async def run_all_sources(
    send_email: bool = Query(default=False),
    x_api_key: str | None = Header(default=None),
) -> PipelineRunResult:
    settings = get_settings()
    if settings.api_key and (
        x_api_key is None or not secrets.compare_digest(x_api_key, settings.api_key)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key",
        )

    try:
        return await JobDiscoveryPipeline(settings).run(send_email=send_email)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
