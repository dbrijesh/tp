"""Academy, help, tours and release notes (HELP-01..07)."""
from __future__ import annotations

import re
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from rapidfuzz import fuzz
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import Ctx, authenticated, require, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.screens import SCREEN_IDS, SCREENS
from app.core.types import utcnow, uuid7
from app.models.comms import Certificate, Course, HelpArticle, HelpFeedback, Lesson, LessonProgress, Quiz, QuizAttempt, ReleaseNote

router = APIRouter(tags=["help"])


def vkey(v: str | None) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or "0")) or (0,)


def current_for(a: HelpArticle, ver: str) -> bool:
    return vkey(a.version_from) <= vkey(ver) and (a.version_to is None or vkey(a.version_to) >= vkey(ver))


@router.get("/meta/version")
async def version(db: AsyncSession = Depends(get_db, scope="function")):
    """HELP-04: the running release (build metadata) shown in the footer."""
    note = await db.scalar(select(ReleaseNote).where(ReleaseNote.version == settings.app_version))
    return {"version": settings.app_version, "build": settings.build_id, "released": note.date if note else None}


@router.get("/meta/screens")
async def screens():
    """The screen registry the frontend routes are checked against (HELP-03)."""
    return {"items": [{"screen_id": s[0], "title": s[1], "path": s[2], "area": s[3]} for s in SCREENS]}


