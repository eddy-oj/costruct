from __future__ import annotations

from sqlalchemy import select

from app.database import SessionLocal
from app.models import ProductAnalyticsEvent, User, SitePageView


async def test_public_analytics_accepts_only_fixed_identity_free_catalogue(client, auth):
    accepted = await client.post("/api/v1/analytics/events", json={
        "event_name": "page_view",
        "surface": "home",
        "consent_version": "2026-08-20",
    })
    assert accepted.status_code == 202, accepted.text
    assert accepted.json() == {"accepted": True}

    rejected = await client.post("/api/v1/analytics/events", json={
        "event_name": "page_view",
        "surface": "home",
        "consent_version": "2026-08-20",
        "url": "https://example.test/private?secret=value",
    })
    assert rejected.status_code == 422

    async with SessionLocal() as session:
        events = list(await session.scalars(select(ProductAnalyticsEvent)))
        assert len(events) == 1
        event = events[0]
        assert event.event_name == "page_view"
        assert event.surface == "home"
        assert set(event.__table__.columns.keys()) == {"id", "event_name", "surface", "created_at"}


async def test_platform_admin_sees_aggregate_analytics_only(client, auth):
    for event_name, surface in (("page_view", "home"), ("page_view", "home"), ("pricing_cta", "pricing")):
        response = await client.post("/api/v1/analytics/events", json={
            "event_name": event_name,
            "surface": surface,
            "consent_version": "2026-08-20",
        })
        assert response.status_code == 202

    denied = await client.get("/api/v1/admin/analytics/summary", headers=auth)
    assert denied.status_code == 403
    async with SessionLocal() as session:
        admin = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert admin
        admin.is_platform_admin = True
        await session.commit()

    summary = await client.get("/api/v1/admin/analytics/summary", headers=auth)
    assert summary.status_code == 200, summary.text
    assert summary.json() == {
        "days": 30,
        "total": 3,
        "events": [
            {"event_name": "page_view", "surface": "home", "count": 2},
            {"event_name": "pricing_cta", "surface": "pricing", "count": 1},
        ],
    }


BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
PHONE = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"}
CRAWLER = {"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"}


async def test_page_views_record_visitor_ip_browser_and_consent(client):
    arrival = await client.post("/api/v1/analytics/page-views", headers=BROWSER, json={
        "path": "/", "source": "www.Google.com", "entrance": True,
    })
    assert arrival.status_code == 202, arrival.text
    onward = await client.post("/api/v1/analytics/page-views", headers=PHONE, json={
        "path": "/pricing", "source": "linkedin.com", "entrance": False,
    })
    assert onward.status_code == 202
    junk = await client.post("/api/v1/analytics/page-views", headers=BROWSER, json={
        "path": "/", "source": "https://evil.test/path?email=a@b.c", "entrance": True,
    })
    assert junk.status_code == 202
    crawler = await client.post("/api/v1/analytics/page-views", headers=CRAWLER, json={"path": "/technical", "entrance": True})
    assert crawler.status_code == 202

    assert (await client.post("/api/v1/analytics/page-views", json={"path": "/projects/secret"})).status_code == 422
    assert (await client.post("/api/v1/analytics/page-views", json={"path": "/", "url": "https://x.test"})).status_code == 422

    async with SessionLocal() as session:
        views = list(await session.scalars(select(SitePageView).order_by(SitePageView.created_at)))
    assert set(SitePageView.__table__.columns.keys()) == {
        "id", "path", "source", "entrance", "device", "is_bot", "created_at",
        "ip_address", "user_agent", "consent", "user_id",
    }
    # Every view records the client address and browser; consent defaults to
    # "not chosen yet" and anonymous visitors have no account.
    assert {view.ip_address for view in views} == {"127.0.0.1"}
    assert views[0].user_agent == BROWSER["User-Agent"] and views[1].user_agent == PHONE["User-Agent"]
    assert {view.consent for view in views} == {"unset"}
    assert {view.user_id for view in views} == {None}
    assert [(view.path, view.source, view.entrance, view.device, view.is_bot) for view in views] == [
        ("/", "google.com", True, "desktop", False),
        # Only arrivals keep a source; onward navigation is internal.
        ("/pricing", None, False, "mobile", False),
        # Anything that is not a bare host or campaign tag is dropped.
        ("/", None, True, "desktop", False),
        ("/technical", None, True, "desktop", True),
    ]


