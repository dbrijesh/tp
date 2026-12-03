"""Simulated CRM (Salesforce-like) behind a CrmConnector interface (MSG-03, SPEC 10)."""
from __future__ import annotations

from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.types import uuid7
from app.models.comms import CrmCase

TOPIC_QUEUE = {"payments": "Payments Support", "positive_pay": "Fraud & Positive Pay", "account_services": "Account Services", "technical_support": "Technical Support",
               "fraud": "Fraud & Positive Pay", "billing": "Billing", "loans": "Credit Services", "other": "Relationship Management"}
STATUSES = ["new", "assigned", "in_progress", "waiting_on_client", "resolved", "closed"]


class CrmConnector(Protocol):
    async def create_case(self, s: AsyncSession, company_id: str, topic: str, subject: str, source_type: str, source_id: str | None, priority: str = "normal") -> CrmCase: ...
    async def update_status(self, s: AsyncSession, case_number: str, status: str) -> None: ...


class SimulatedCrm:
    async def create_case(self, s: AsyncSession, company_id: str, topic: str, subject: str, source_type: str, source_id: str | None, priority: str = "normal") -> CrmCase:
        n = (await s.scalar(select(func.count()).select_from(CrmCase))) or 0
        c = CrmCase(id=uuid7(), case_number=f"CS-{2026}-{n + 1:06d}", company_id=company_id, queue=TOPIC_QUEUE.get(topic, "Relationship Management"), subject=subject,
                    status="new", priority=priority, source_type=source_type, source_id=source_id)
        s.add(c)
        return c

    async def update_status(self, s: AsyncSession, case_number: str, status: str) -> None:
        c = await s.scalar(select(CrmCase).where(CrmCase.case_number == case_number))
        if c:
            c.status = status


class SalesforceCrm:
    """Stub of the real connector. Field mapping (documentation only; nothing is called):

    eTreasury                    ->  Salesforce Case
    --------------------------------------------------------------
    CrmCase.case_number          ->  CaseNumber
    CrmCase.subject              ->  Subject
    message body (first message) ->  Description
    CrmCase.queue                ->  OwnerId (Queue lookup by DeveloperName)
    CrmCase.priority             ->  Priority (Low|Medium|High)
    CrmCase.status               ->  Status (New|Working|Escalated|Waiting on Customer|Closed)
    company.short_code           ->  Account.External_Id__c
    user.login_id                ->  Contact.External_Id__c
    CrmCase.source_type/id       ->  Origin / Related_Object__c
    Status sync back: Salesforce Platform Event 'Case_Status__e' -> POST /api/v1/bo/crm/webhook
    """

    async def create_case(self, s: AsyncSession, company_id: str, topic: str, subject: str, source_type: str, source_id: str | None, priority: str = "normal") -> CrmCase:
        raise NotImplementedError("Salesforce connector is a stub in the prototype")

    async def update_status(self, s: AsyncSession, case_number: str, status: str) -> None:
        raise NotImplementedError


crm: CrmConnector = SimulatedCrm()
