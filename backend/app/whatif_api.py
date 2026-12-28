"""HTTP routes for the background 'Nếu mà' what-if job runner."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.auth import client_ip, optional_user
from app.billing import ProjectQuota, check_ai
from app.services.whatif import sol
from app.services.whatif.jobs import (
    WhatIfJob,
    WhatIfJobRequest,
    WhatIfStatus,
    cancel_job,
    get_job,
    submit_job,
)

router = APIRouter(prefix="/api/whatif", tags=["whatif"])


@router.get("/status", response_model=WhatIfStatus)
def whatif_status(user=Depends(optional_user)):
    return WhatIfStatus(
        llm=sol.sol_client() is not None,
        left_today=sol.remaining_runs_today(),
        signed_in=user is not None,
    )


@router.post("/jobs", response_model=WhatIfJob, status_code=202)
def create_whatif_job(body: WhatIfJobRequest, request: Request, user=Depends(optional_user)):
    quota = ProjectQuota(request, user, body.request.config)
    quota.check()
    if user is not None and body.use_llm:
        check_ai(user)
    owner = f"u:{user['id']}" if user is not None else f"ip:{client_ip(request)}"
    return submit_job(owner, user, body, quota)


@router.get("/jobs/{job_id}", response_model=WhatIfJob)
def read_whatif_job(job_id: str, user=Depends(optional_user)):
    return get_job(job_id, user)


@router.post("/jobs/{job_id}/cancel", response_model=WhatIfJob)
def cancel_whatif_job(job_id: str, user=Depends(optional_user)):
    return cancel_job(job_id, user)
