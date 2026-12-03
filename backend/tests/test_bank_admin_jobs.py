"""Batch jobs added by the bank admin spec run through the FileOps runner and are safe to run twice."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.bankadmin import jobs
from app.core.db import write_session
from app.fileops import registry, service
from app.models.identity import Company

pytestmark = pytest.mark.asyncio

CODES = ["BJ-36", "BJ-37", "BJ-38", "BJ-47"]


async def test_jobs_are_catalogued_with_handlers():
    cat = registry.jobs()
    for c in CODES:
        assert c in cat and c in jobs.HANDLERS, c


async def test_each_job_runs_twice_through_the_runner_without_failing():
    for c in CODES:
        for _ in range(2):
            async with write_session() as s:
                run = await service.run_job(s, c, None, "test")
                assert run.status == "Completed", (c, run.error)


async def test_health_job_scores_every_active_company():
    async with write_session() as s:
        n = await s.scalar(select(__import__("sqlalchemy").func.count()).select_from(Company).where(Company.status == "active"))
        out = await jobs.bj_36(s)
    assert out["companies"] == n
