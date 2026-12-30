"""Feed configuration and cross-publisher matching. No network."""
from urllib.parse import urlparse

from tricity import core, discover, stories


def lead(title, url, source="x"):
    return {"title": title, "source_url": url, "source": source}


def test_feed_config_is_sane():
    feeds = core.config("sources")["feeds"]
    assert len(feeds) >= 5
    assert len({f["url"] for f in feeds}) == len(feeds)
    assert all(f["url"].startswith("https://") and f["name"] for f in feeds)
    trusted = set(core.config("settings")["stories"]["trusted_publishers"])
    for f in feeds:
        host = urlparse(f["url"]).netloc.removeprefix("www.")
        if f.get("trusted"):
            assert any(host == t or host.endswith("." + t) or t.endswith(host.split(".", 1)[-1]) for t in trusted), f["name"]
    assert len({discover.publisher(f["url"]) for f in feeds}) >= 5  # several independent publishers


def test_publisher_collapses_subdomains():
    assert discover.publisher("https://www.hindustantimes.com/a") == discover.publisher("https://hindustantimes.com/b") == "hindustantimes.com"
    assert discover.publisher("https://timesofindia.indiatimes.com/x") == "indiatimes.com"
    assert discover.publisher("https://chandigarh.gov.in/x") == "chandigarh.gov.in"


def test_same_story_across_publishers_only():
    a = lead("Chandigarh Municipal Corporation polls record 75.3% turnout, up sharply", "https://www.thehindu.com/1", "The Hindu")
    b = lead("Chandigarh Municipal Corporation: 75.3% provisional turnout, polling closes", "https://indianexpress.com/2", "Indian Express")
    c = lead("Chandigarh Municipal Corporation polls record 75.3% turnout", "https://thehindu.com/3", "The Hindu")
    d = lead("Traffic diversion near Sector 17 on Sunday", "https://yespunjab.com/4", "Yes Punjab")
    assert discover.same_story(a, b)
    assert not discover.same_story(a, c)  # same publisher, different host spelling
    assert not discover.same_story(a, d)


def test_link_leads_and_stories_second_source_agree():
    a = lead("Chandigarh Municipal Corporation polls record 75.3% turnout, up sharply", "https://www.thehindu.com/1", "The Hindu")
    b = lead("Chandigarh Municipal Corporation: 75.3% provisional turnout, polling closes", "https://indianexpress.com/2", "Indian Express")
    d = lead("Traffic diversion near Sector 17 on Sunday", "https://yespunjab.com/4", "Yes Punjab")
    discover.link_leads([a, b, d])
    assert [x["source"] for x in a["also_reported_by"]] == ["Indian Express"]
    assert [x["source"] for x in b["also_reported_by"]] == ["The Hindu"]
    assert d["also_reported_by"] == []
    assert stories.second_source(a, [b, d]) is b
    assert stories.second_source(a, [d]) is None


def test_parse_feed_records_publisher():
    rss = "<rss><channel><item><title>Water supply cut in Sector 17 Chandigarh</title><link>https://www.thehindu.com/n/1</link></item></channel></rss>"
    got = discover.parse_feed(rss, {"name": "The Hindu"})
    assert got[0]["publisher"] == "thehindu.com"


def test_platform_links_are_unwrapped_and_signals_are_marked():
    xml = """<rss><channel><item><title>New bus route in Chandigarh</title>
    <link>http://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fwww.hindustantimes.com%2fa&amp;c=1</link></item></channel></rss>"""
    got = discover.parse_feed(xml, {"name": "Bing News", "unwrap": True})[0]
    assert got["source_url"] == "https://www.hindustantimes.com/a" and not got["signal_only"]
    assert discover.parse_feed(xml, {"name": "GDELT", "signal_only": True})[0]["signal_only"]


def test_gun_crime_headlines_are_blocked():
    from tricity import stories
    assert stories.blocked("On Camera, Firing Outside Chandigarh Nightclub") and stories.blocked("8 Rounds Fired Outside Club")