# ---------------------------------------------------------------- help centre
@router.get("/help/context")
async def context(screen_id: str, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """The contextual help panel: articles tagged with this screenId and valid for the running version."""
    if screen_id not in SCREEN_IDS:
        raise AppError("NOT_FOUND", "Unknown screen.")
    rows = (await db.scalars(select(HelpArticle).where(HelpArticle.status == "published", HelpArticle.kind == "article").order_by(HelpArticle.title))).all()
    items = [a for a in rows if screen_id in (a.screen_ids or []) and current_for(a, settings.app_version)]
    return {"screen_id": screen_id, "version": settings.app_version, "items": [{"slug": a.slug, "title": a.title, "body_md": a.body_md, "feedback_up": a.feedback_up, "feedback_down": a.feedback_down} for a in items],
            "tour": TOURS.get(screen_id)}


@router.get("/help/search")
async def search(q: str = Query(min_length=2, max_length=100), kind: str | None = None, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """HELP-05: typo-tolerant search across articles, FAQs and the glossary (BAI codes, SEC codes, ISO reason codes, return codes)."""
    stmt = select(HelpArticle).where(HelpArticle.status == "published")
    if kind:
        stmt = stmt.where(HelpArticle.kind == kind)
    rows = [a for a in (await db.scalars(stmt)).all() if current_for(a, settings.app_version)]
    ql = q.lower().strip()
    scored = []
    for a in rows:
        title = a.title.lower()
        s = 0.0
        if ql == a.slug.split("-")[-1] or ql == title:
            s = 100
        else:
            s = max(fuzz.partial_ratio(ql, title) * 1.0, fuzz.token_set_ratio(ql, title) * 1.0)
            words = re.findall(r"[a-z0-9]+", a.body_md.lower())
            body = max((fuzz.ratio(w, t) for t in ql.split() for w in set(words) if abs(len(w) - len(t)) <= 2), default=0)
            s = max(s, body * 0.85)
            if ql in a.body_md.lower() or ql in title:
                s = max(s, 92)
        if s >= 72:
            scored.append((s, a))
    scored.sort(key=lambda x: (-x[0], x[1].title))
    out = []
    for s, a in scored[:25]:
        i = a.body_md.lower().find(ql.split()[0])
        snip = a.body_md[max(i - 40, 0):i + 140].replace("\n", " ") if i >= 0 else a.body_md[:160].replace("\n", " ")
        out.append({"slug": a.slug, "title": a.title, "kind": a.kind, "snippet": snip, "score": round(s)})
    return {"query": q, "items": out}


@router.get("/help/articles")
async def articles(kind: str | None = None, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(HelpArticle).where(HelpArticle.status == "published")
    if kind:
        stmt = stmt.where(HelpArticle.kind == kind)
    rows = [a for a in (await db.scalars(stmt.order_by(HelpArticle.title))).all() if current_for(a, settings.app_version)]
    return {"items": [{"slug": a.slug, "title": a.title, "kind": a.kind, "screen_ids": a.screen_ids} for a in rows]}


@router.get("/help/articles/{slug}")
async def article(slug: str, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    a = await db.scalar(select(HelpArticle).where(HelpArticle.slug == slug, HelpArticle.status == "published"))
    if a is None:
        raise AppError("NOT_FOUND", "Article not found.")
    return {**to_dict(a, exclude={"created_by"}), "current": current_for(a, settings.app_version)}


class FeedbackIn(BaseModel):
    helpful: bool
    comment: str | None = Field(default=None, max_length=400)


@router.post("/help/articles/{slug}/feedback")
async def feedback(slug: str, body: FeedbackIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """HELP-06: helpful / not helpful with an optional comment, visible to Back Office content editors."""
    a = await db.scalar(select(HelpArticle).where(HelpArticle.slug == slug))
    if a is None:
        raise AppError("NOT_FOUND", "Article not found.")
    if await db.scalar(select(HelpFeedback.id).where(HelpFeedback.article_id == a.id, HelpFeedback.user_id == ctx.user_id, HelpFeedback.created_at > utcnow() - timedelta(days=1))):
        raise AppError("ALREADY_ACTIONED", "You already gave feedback on this article today.")
    db.add(HelpFeedback(id=uuid7(), article_id=a.id, user_id=ctx.user_id, helpful=body.helpful, comment=body.comment))
    if body.helpful:
        a.feedback_up += 1
    else:
        a.feedback_down += 1
    return {"feedback_up": a.feedback_up, "feedback_down": a.feedback_down}


# ---------------------------------------------------------------- release notes (HELP-04)
@router.get("/help/releases")
async def releases(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ReleaseNote).order_by(ReleaseNote.date.desc()))).all()
    return {"current": settings.app_version, "items": [to_dict(r, exclude={"created_by"}) for r in rows]}


@router.get("/help/new-badges")
async def new_badges(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """Screens changed in the last 30 days get a New badge."""
    since = (clock.today() - timedelta(days=30)).isoformat()
    rows = (await db.scalars(select(ReleaseNote).where(ReleaseNote.date >= since))).all()
    out: dict[str, str] = {}
    for r in rows:
        for f in r.new_features_json or []:
            out.setdefault(f["screen_id"], f["title"])
    return {"screens": out}


# ---------------------------------------------------------------- tours (HELP-02)
TOURS: dict[str, dict] = {
    "dashboard": {"id": "tour-dashboard", "steps": [{"target": "dashboard-tabs", "title": "Your dashboards", "body": "Switch between named dashboards here."}, {"target": "dashboard-edit", "title": "Make it yours", "body": "Edit to add, move or resize widgets."},
                                                      {"target": "alerts-bell", "title": "Alerts", "body": "Critical alerts show here first."}]},
    "payment-new": {"id": "tour-payment-new", "steps": [{"target": "payment-type", "title": "Choose the payment type", "body": "The type decides which fields you see."}, {"target": "payee-select", "title": "Pick a payee", "body": "Bank details are checked as you go."},
                                                         {"target": "submit-button", "title": "Submit", "body": "Approval may be required before it is sent."}]},
    "pp-exceptions": {"id": "tour-pp-exceptions", "steps": [{"target": "cutoff-clock", "title": "Decision cut-off", "body": "Decide before this time or the default applies."}, {"target": "exception-image", "title": "Check the image", "body": "Compare it with your issue register."},
                                                           {"target": "bulk-decide", "title": "Decide in bulk", "body": "Select several and pay or return them together."}]},
    "accounts": {"id": "tour-accounts", "steps": [{"target": "account-filters", "title": "Filters", "body": "Narrow by type, bank, currency or balance."}, {"target": "column-picker", "title": "Columns", "body": "Choose the balances you care about."}]},
}


@router.get("/help/tours")
async def tours(ctx: Ctx = Depends(authenticated())):
    return {"items": TOURS}


# ---------------------------------------------------------------- academy (HELP-01)
def _lesson(l: Lesson, prog: LessonProgress | None) -> dict:
    return to_dict(l, exclude={"created_by", "body_md"}) | {"completed": bool(prog and prog.completed_at), "position_sec": prog.position_sec if prog else 0}


@router.get("/academy/courses")
async def courses(ctx: Ctx = Depends(require("academy.view")), db: AsyncSession = Depends(get_db, scope="function")):
    cs = (await db.scalars(select(Course).order_by(Course.sort))).all()
    lessons = (await db.scalars(select(Lesson))).all()
    prog = {p.lesson_id for p in (await db.scalars(select(LessonProgress).where(LessonProgress.user_id == ctx.user_id, LessonProgress.completed_at.is_not(None)))).all()}
    certs = {c.course_id for c in (await db.scalars(select(Certificate).where(Certificate.user_id == ctx.user_id))).all()}
    roles = {r.name for r in await _my_roles(db, ctx)}
    out = []
    for c in cs:
        ls = [l for l in lessons if l.course_id == c.id]
        done = sum(1 for l in ls if l.id in prog)
        out.append({"slug": c.slug, "title": c.title, "description": c.description, "audience_role": c.audience_role, "recommended": c.audience_role == "all" or c.audience_role in roles, "lessons": len(ls),
                    "completed": done, "percent": round(100 * done / len(ls)) if ls else 0, "minutes": sum(l.duration_min for l in ls), "certified": c.id in certs})
    return {"items": out}


async def _my_roles(db: AsyncSession, ctx: Ctx):  # noqa: ANN202
    from app.models.entitlements import Role, UserRole

    return (await db.scalars(select(Role).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == ctx.user_id))).all()


async def _course(db: AsyncSession, slug: str) -> Course:
    c = await db.scalar(select(Course).where(Course.slug == slug))
    if c is None:
        raise AppError("NOT_FOUND", "Course not found.")
    return c


@router.get("/academy/courses/{slug}")
async def course(slug: str, ctx: Ctx = Depends(require("academy.view")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await _course(db, slug)
    ls = (await db.scalars(select(Lesson).where(Lesson.course_id == c.id).order_by(Lesson.sort))).all()
    prog = {p.lesson_id: p for p in (await db.scalars(select(LessonProgress).where(LessonProgress.user_id == ctx.user_id))).all()}
    quiz = await db.scalar(select(Quiz).where(Quiz.course_id == c.id))
    best = await db.scalar(select(func.max(QuizAttempt.score)).where(QuizAttempt.quiz_id == quiz.id, QuizAttempt.user_id == ctx.user_id)) if quiz else None
    cert = await db.scalar(select(Certificate).where(Certificate.course_id == c.id, Certificate.user_id == ctx.user_id))
    return {"slug": c.slug, "title": c.title, "description": c.description, "pass_mark": c.pass_mark, "lessons": [_lesson(l, prog.get(l.id)) for l in ls], "has_quiz": quiz is not None, "best_score": best,
            "certificate": {"serial": cert.serial, "id": cert.id} if cert else None}


@router.get("/academy/lessons/{lid}")
async def lesson(lid: str, ctx: Ctx = Depends(require("academy.view")), db: AsyncSession = Depends(get_db, scope="function")):
    l = await db.get(Lesson, lid)
    if l is None:
        raise AppError("NOT_FOUND", "Lesson not found.")
    p = await db.get(LessonProgress, (ctx.user_id, lid))
    return to_dict(l, exclude={"created_by"}) | {"completed": bool(p and p.completed_at), "position_sec": p.position_sec if p else 0, "tour": next((t for t in TOURS.values() if t["id"] == l.tour_id), None)}


class ProgressIn(BaseModel):
    position_sec: int = Field(default=0, ge=0, le=36000)
    completed: bool = False


@router.post("/academy/lessons/{lid}/progress")
async def progress(lid: str, body: ProgressIn, ctx: Ctx = Depends(require("academy.view")), db: AsyncSession = Depends(get_db, scope="function")):
    l = await db.get(Lesson, lid)
    if l is None:
        raise AppError("NOT_FOUND", "Lesson not found.")
    p = await db.get(LessonProgress, (ctx.user_id, lid))
    if p is None:
        p = LessonProgress(user_id=ctx.user_id, lesson_id=lid, position_sec=0)
        db.add(p)
    p.position_sec = body.position_sec
    if body.completed and not p.completed_at:
        p.completed_at = utcnow()
    return {"completed": p.completed_at is not None, "position_sec": p.position_sec}


@router.get("/academy/courses/{slug}/quiz")
async def get_quiz(slug: str, ctx: Ctx = Depends(require("academy.view")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await _course(db, slug)
    q = await db.scalar(select(Quiz).where(Quiz.course_id == c.id))
    if q is None:
        raise AppError("NOT_FOUND", "This course has no quiz.")
    return {"quiz_id": q.id, "pass_mark": c.pass_mark, "questions": [{"q": x["q"], "options": x["options"]} for x in q.questions_json]}


class QuizIn(BaseModel):
    answers: list[int]


@router.post("/academy/courses/{slug}/quiz")
async def submit_quiz(slug: str, body: QuizIn, ctx: Ctx = Depends(require("academy.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Scores the quiz. A certificate is issued when the pass mark is reached and every lesson is complete."""
    c = await _course(db, slug)
    q = await db.scalar(select(Quiz).where(Quiz.course_id == c.id))
    if q is None:
        raise AppError("NOT_FOUND", "This course has no quiz.")
    if len(body.answers) != len(q.questions_json):
        raise AppError("VALIDATION_ERROR", f"Answer all {len(q.questions_json)} questions.")
    right = [i for i, (a, x) in enumerate(zip(body.answers, q.questions_json, strict=True)) if a == x["answer"]]
    score = round(100 * len(right) / len(q.questions_json))
    passed = score >= c.pass_mark
    db.add(QuizAttempt(id=uuid7(), quiz_id=q.id, user_id=ctx.user_id, score=score, passed=passed, answers_json=body.answers))
    out: dict = {"score": score, "passed": passed, "pass_mark": c.pass_mark, "correct": len(right), "wrong": [{"index": i, "explanation": q.questions_json[i].get("explanation")} for i in range(len(body.answers)) if i not in right]}
    if passed:
        total = await db.scalar(select(func.count()).select_from(Lesson).where(Lesson.course_id == c.id))
        done = await db.scalar(select(func.count()).select_from(LessonProgress).join(Lesson, Lesson.id == LessonProgress.lesson_id).where(Lesson.course_id == c.id, LessonProgress.user_id == ctx.user_id, LessonProgress.completed_at.is_not(None)))
        if (done or 0) >= (total or 0):
            cert = await db.scalar(select(Certificate).where(Certificate.course_id == c.id, Certificate.user_id == ctx.user_id))
            if cert is None:
                n = (await db.scalar(select(func.count()).select_from(Certificate))) or 0
                cert = Certificate(id=uuid7(), course_id=c.id, user_id=ctx.user_id, serial=f"CERT-{clock.today().year}-{n + 1:05d}", score=score)
                db.add(cert)
                await audit(db, ctx, "academy.certificate", "certificate", cert.id, after={"course": c.slug, "score": score})
            out["certificate"] = {"serial": cert.serial, "id": cert.id}
        else:
            out["note"] = "You passed. Complete every lesson to receive your certificate."
    return out


@router.get("/academy/certificates/{cid}/pdf")
async def certificate_pdf(cid: str, ctx: Ctx = Depends(require("academy.view")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.formats.pdf import Doc

    cert = await db.get(Certificate, cid)
    if cert is None or cert.user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Certificate not found.")
    c = await db.get(Course, cert.course_id)
    doc = Doc("Certificate of completion", subtitle=cert.serial)
    doc.para(f"This certifies that {ctx.user.display_name} completed the course '{c.title}' with a score of {cert.score}%.")
    doc.kv([("Serial", cert.serial), ("Issued", cert.created_at.strftime("%Y-%m-%d")), ("Company", ctx.company.name if ctx.company else "")])
    return Response(doc.output_bytes(), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{cert.serial}.pdf"'})


@router.get("/academy/certificates")
async def my_certificates(ctx: Ctx = Depends(require("academy.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.execute(select(Certificate, Course.title).join(Course, Course.id == Certificate.course_id).where(Certificate.user_id == ctx.user_id))).all()
    return {"items": [{"id": c.id, "serial": c.serial, "course": t, "score": c.score, "issued": c.created_at.isoformat()} for c, t in rows]}


# ---------------------------------------------------------------- Back Office content editor (HELP-07)
class ArticleIn(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9\-]{2,98}$")
    title: str = Field(min_length=3, max_length=200)
    body_md: str = Field(min_length=10)
    screen_ids: list[str] = []
    version_from: str = Field(default_factory=lambda: settings.app_version, pattern=r"^\d+\.\d+$")
    version_to: str | None = Field(default=None, pattern=r"^\d+\.\d+$")
    kind: str = Field(default="article", pattern="^(article|faq|glossary)$")


def _check_screens(ids: list[str]) -> None:
    bad = [i for i in ids if i not in SCREEN_IDS]
    if bad:
        raise AppError("VALIDATION_ERROR", f"{bad[0]} is not a screen in the route registry.")


@router.get("/bo/help/articles")
async def bo_articles(status: str | None = None, q: str | None = None, ctx: Ctx = Depends(require_bo("bo.content.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(HelpArticle)
    if status:
        stmt = stmt.where(HelpArticle.status == status)
    if q:
        stmt = stmt.where(or_(HelpArticle.title.ilike(f"%{q}%"), HelpArticle.slug.ilike(f"%{q}%")))
    rows = (await db.scalars(stmt.order_by(HelpArticle.title).limit(500))).all()
    return {"items": [to_dict(a, exclude={"body_md"}) for a in rows], "coverage": await coverage(db)}


async def coverage(db: AsyncSession) -> dict:
    """The CI check as data: screens without a published article, and articles pointing at removed screens."""
    arts = (await db.scalars(select(HelpArticle).where(HelpArticle.status == "published", HelpArticle.kind == "article"))).all()
    covered = {s for a in arts if current_for(a, settings.app_version) for s in (a.screen_ids or [])}
    allids = {s for a in (await db.scalars(select(HelpArticle))).all() for s in (a.screen_ids or [])}
    return {"screens_without_help": sorted(set(SCREEN_IDS) - covered), "articles_with_unknown_screens": sorted(allids - set(SCREEN_IDS))}


@router.get("/bo/help/articles/{slug}")
async def bo_article(slug: str, ctx: Ctx = Depends(require_bo("bo.content.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    a = await db.scalar(select(HelpArticle).where(HelpArticle.slug == slug))
    if a is None:
        raise AppError("NOT_FOUND", "Article not found.")
    fb = (await db.scalars(select(HelpFeedback).where(HelpFeedback.article_id == a.id).order_by(HelpFeedback.created_at.desc()).limit(50))).all()
    return {**to_dict(a), "feedback": [{"helpful": f.helpful, "comment": f.comment, "at": f.created_at.isoformat()} for f in fb]}


@router.post("/bo/help/articles")
async def bo_create(body: ArticleIn, ctx: Ctx = Depends(require_bo("bo.content.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    _check_screens(body.screen_ids)
    if await db.scalar(select(HelpArticle.id).where(HelpArticle.slug == body.slug)):
        raise AppError("CONFLICT", "An article with that slug exists.")
    a = HelpArticle(id=uuid7(), slug=body.slug, title=body.title, body_md=body.body_md, screen_ids=body.screen_ids, version_from=body.version_from, version_to=body.version_to, status="draft", kind=body.kind, created_by=ctx.user_id)
    db.add(a)
    await audit(db, ctx, "help.article_created", "help_article", a.id, after={"slug": a.slug})
    return to_dict(a)


@router.put("/bo/help/articles/{slug}")
async def bo_update(slug: str, body: ArticleIn, ctx: Ctx = Depends(require_bo("bo.content.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Editing a published article starts a new version: the old one ends at the previous release and the new one starts now."""
    _check_screens(body.screen_ids)
    a = await db.scalar(select(HelpArticle).where(HelpArticle.slug == slug))
    if a is None:
        raise AppError("NOT_FOUND", "Article not found.")
    a.title, a.body_md, a.screen_ids, a.kind, a.version_to = body.title, body.body_md, body.screen_ids, body.kind, body.version_to
    a.version_from = body.version_from
    await audit(db, ctx, "help.article_updated", "help_article", a.id, after={"slug": slug})
    return to_dict(a)


@router.post("/bo/help/articles/{slug}/publish")
async def bo_publish(slug: str, publish: bool = True, ctx: Ctx = Depends(require_bo("bo.content.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    a = await db.scalar(select(HelpArticle).where(HelpArticle.slug == slug))
    if a is None:
        raise AppError("NOT_FOUND", "Article not found.")
    if not publish:
        cov = await coverage(db)
        only = [s for s in (a.screen_ids or []) if s in cov["screens_without_help"] or await _only_article(db, a, s)]
        if only and a.kind == "article":
            raise AppError("VALIDATION_ERROR", f"Unpublishing would leave {only[0]} without a help article. Publish a replacement first.")
    a.status = "published" if publish else "draft"
    await audit(db, ctx, "help.article_published" if publish else "help.article_unpublished", "help_article", a.id)
    return to_dict(a)


async def _only_article(db: AsyncSession, a: HelpArticle, screen: str) -> bool:
    others = (await db.scalars(select(HelpArticle).where(HelpArticle.status == "published", HelpArticle.kind == "article", HelpArticle.id != a.id))).all()
    return not any(screen in (o.screen_ids or []) and current_for(o, settings.app_version) for o in others)


class ReleaseIn(BaseModel):
    version: str = Field(pattern=r"^\d+\.\d+$")
    date: str
    body_md: str = Field(min_length=5)
    new_features: list[dict] = []


@router.post("/bo/help/releases")
async def bo_release(body: ReleaseIn, ctx: Ctx = Depends(require_bo("bo.content.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    _check_screens([f.get("screen_id", "") for f in body.new_features])
    try:
        date.fromisoformat(body.date)
    except ValueError:
        raise AppError("VALIDATION_ERROR", "Use a date like 2026-10-02.") from None
    if await db.scalar(select(ReleaseNote.id).where(ReleaseNote.version == body.version)):
        raise AppError("CONFLICT", "That version already has release notes.")
    r = ReleaseNote(id=uuid7(), version=body.version, date=body.date, body_md=body.body_md, new_features_json=body.new_features, created_by=ctx.user_id)
    db.add(r)
    return to_dict(r)


_ = SCREENS
