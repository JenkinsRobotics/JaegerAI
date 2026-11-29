from __future__ import annotations

from pathlib import Path

from jaeger_youtube.feed import FeedSource, FeedStore, parse_feed_xml, resolve_feed_url


def test_resolve_feed_url_variants():
    yt = resolve_feed_url("UC1234567890abcdefghij", fetch_html=False)
    assert yt["kind"] == "youtube"
    assert yt["feed_url"] == "https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890abcdefghij"

    sub = resolve_feed_url("https://example.substack.com", fetch_html=False)
    assert sub["kind"] == "newsletter"
    assert sub["feed_url"] == "https://example.substack.com/feed"

    red = resolve_feed_url("r/robotics", fetch_html=False)
    assert red["kind"] == "rss"
    assert red["feed_url"] == "https://www.reddit.com/r/robotics/.rss"


def test_parse_youtube_atom_and_shorts_filter():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
      <title>Demo Robotics</title>
      <entry>
        <yt:videoId>abc12345678</yt:videoId>
        <title>Building an Autonomous Rover</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=abc12345678"/>
        <author><name>Demo Robotics</name></author>
        <published>2026-11-28T12:00:00+00:00</published>
        <media:group>
          <media:thumbnail url="https://i.ytimg.com/vi/abc12345678/hqdefault.jpg"/>
          <media:description>Full build walkthrough.</media:description>
        </media:group>
      </entry>
      <entry>
        <yt:videoId>short999999</yt:videoId>
        <title>Quick Short</title>
        <link rel="alternate" href="https://www.youtube.com/shorts/short999999"/>
        <published>2026-11-29T12:00:00+00:00</published>
      </entry>
    </feed>"""
    src = FeedSource(
        source_id="src_1",
        kind="youtube",
        title="Demo",
        url="https://www.youtube.com/channel/UC1234567890abcdefghij",
        feed_url="https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890abcdefghij",
        filter_shorts=True,
    )
    title, items = parse_feed_xml(xml, source=src)
    assert title == "Demo Robotics"
    assert len(items) == 1
    assert items[0].title == "Building an Autonomous Rover"
    assert "hqdefault.jpg" in items[0].thumbnail_url


def test_feed_store_lifecycle(tmp_path: Path):
    store = FeedStore(tmp_path)
    res = store.add_source("UC1234567890abcdefghij", title="Test Channel", fetch_now=False)
    assert res["ok"] is True
    sid = res["source"]["source_id"]
    snap = store.snapshot()
    assert len(snap["sources"]) == 1
    assert snap["unread_count"] == 0
    assert store.remove_source(sid) is True
    assert store.snapshot()["sources"] == []
