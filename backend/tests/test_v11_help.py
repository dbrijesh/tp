"""Phase 11: help, screen registry check, academy, release notes (HELP-*)."""
from __future__ import annotations

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def h(app_client):
    return await login(app_client, "northwind", "treasurer1")


@pytest.fixture(scope="module")
async def ed(app_client):
    return await login(app_client, None, "content1", staff=True)


async def test_every_screen_has_help_and_no_article_points_at_removed_screen(app_client, ed):
    """HELP-03 CI check: fails if a screen has no article or an article references a removed screen."""
    cov = (await app_client.get("/bo/help/articles", headers=ed)).json()["coverage"]
    assert cov["screens_without_help"] == [], cov
    assert cov["articles_with_unknown_screens"] == [], cov
    scr = (await app_client.get("/meta/screens")).json()["items"]
    assert len(scr) >= 120 and len({s["screen_id"] for s in scr}) == len(scr)


async def test_contextual_help_version_and_footer(app_client, h):
    v = (await app_client.get("/meta/version")).json()
    assert v["version"] == "6.17" and v["released"]
    c = (await app_client.get("/help/context?screen_id=pp-exceptions", headers=h)).json()
    assert c["items"] and c["version"] == "6.17" and c["tour"]["steps"]
    assert (await app_client.get("/help/context?screen_id=nope", headers=h)).status_code == 404
    rel = (await app_client.get("/help/releases", headers=h)).json()
    assert [r["version"] for r in rel["items"]][:1] == ["6.17"] and rel["items"][0]["new_features_json"]
    badges = (await app_client.get("/help/new-badges", headers=h)).json()["screens"]
    from datetime import date  # the badge lasts 30 days from the release date, so the expectation follows today's date
    from app.core.clock import clock
    fresh = (clock.today() - date(2026, 9, 22)).days <= 30
    assert ("report-builder" in badges) == fresh and "forecast" not in badges  # 6.17 is within 30 days only until late October; 6.16 never is


async def test_help_search_typo_tolerance_and_glossary(app_client, h):
    r = (await app_client.get("/help/search?q=positve pay", headers=h)).json()["items"]
    assert any("positive" in x["title"].lower() or "exception" in x["title"].lower() for x in r)
    r = (await app_client.get("/help/search?q=R01", headers=h)).json()["items"]
    assert any(x["kind"] == "glossary" and "R01" in x["title"] for x in r)
    r = (await app_client.get("/help/search?q=insuficient funds&kind=glossary", headers=h)).json()["items"]
    assert r and all(x["kind"] == "glossary" for x in r)
    r = (await app_client.get("/help/search?q=CCD", headers=h)).json()["items"]
    assert any("CCD" in x["title"] for x in r)
    assert (await app_client.get("/help/search?q=x", headers=h)).status_code == 422
    assert (await app_client.get("/help/search?q=zzzzqqqq", headers=h)).json()["items"] == []


async def test_article_feedback_once_a_day_and_visible_to_editors(app_client, h, ed):
    a = (await app_client.get("/help/articles?kind=article", headers=h)).json()["items"][0]["slug"]
    r = await app_client.post(f"/help/articles/{a}/feedback", headers=h, json={"helpful": False, "comment": "Missing detail on cut-offs"})
    assert r.status_code == 200 and r.json()["feedback_down"] >= 1
    assert (await app_client.post(f"/help/articles/{a}/feedback", headers=h, json={"helpful": True})).status_code == 409
    d = (await app_client.get(f"/bo/help/articles/{a}", headers=ed)).json()
    assert any(f["comment"] == "Missing detail on cut-offs" for f in d["feedback"])
    assert (await app_client.get(f"/bo/help/articles/{a}", headers=h)).status_code == 403


