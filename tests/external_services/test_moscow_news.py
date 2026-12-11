import os
from pathlib import Path

import httpx
import pytest

from backend.storage.database import Database
from backend.external_services.moscow_news import FEEDS, NewsService, is_moscow_peaceful, load_sample, news_card, parse_feed

FIX = Path(__file__).parent / "fixtures"
MOS = (FIX / "mos.xml").read_text(encoding="utf-8")
M24 = (FIX / "m24.xml").read_text(encoding="utf-8")


def client(ok=True):
    def handler(req):
        if not ok:
            raise httpx.ConnectError("offline")
        return httpx.Response(200, text=MOS if "mos.ru" in str(req.url) else M24)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_parse_both_feeds():
    mos = parse_feed(MOS, "mos.ru")
    m24 = parse_feed(M24, "m24.ru")
    assert len(mos) == 2 and len(m24) == 7          # пустой заголовок пропущен
    for it in mos + m24:
        assert it["title"] and it["link"].startswith("https://") and it["source"] and it["published_at"]
    assert mos[1]["summary"] == "Катки и горки открылись."
    assert m24[0]["category"] == "город" and m24[0]["guid"] == "1"


def test_filter_keeps_moscow_peaceful_only():
    kept = [i["title"] for i in parse_feed(M24, "m24.ru") if is_moscow_peaceful(i)]
    assert kept == ["Выставка детских рисунков открылась в московском океанариуме",
                    "Москвичей предупредили о гололедице на дорогах"]
    assert all(is_moscow_peaceful(i) for i in parse_feed(MOS, "mos.ru"))


def test_refresh_caches_and_respects_interval(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    ns = NewsService(db, refresh_minutes=45, http=client())
    assert ns.refresh() == 4
    assert ns.refresh() == 0                         # ещё рано
    assert ns.refresh(force=True) == 0               # дубликатов нет
    assert len(db.latest_news(50)) == 4 and ns.status() == "ok"


def test_offline_uses_cache_then_sample(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    ns = NewsService(db, http=client(ok=False))
    ns.refresh(force=True)
    av = ns.available()
    assert av and all(r["is_sample"] for r in av)
    assert ns.status() == "новости не грузятся"
    NewsService(db, http=client()).refresh(force=True)
    ns.refresh(force=True)                           # снова офлайн: остаётся кэш
    assert not any(r["is_sample"] for r in ns.available())


def test_available_skips_discussed_and_card(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    ns = NewsService(db, http=client())
    ns.refresh(force=True)
    vid = db.create_viewer("a")
    first = ns.available(vid)[0]
    db.add_message(vid, "tikhon", "о новости", news_id=first["id"])
    assert first["id"] not in [r["id"] for r in ns.available(vid)]
    card = news_card(first)
    assert card["link"] == first["link"] and card["source"] and card["title"]


def test_sample_file_valid():
    for it in load_sample():
        assert it["guid"] and it["title"] and it["link"].startswith("https://")


@pytest.mark.skipif(not os.environ.get("LIVE_NEWS"), reason="живой запрос: LIVE_NEWS=1")
def test_live_feeds(tmp_path):
    for source, url in FEEDS.items():
        r = httpx.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20, follow_redirects=True)
        items = parse_feed(r.text, source)
        assert items, source


def test_filter_regex_details():
    def m24(title, cat="спорт"):
        return {"source": "m24.ru", "title": title, "summary": "", "category": cat, "link": "https://x"}
    assert is_moscow_peaceful(m24("Хоккеист вернулся в московский «Спартак»"))
    assert not is_moscow_peaceful(m24("Подорожали парковочные места в Казани", "общество"))
    assert not is_moscow_peaceful({"source": "mos.ru", "title": "Билет на выставку", "link": "https://www.mos.ru/afisha/event/1/"})


def test_retry_soon_after_total_failure(tmp_path, monkeypatch):
    import backend.external_services.moscow_news as news
    db = Database(str(tmp_path / "t.db"))
    ns = NewsService(db, refresh_minutes=45, http=client(ok=False))
    ns.refresh(force=True)
    t0 = __import__("time").time()
    monkeypatch.setattr(news.time, "time", lambda: t0 + 6 * 60)
    ns.http = client()
    assert ns.refresh() == 4