async def test_platform_admin_sees_daily_visits_sources_and_signups(client, auth):
    for headers, payload in (
        (BROWSER, {"path": "/", "source": "google.com", "entrance": True}),
        (BROWSER, {"path": "/pricing", "entrance": False}),
        (PHONE, {"path": "/", "entrance": True}),
        (CRAWLER, {"path": "/", "entrance": True}),
    ):
        assert (await client.post("/api/v1/analytics/page-views", headers=headers, json=payload)).status_code == 202

    assert (await client.get("/api/v1/admin/analytics/visits", headers=auth)).status_code == 403
    async with SessionLocal() as session:
        admin = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert admin
        admin.is_platform_admin = True
        await session.commit()

    response = await client.get("/api/v1/admin/analytics/visits?days=7", headers=auth)
    assert response.status_code == 200, response.text
    summary = response.json()
    assert summary["days"] == 7
    assert len(summary["daily"]) == 7
    # The signed-in test user registered today.
    assert summary["totals"] == {"page_views": 3, "visits": 2, "signups": 1, "bot_page_views": 1, "unique_ips": 1}
    assert summary["consent"] == {"granted": 0, "declined": 0, "unset": 3, "unrecorded": 0}
    assert summary["daily"][-1] == {"date": summary["daily"][-1]["date"], "page_views": 3, "visits": 2, "signups": 1}
    assert summary["pages"] == [{"path": "/", "page_views": 2, "visits": 2}, {"path": "/pricing", "page_views": 1, "visits": 0}]
    # A null source is a direct arrival.
    assert sorted(summary["sources"], key=lambda row: row["source"] or "") == [
        {"source": None, "visits": 1},
        {"source": "google.com", "visits": 1},
    ]
    assert sorted(summary["devices"], key=lambda row: row["device"]) == [
        {"device": "desktop", "page_views": 2},
        {"device": "mobile", "page_views": 1},
    ]



async def test_admin_lists_recent_visitors_with_ip_consent_and_account(client, auth):
    assert (await client.post("/api/v1/analytics/page-views", headers=BROWSER, json={
        "path": "/", "entrance": True, "consent": "granted",
    })).status_code == 202
    assert (await client.post("/api/v1/analytics/page-views", headers=PHONE, json={
        "path": "/pricing", "consent": "declined",
    })).status_code == 202
    # A signed-in visitor on an app page is linked to their account; the
    # board route is normalised so no project or board ID is kept.
    assert (await client.post("/api/v1/analytics/page-views", headers={**BROWSER, **auth}, json={
        "path": "/projects/board",
    })).status_code == 202
    assert (await client.post("/api/v1/analytics/page-views", headers=CRAWLER, json={"path": "/"})).status_code == 202
    assert (await client.post("/api/v1/analytics/page-views", json={"path": "/", "consent": "maybe"})).status_code == 422

    assert (await client.get("/api/v1/admin/analytics/visitors", headers=auth)).status_code == 403
    async with SessionLocal() as session:
        admin = await session.scalar(select(User).where(User.email == "planner@example.com"))
        assert admin
        admin.is_platform_admin = True
        await session.commit()

    response = await client.get("/api/v1/admin/analytics/visitors", headers=auth)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 3 and body["unique_ips"] == 1
    newest = body["items"][0]
    assert newest["path"] == "/projects/board"
    assert newest["ip_address"] == "127.0.0.1"
    assert newest["consent"] == "unset"
    assert newest["user"] == {"email": "planner@example.com", "display_name": "Test Planner"}
    assert [item["consent"] for item in body["items"]] == ["unset", "declined", "granted"]
    assert body["items"][1]["user"] is None and body["items"][1]["device"] == "mobile"

    declined = (await client.get("/api/v1/admin/analytics/visitors?consent=declined", headers=auth)).json()
    assert [item["path"] for item in declined["items"]] == ["/pricing"]
    with_bots = (await client.get("/api/v1/admin/analytics/visitors?include_bots=true", headers=auth)).json()
    assert with_bots["total"] == 4 and with_bots["items"][0]["is_bot"] is True
    by_ip = (await client.get("/api/v1/admin/analytics/visitors?ip=127.0", headers=auth)).json()
    assert by_ip["total"] == 3
    assert (await client.get("/api/v1/admin/analytics/visitors?consent=maybe", headers=auth)).status_code == 422