async def test_editor_publish_rules_and_versions(app_client, ed, h):
    r = await app_client.post("/bo/help/articles", headers=ed, json={"slug": "custom-cutoffs", "title": "Cut-offs explained", "body_md": "Cut-offs are daily deadlines for each rail.", "screen_ids": ["payment-new"]})
    assert r.status_code == 200 and r.json()["status"] == "draft"
    assert "custom-cutoffs" not in [a["slug"] for a in (await app_client.get("/help/articles", headers=h)).json()["items"]]
    assert (await app_client.post("/bo/help/articles", headers=ed, json={"slug": "custom-cutoffs", "title": "Dup dup", "body_md": "xxxxxxxxxxxx"})).status_code == 409
    assert (await app_client.post("/bo/help/articles", headers=ed, json={"slug": "bad-screen", "title": "Bad screen", "body_md": "xxxxxxxxxxxx", "screen_ids": ["removed-screen"]})).status_code == 422
    assert (await app_client.post("/bo/help/articles/custom-cutoffs/publish", headers=ed)).json()["status"] == "published"
    ctx = (await app_client.get("/help/context?screen_id=payment-new", headers=h)).json()["items"]
    assert "custom-cutoffs" in [a["slug"] for a in ctx]
    # an article for a future version is not shown yet
    assert (await app_client.put("/bo/help/articles/custom-cutoffs", headers=ed, json={"slug": "custom-cutoffs", "title": "Cut-offs explained", "body_md": "Cut-offs are daily deadlines for each rail.", "screen_ids": ["payment-new"], "version_from": "6.18"})).status_code == 200
    assert "custom-cutoffs" not in [a["slug"] for a in (await app_client.get("/help/context?screen_id=payment-new", headers=h)).json()["items"]]
    # unpublishing the only article of a screen is refused
    only = (await app_client.get("/help/context?screen_id=bulletins", headers=h)).json()["items"][0]["slug"]
    assert (await app_client.post(f"/bo/help/articles/{only}/publish?publish=false", headers=ed)).status_code == 422
    rn = await app_client.post("/bo/help/releases", headers=ed, json={"version": "6.18", "date": "2026-10-20", "body_md": "Next release", "new_features": [{"screen_id": "payment-new", "title": "x"}]})
    assert rn.status_code == 200
    assert (await app_client.post("/bo/help/releases", headers=ed, json={"version": "6.18", "date": "2026-10-20", "body_md": "again"})).status_code == 409


async def test_academy_progress_quiz_and_certificate(app_client, h):
    cs = (await app_client.get("/academy/courses", headers=h)).json()["items"]
    assert len(cs) == 7 and sum(c["lessons"] for c in cs) == 35
    c = next(x for x in cs if x["slug"] == "reporting")
    d = (await app_client.get("/academy/courses/reporting", headers=h)).json()
    assert len(d["lessons"]) == 5 and d["certificate"] is None
    q = (await app_client.get("/academy/courses/reporting/quiz", headers=h)).json()
    assert len(q["questions"]) == 5 and "answer" not in q["questions"][0]
    assert (await app_client.post("/academy/courses/reporting/quiz", headers=h, json={"answers": [0]})).status_code == 422
    # wrong answers fail
    bad = (await app_client.post("/academy/courses/reporting/quiz", headers=h, json={"answers": [3, 3, 3, 3, 3]})).json()
    assert bad["passed"] is False and bad["wrong"]
    # right answers but lessons incomplete: pass without certificate
    from app.core.db import write_session
    from app.models.comms import Course, Quiz
    from sqlalchemy import select

    async with write_session() as s:
        cid = await s.scalar(select(Course.id).where(Course.slug == "reporting"))
        answers = [x["answer"] for x in (await s.scalar(select(Quiz).where(Quiz.course_id == cid))).questions_json]
    ok = (await app_client.post("/academy/courses/reporting/quiz", headers=h, json={"answers": answers})).json()
    assert ok["passed"] and "certificate" not in ok and "lesson" in ok["note"]
    for l in d["lessons"]:
        assert (await app_client.post(f"/academy/lessons/{l['id']}/progress", headers=h, json={"position_sec": 30, "completed": True})).json()["completed"]
    full = (await app_client.post("/academy/courses/reporting/quiz", headers=h, json={"answers": answers})).json()
    assert full["certificate"]["serial"].startswith("CERT-")
    again = (await app_client.post("/academy/courses/reporting/quiz", headers=h, json={"answers": answers})).json()
    assert again["certificate"]["serial"] == full["certificate"]["serial"]  # one certificate per course
    pdf = await app_client.get(f"/academy/certificates/{full['certificate']['id']}/pdf", headers=h)
    assert pdf.content.startswith(b"%PDF")
    other = await login(app_client, "northwind", "treasurer2")
    assert (await app_client.get(f"/academy/certificates/{full['certificate']['id']}/pdf", headers=other)).status_code == 404
    done = next(x for x in (await app_client.get("/academy/courses", headers=h)).json()["items"] if x["slug"] == "reporting")
    assert done["percent"] == 100 and done["certified"] and c["percent"] == 0
    assert len((await app_client.get("/academy/certificates", headers=h)).json()["items"]) == 1
    les = (await app_client.get(f"/academy/lessons/{d['lessons'][1]['id']}", headers=h)).json()
    assert les["kind"] in ("walkthrough", "video", "article") and les["completed"]
