"""Host-clock cron scheduling across daylight-saving transitions."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from jaeger_orchestration.cron_expr import next_cron_time


def test_cron_uses_named_local_zone_at_fire_time(monkeypatch):
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    zone = ZoneInfo("America/Los_Angeles")
    for month, before, after in ((3, 7, 8), (10, 31, 1)):
        start = datetime(2026, month, before, 12, tzinfo=zone)
        expected = datetime(2026, 11 if month == 10 else month, after, 9, tzinfo=zone)
        assert (
            next_cron_time("0 9 * * *", after=start.timestamp()) == expected.timestamp()
        )
    gap = datetime(2026, 3, 8, 1, 59, tzinfo=zone)
    assert (
        next_cron_time("30 2 * * *", after=gap.timestamp())
        == datetime(2026, 3, 9, 2, 30, tzinfo=zone).timestamp()
    )
    fall = datetime(2026, 11, 1, 1, 30, tzinfo=zone)
    assert (
        next_cron_time("30 1 * * *", after=fall.timestamp())
        == datetime(2026, 11, 2, 1, 30, tzinfo=zone).timestamp()
    )
    assert (
        next_cron_time("0 10 * * *", after=fall.timestamp(), utc=True)
        == datetime(2026, 11, 1, 10, tzinfo=UTC).timestamp()
    )
