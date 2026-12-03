"""Drive providers, the paired HTTP routes and watchlist persistence with fixtures."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
import socket
from queue import Empty, Queue
from time import monotonic, sleep
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PIL import Image, ImageChops, ImageDraw
from kindle_codex_panel.boboview import (
    TAIPEI, Card, Item, Providers, QuoteError, Watchlist, WatchlistConflict, detail_pbm,
    _market_chart, observe_price, price_rule, selections, snapshot_pbm,
)
from kindle_codex_panel.boboview_sources import (
    ALPACA, ALPACA_ASSETS, ALPACA_BARS, ALPACA_CALENDAR, EXCHANGES, FUGLE, KRAKEN_OHLC,
    Intraday, KrakenFeed, _json_get,
)
from kindle_codex_panel.server import build_server


NOW = datetime(2026, 12, 1, 11, 25, tzinfo=TAIPEI)
MICROS = int(NOW.timestamp() * 1_000_000)


class Quotes(unittest.TestCase):
    def test_alpaca_chart_calendar_and_completed_iex_bars(self):
        calendar = [
            {"date": day, "open": "09:30", "close": close} for day, close in (
                ("2026-03-06", "16:00"), ("2026-03-09", "16:00"), ("2026-10-30", "16:00"),
                ("2026-11-02", "16:00"), ("2026-11-25", "16:00"),
                ("2026-11-27", "13:00"), ("2026-11-30", "16:00"),
            )
        ]
        requests = []

        def get(url, headers):
            self.assertEqual(headers, {"APCA-API-KEY-ID": "key", "APCA-API-SECRET-KEY": "secret"})
            endpoint, query = url.split("?")
            query = {key: value[0] for key, value in parse_qs(query).items()}
            if endpoint == ALPACA_CALENDAR:
                requests.append(("calendar", query))
                return [row for row in calendar if query["start"] <= row["date"] <= query["end"]]
            self.assertEqual(endpoint, ALPACA_BARS)
            self.assertEqual((query["feed"], query["timeframe"]), ("iex", "5Min"))
            requests.append(("bars", query))
            first, last = (datetime.fromisoformat(query[key]) for key in ("start", "end"))
            if query.get("page_token"):
                self.assertEqual(query["page_token"], "second")
                rows = [(last, "110")]
                token = None
            else:
                rows = [(first, "100"), (first - timedelta(minutes=5), "98"),
                        (last + timedelta(minutes=5), "999"), (first + timedelta(seconds=1), "1000")]
                token = "second" if last > first else None
            return {"bars": {query["symbols"]: [{"t": t.isoformat(), "c": v} for t, v in rows]},
                    "next_page_token": token}

        provider = Providers(alpaca_key="key", alpaca_secret="secret", get=get)
        item = Item("US", "TSLA", "Tesla", "USD")
        for utc, day, opening, closing, count, live in (
            ("2026-03-06T14:35", "2026-03-06", "14:30", "21:00", 1, True),
            ("2026-03-09T13:33", "2026-03-09", "13:30", "20:00", 0, True),
            ("2026-03-09T13:35", "2026-03-09", "13:30", "20:00", 1, True),
            ("2026-03-09T13:47", "2026-03-09", "13:30", "20:00", 2, True),
            ("2026-03-09T20:00", "2026-03-09", "13:30", "20:00", 2, False),
            ("2026-10-30T13:35", "2026-10-30", "13:30", "20:00", 1, True),
            ("2026-11-02T14:35", "2026-11-02", "14:30", "21:00", 1, True),
            ("2026-11-26T17:00", "2026-11-25", "14:30", "21:00", 2, False),
            ("2026-11-27T16:59", "2026-11-27", "14:30", "18:00", 2, True),
            ("2026-11-27T18:20", "2026-11-27", "14:30", "18:00", 2, False),
            ("2026-11-29T18:20", "2026-11-27", "14:30", "18:00", 2, False),
            ("2026-11-30T14:00", "2026-11-27", "14:30", "18:00", 2, False),
        ):
            with self.subTest(utc=utc):
                now = datetime.fromisoformat(utc + "+00:00")
                requests.clear()
                chart = provider.intraday(item if live else Item("US", "SPY", "SPY", "USD"), now)
                self.assertEqual((str(chart.day), len(chart.points), chart.live), (day, count, live))
                self.assertEqual(chart.start.astimezone(timezone.utc).strftime("%H:%M"), opening)
                self.assertEqual(chart.end.astimezone(timezone.utc).strftime("%H:%M"), closing)
                self.assertGreater(chart.refresh_at, now)
                bars = [query for kind, query in requests if kind == "bars"]
                if count:
                    cap = min(now.replace(minute=now.minute // 5 * 5), chart.end)
                    self.assertEqual(chart.points[-1][0], cap)
                    self.assertEqual(chart.points[0][1], Decimal("100"))
                    self.assertEqual(datetime.fromisoformat(bars[0]["end"]), cap - timedelta(minutes=5))
                else:
                    self.assertEqual(bars, [])
                if utc in {"2026-03-09T13:35", "2026-03-09T13:47", "2026-03-09T20:00", "2026-11-27T18:20"}:
                    self.assertNotIn("calendar", [kind for kind, _ in requests])
        with self.assertRaisesRegex(QuoteError, "缺少 Alpaca"):
            Providers().intraday(item, NOW)

    def test_kraken_chart_checks_pair_and_excludes_in_progress_candle(self):
        now = datetime(2026, 12, 1, 0, 8, tzinfo=TAIPEI)
        end = now.replace(minute=5)
        start = end - timedelta(days=1)
        requested = []

        def get(url, headers):
            endpoint, query = url.split("?")
            self.assertEqual(endpoint, KRAKEN_OHLC)
            self.assertIsNone(headers)
            query = parse_qs(query)
            symbol = query["pair"][0]
            requested.append(symbol)
            self.assertEqual(query, {"pair": [symbol], "interval": ["5"], "assetVersion": ["1"],
                                     "since": [str(int(start.timestamp()))]})
            rows = [[int(when.timestamp()), "0", "0", "0", close] for when, close in (
                (start - timedelta(minutes=5), "91"), (start, "100"),
                (end - timedelta(minutes=15), "101"), (end - timedelta(minutes=5), "102"),
                (end - timedelta(minutes=5), "999"),  # The last row is excluded even with a usable time.
            )]
            return {"error": [], "result": {"last": 1, (symbol if symbol != "ETH/USD" else "BTC/USD"): rows}}

        for symbol in ("BTC/USD", "SOL/USD"):
            chart = Providers(get=get).intraday(Item("KRAKEN", symbol, symbol, "USD"), now)
            self.assertEqual((chart.start, chart.end, chart.refresh_at), (start, end, end + timedelta(minutes=5)))
            self.assertEqual([value for _, value in chart.points], list(map(Decimal, (100, 101, 102))))
            self.assertNotEqual(chart.points[-2][0].date(), chart.points[-1][0].date())
        with self.assertRaisesRegex(QuoteError, "走勢標的與請求不符"):
            Providers(get=get).intraday(Item("KRAKEN", "ETH/USD", "ETH", "USD"), now)
        self.assertEqual(requested, ["BTC/USD", "SOL/USD", "ETH/USD"])

    def test_intraday_validates_session_and_uses_real_candles(self):
        day = NOW.date() - timedelta(days=1)
        first = NOW.replace(hour=9, minute=0) - timedelta(days=1)
        early, late = first + timedelta(minutes=1), first + timedelta(minutes=5)
        payload = {"symbol": "2330", "date": str(day), "data": [
            {"date": late.isoformat(), "close": "1123"},
            {"date": early.isoformat(), "close": "1110"},
            {"date": early.isoformat(), "close": "1111"},
            {"date": first.isoformat(), "close": "0"},
            {"date": NOW.isoformat(), "close": "1300"},
            {"date": "bad", "close": "1100"},
        ]}

        def get(url, headers):
            self.assertEqual(url, FUGLE + "candles/2330?timeframe=1")
            self.assertEqual(headers, {"X-API-KEY": "fixture"})
            return payload

        item = Item("TW", "2330", "台積電", "TWD", price_rule({"operator": "gte", "price": "1120"}))
        provider = Providers("fixture", get=get)
        chart = provider.intraday(item)
        self.assertEqual(chart, Intraday(day, ((early, Decimal("1111")), (late, Decimal("1123")))))
        card = Card(item, "盤中", Decimal("1123"), time=late)
        self.assertEqual(len(detail_pbm(card, chart, "", early + timedelta(minutes=1), today=NOW.date())), 66371)
        self.assertNotEqual(detail_pbm(card, chart, today=NOW.date()), detail_pbm(card, chart, today=day))
        with self.assertRaisesRegex(QuoteError, "缺少富果金鑰"):
            Providers().intraday(item)
        payload["data"] = [{"date": early.isoformat(), "close": "1111"}]
        with self.assertRaisesRegex(QuoteError, "分時資料不足"):
            provider.intraday(item)

    def test_detail_renders_gaps_and_updates_only_the_changed_region(self):
        start = NOW - timedelta(hours=1)
        points = tuple((start + timedelta(minutes=m), Decimal(p)) for m, p in ((5, 10), (10, 12), (20, 14), (25, 11)))
        chart = Intraday(start.date(), points, start, NOW)
        item = Item("US", "SPY", "SPDR S&P 500 ETF", "USD", price_rule({"operator": "gte", "price": "13"}))
        card = Card(item, "IEX 行情", Decimal("14"), time=NOW)
        draw = Mock(wraps=ImageDraw.Draw(Image.new("L", (632, 840), 255)))
        _market_chart(draw, chart, item.alert, None)
        widths = [call.kwargs.get("width") for call in draw.line.call_args_list]
        self.assertEqual(widths.count(3), 2)  # Two connected runs with the missing interval left blank.
        self.assertIn(2, widths)  # Alert threshold remains dashed.
        for language in ("zh-TW", "en"):
            settings = {"today": NOW.date(), "language": language}
            first = detail_pbm(card, chart, **settings)
            new_quote = detail_pbm(Card(item, "IEX 行情", Decimal("14.65"), time=NOW), chart, **settings)
            self.assertLess(rectangle_diffs(first, new_quote)[3], 320)
            new_chart = detail_pbm(card, Intraday(start.date(), points[:-1], start, NOW), **settings)
            left, top, right, bottom = rectangle_diffs(first, new_chart)
            self.assertTrue(320 <= top < bottom <= 712 and 0 <= left < right < 608)

    def test_price_crossing_requires_new_fresh_observations(self):
        threshold = Decimal("1120")
        for operator in ("gte", "lte"):
            item = Item("TW", "2330", "台積電", "TWD", price_rule({"operator": operator, "price": "1120"}))
            opposite = threshold + (-1 if operator == "gte" else 1)

            def update(state, price, seconds, status="盤中", *, day=None, delayed=False):
                stamp = NOW + timedelta(seconds=seconds)
                return observe_price(state, Card(item, status, price, time=stamp, delayed=delayed, day=day), NOW)

            baseline = update(None, threshold, -300)
            self.assertIsNone(baseline.triggered)
            self.assertIs(update(baseline, opposite, -300), baseline)
            self.assertIs(update(baseline, opposite, -1200), baseline)
            self.assertIs(update(baseline, opposite, -250, "更新中斷"), baseline)
            self.assertIs(update(baseline, opposite, -220, "收盤價", day=NOW.date()), baseline)
            state = update(baseline, opposite, -170)
            self.assertFalse(state.met)
            state = update(state, threshold, -120, "延遲", delayed=True)
            trigger = NOW - timedelta(seconds=120)
            self.assertEqual(state.triggered, trigger)
            self.assertEqual(update(state, threshold, -100).triggered, trigger)
            self.assertIsNone(update(state, opposite, -80).triggered)
        for price in ("", "-1", "0", "NaN", "Infinity", "1e25"):
            with self.subTest(price=price), self.assertRaises(QuoteError):
                price_rule({"operator": "gte", "price": price})

    def test_fugle(self):
        quote = {"symbol": "2330", "lastTrade": {"price": 1010, "time": MICROS},
                 "lastTrial": {"price": 1099, "time": MICROS}, "previousClose": 1000, "isOpen": True}

        def get(url, headers):
            self.assertEqual(headers, {"X-API-KEY": "fixture-key"})
            if url == FUGLE + "ticker/2330":
                return {"symbol": "2330", "name": "台積電", "tradingCurrency": "NTD"}
            self.assertEqual(url, FUGLE + "quote/2330")
            return quote

        provider = Providers("fixture-key", get=get)
        item = provider.validate("TW", "2330")
        self.assertEqual(item, Item("TW", "2330", "台積電", "TWD"))
        card = provider._fugle_quote(item, NOW)
        self.assertEqual((card.time, card.price, card.change, card.status), (NOW, 1010, 1, "盤中"))
        quote.update(isClose=True, closePrice=1020, closeTime=MICROS)
        self.assertEqual(provider._fugle_quote(item, NOW).price, 1020)
        self.assertEqual(provider._fugle_quote(item, NOW + timedelta(days=4)).status, "休市")
        self.assertEqual(Providers("fixture-key", True, get=get)._fugle_quote(item, NOW).status, "延遲")
        quote["isDelayedClose"] = True
        self.assertEqual(provider._fugle_quote(item, NOW).price, 1010)
        quote.pop("previousClose")
        self.assertIsNone(provider._fugle_quote(item, NOW).change)
        quote.pop("lastTrade")
        with self.assertRaisesRegex(QuoteError, "尚無成交"):
            provider._fugle_quote(item, NOW)
        with self.assertRaisesRegex(QuoteError, "缺少富果金鑰"):
            Providers()._fugle_quote(item, NOW)

    def test_alpaca_iex_batch_and_previous_day(self):
        calls = []
        def get(url, headers):
            self.assertEqual(headers, {"APCA-API-KEY-ID": "fixture-id", "APCA-API-SECRET-KEY": "fixture-key"})
            if url.startswith(ALPACA_ASSETS):
                symbol = url.removeprefix(ALPACA_ASSETS)
                return {"symbol": symbol, "class": "us_equity", "name": "Example " + symbol}
            self.assertEqual(urlsplit(url)._replace(query="").geturl(), ALPACA)
            self.assertEqual(parse_qs(urlsplit(url).query), {"symbols": ["AAPL,NVDA"], "feed": ["iex"]})
            calls.append(url)
            return {
                "AAPL": {"latestTrade": {"p": "120.25", "t": "2026-12-01T15:55:43.12345678Z"},
                         "dailyBar": {"c": 119, "t": "2026-12-01T05:00:00Z"},
                         "prevDailyBar": {"c": 100, "t": "2026-11-30T05:00:00Z"}},
                "NVDA": {"latestTrade": {"p": "130.00", "t": "2026-12-01T15:21:00Z"},
                         "dailyBar": {"t": "2026-12-01T05:00:00Z"},
                         "prevDailyBar": {"c": 120, "t": "2026-12-01T05:00:00Z"}},
            }
        provider = Providers(alpaca_key="fixture-id", alpaca_secret="fixture-key", get=get)
        items = [provider.validate("US", symbol) for symbol in ("AAPL", "NVDA")]
        self.assertEqual(items[0].name, "Example AAPL")
        aapl, nvda = next(provider.updates(items, NOW)).values()
        self.assertEqual((aapl.price, aapl.change, aapl.status), (Decimal("120.25"), Decimal("20.25"), "IEX 行情"))
        self.assertIsNone(nvda.change)
        self.assertEqual(len(calls), 1)
        self.assertEqual(next(Providers().updates(items, NOW))[items[0]], "缺少 Alpaca 金鑰")
        provider.get = lambda *_: {"AAPL": {"latestTrade": {"p": 1}}}
        self.assertEqual(next(provider.updates(items, NOW))[items[0]], "IEX 尚無成交")

    def test_official_batch_fallback_and_missing_fields(self):
        calls = []
        def official(url):
            calls.append(url)
            if url == EXCHANGES["TWSE"]:
                return [{"Date": "1151201", "Code": "2330", "Name": "台積電",
                         "ClosingPrice": "1,025.00", "Change": "+25.00"}]
            self.assertEqual(url, EXCHANGES["TPEx"])
            return [{"Date": "2026/11/30", "SecuritiesCompanyCode": "6488", "CompanyName": "環球晶",
                     "Close": "618.00", "Change": "除權"}]
        provider = Providers(official=official)
        items = [provider.validate("TW", symbol) for symbol in ("2330", "6488")]
        twse,tpex = next(provider.updates(items, NOW)).values()
        self.assertEqual((twse.status, twse.day, twse.time, twse.price, twse.change),
                         ("收盤價", date(2026,12,1), None, Decimal("1025.00"), Decimal("2.5")))
        self.assertEqual((tpex.day, tpex.time, tpex.change), (date(2026,11,30), None, None))
        self.assertEqual(sorted(calls), sorted(EXCHANGES.values()))
        self.assertIn("缺少富果金鑰", provider.modes()["TW"])
        for code, reason in ((401, "行情權限不足"), (403, "行情權限不足"), (429, "供應商查詢過於頻繁")):
            error=HTTPError("https://example.invalid",code,"",{},None)
            with patch("kindle_codex_panel.boboview_sources.build_opener") as factory:
                factory.return_value.open.side_effect=error
                with self.assertRaisesRegex(QuoteError, reason):
                    _json_get("https://example.invalid")
        def forbidden(*_):
            raise QuoteError("行情權限不足")
        fallback = Providers("fixture", get=forbidden, official=official)
        self.assertEqual(next(fallback.updates(items, NOW))[items[0]].status, "收盤價")
        self.assertIn("行情權限不足", fallback.modes()["TW"])

    def test_market_batches_publish_independently(self):
        blocking, release = Event(), Event()
        def official(_):
            blocking.set()
            release.wait(3)
            raise QuoteError("官方查詢逾時")
        p=Providers(alpaca_key="fixture", alpaca_secret="fixture", get=lambda *_: {}, official=official)
        tw=Item("TW","2330","台積電","TWD")
        us=Item("US","AAPL","Apple","USD")
        coin=Item("KRAKEN","BTC/USD","比特幣","USD")
        batches=p.updates((tw,us,coin),NOW)
        try:
            self.assertIn(coin,next(batches))
            self.assertIn(us,next(batches))
            self.assertTrue(blocking.wait(1))
        finally:
            release.set()
        self.assertIn(tw,next(batches))

    def test_kraken_disconnect_and_resubscribe(self):
        from websocket import WebSocketTimeoutException

        class Socket:
            def __init__(self, price):
                self.queue = Queue()
                self.sent = []
                for message in (
                    {"channel": "instrument", "type": "snapshot", "data": {"pairs": [
                        {"symbol": "BTC/USD"}, {"symbol": "ETH/USD"}]}},
                    {"channel": "ticker", "data": [{"symbol": "BTC/USD", "change_pct": 3.1, "last": 99}]},
                    {"channel": "trade", "data": [
                        {"symbol": "BTC/USD", "price": price, "timestamp": NOW.isoformat(), "trade_id": price},
                        {"symbol": "BTC/USD", "price": 1, "timestamp": "invalid", "trade_id": 0}]},
                ):
                    self.queue.put(json.dumps(message))
            def send(self, request):
                self.sent.append(json.loads(request)["params"])
            def recv(self):
                try:
                    return self.queue.get(timeout=.1)
                except Empty:
                    raise WebSocketTimeoutException()
            def settimeout(self, _):
                pass
            def close(self, **_):
                pass

        first,second=Socket(50),Socket(51)
        sockets=iter((first,second))
        stream=KrakenFeed(connect=lambda *args,**kwargs: next(sockets))
        btc=Item("KRAKEN","BTC/USD","比特幣","USD")
        legacy=Item("KRAKEN","ZZZ/USD","ZZZ","USD")
        stream.configure((legacy,btc))

        def wait(predicate):
            end=monotonic()+4
            while monotonic()<end:
                value=stream.cards((btc,legacy))[btc]
                if isinstance(value,Card) and predicate(value):
                    return value
                sleep(.025)
            self.fail("Kraken did not reach the expected state")

        stream.start()
        try:
            before=wait(lambda card: card.price==50 and card.status=="最新成交")
            self.assertEqual((before.time,before.change),(NOW,Decimal("3.1")))
            self.assertEqual(stream.cards((legacy,))[legacy],"Kraken 不支援此交易對")
            first.queue.put("")
            self.assertEqual(wait(lambda card: card.status=="更新中斷").price,50)
            self.assertEqual(wait(lambda card: card.price==51).status,"最新成交")
            for socket in (first,second):
                self.assertEqual([x["channel"] for x in socket.sent],["instrument","ticker","trade"])
                self.assertEqual(socket.sent[-1]["symbol"],["BTC/USD"])
        finally:
            stream.stop()
            stream.worker.join(3)

    def test_local_format_validation(self):
        with self.assertRaises(QuoteError):
            selections([{"market": "EU", "symbol": "AAPL"}])
        with self.assertRaisesRegex(QuoteError, "已在"):
            selections([{"market": "COINBASE", "symbol": value} for value in ("BTC/USD", "btc-usd")])
        with self.assertRaises(QuoteError):
            selections([{"market": "TW", "symbol": str(2000 + i)} for i in range(7)])


class FixtureProviders:
    def __init__(self):
        self.validation_failure = None
        self.quote_failure = None
        self.updated = None
        self.blocked = Event()
        self.release = Event()

    def validate(self, market, symbol):
        if self.validation_failure:
            raise QuoteError(self.validation_failure)
        return Item(market, symbol, ("較長的測試名稱" * 7), "TWD" if market == "TW" else "USD")

    def configure(self, _):
        pass

    def modes(self):
        return {"TW": "測試模式"}

    def intraday(self, item, now):
        raise QuoteError("分時資料不足")

    def updates(self, items, now):
        result = {}
        for item in items:
            try:
                result[item] = self.quote(item, now)
            except QuoteError as error:
                result[item] = str(error)
        yield result

    def quote(self, item, now):
        if self.updated == item.symbol:
            self.blocked.set()
            self.release.wait(3)
            price = Decimal("1200005.00000012")
        elif self.quote_failure == item.symbol:
            raise QuoteError("行情權限不足")
        else:
            price = Decimal("1000007.00000012")
        status = "最新成交" if item.market == "KRAKEN" else "IEX 行情" if item.market == "US" else "已收盤"
        return Card(item, status, price, Decimal("1.25"), NOW - timedelta(days=1))


def rectangle_diffs(before, after):
    with Image.open(BytesIO(before)) as old, Image.open(BytesIO(after)) as new:
        return ImageChops.difference(old.convert("L"), new.convert("L")).getbbox()


class WatchlistTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "watchlist.json"
        self.providers = FixtureProviders()
        self.watchlist = Watchlist(self.path, self.providers)
        self.rows = [{"market": market, "symbol": symbol} for market, symbol in (
            ("TW", "2330"), ("KRAKEN", "BTC/USD"), ("TW", "0050"),
            ("KRAKEN", "ETH/USD"), ("US", "AAPL"), ("US", "NVDA"),
        )]

    def test_mixed_sort_rollback_and_restart(self):
        self.assertEqual(self.watchlist.entries(), [])
        items = self.watchlist.save(self.rows)
        self.assertEqual(len(items), 6)
        self.assertEqual(items[1]["symbol"], "BTC/USD")
        reverse = self.watchlist.save(self.rows[::-1])
        self.assertEqual(reverse, list(reversed(items)))
        before = self.path.read_bytes()
        tag = self.watchlist.snapshot()[0]
        for error in ("查詢逾時", "行情權限不足"):
            self.providers.validation_failure = error
            replacement = [dict(self.rows[0], symbol="9999"), *self.rows[1:]]
            with self.assertRaisesRegex(QuoteError, error):
                self.watchlist.save(replacement)
            self.assertEqual(self.path.read_bytes(), before)
            self.assertEqual(self.watchlist.snapshot()[0], tag)
        self.assertEqual(Watchlist(self.path, self.providers).entries(), reverse)

    def test_alert_persists_by_identity_and_uses_file_revision(self):
        # A legacy client omits alert. Omission preserves it, while null clears it.
        alert = {"operator": "lte", "price": "12.50"}
        self.watchlist.save([dict(self.rows[0], alert=alert), self.rows[1]])
        revision = self.watchlist.settings()["revision"]
        original_layout = self.watchlist.overview()[3]
        other = Watchlist(self.path, self.providers)
        result = other.save(self.rows[:2][::-1], revision)
        self.assertNotIn("alert", result[0])
        self.assertEqual(result[1]["alert"], alert)
        self.assertNotEqual(other.overview()[3], original_layout)
        self.assertIsNone(other.detail(0, original_layout))
        with self.assertRaises(WatchlistConflict):
            self.watchlist.save(self.rows[:2], revision)
        layout = other.overview()[3]
        result = other.save([self.rows[1], dict(self.rows[0], alert=None)], other.settings()["revision"])
        self.assertNotIn("alert", result[1])
        self.assertEqual(other.overview()[3], layout)

    def test_intraday_requests_are_on_demand_and_shared_during_fetch(self):
        self.watchlist.save(self.rows)
        _, _, count, layout = self.watchlist.overview()
        self.assertEqual(count, 6)
        started, release = Event(), Event()
        calls = []

        def chart(item, now):
            calls.append(item.symbol)
            started.set()
            release.wait(2)
            return Intraday(NOW.date(), ((NOW, Decimal("1120")), (NOW + timedelta(minutes=1), Decimal("1123"))))

        self.providers.intraday = chart
        self.addCleanup(self.watchlist.chart_pool.shutdown)
        try:
            self.assertIsNone(self.watchlist.detail(6, layout))
            self.assertEqual(calls, [])
            pending = self.watchlist.detail(0, layout)
            self.assertTrue(pending[2] and started.wait(1))
            self.assertTrue(self.watchlist.detail(0, layout, "en")[2])
            self.assertEqual(calls, ["2330"])
        finally:
            release.set()
        deadline = monotonic() + 2
        result = self.watchlist.detail(0, layout)
        while result[2] and monotonic() < deadline:
            sleep(0.02)
            result = self.watchlist.detail(0, layout)
        self.assertFalse(result[2])
        self.assertNotEqual(result[0], pending[0])
        self.assertEqual(calls, ["2330"])

    def test_mixed_details_keep_previous_chart_across_refresh_failure(self):
        now = NOW
        self.watchlist.clock = lambda: now
        self.watchlist.save([{"market": "US", "symbol": "TSLA"}, {"market": "KRAKEN", "symbol": "SOL/USD"}])
        layout = self.watchlist.overview()[3]
        calls = []
        slow, release = Event(), Event()
        state = None

        def fetch(item, requested_at):
            calls.append((item.symbol, requested_at))
            if item.market == "US" and state:
                slow.set()
                self.assertTrue(release.wait(2))
                if state == "timeout":
                    raise QuoteError("查詢逾時")
                if state == "limit":
                    raise QuoteError("供應商查詢過於頻繁", 429)
            opening = NOW - timedelta(hours=1)
            price = Decimal(100 if item.market == "US" else 50)
            points = ((opening + timedelta(minutes=5), price),
                      (requested_at, price + Decimal(3 if state else 1)))
            return Intraday(requested_at.date(), points, opening, NOW + timedelta(hours=2),
                            requested_at + timedelta(minutes=5))

        self.providers.intraday = fetch
        self.addCleanup(self.watchlist.chart_pool.shutdown)

        def settled(slot):
            deadline = monotonic() + 2
            while monotonic() < deadline:
                result = self.watchlist.detail(slot, layout)
                if not result[2]:
                    return result
                sleep(0.015)
            self.fail("Chart request did not finish")

        self.assertEqual(calls, [])
        self.assertTrue(self.watchlist.detail(0, layout)[2])
        first = settled(0)
        other = settled(1)
        self.assertNotEqual(first[0], other[0])
        now += timedelta(minutes=4)
        self.assertEqual(self.watchlist.detail(0, layout), first)
        self.assertEqual([symbol for symbol, _ in calls], ["TSLA", "SOL/USD"])

        for state, pause in (("timeout", 30), ("limit", 60), ("success", 0)):
            with self.subTest(state=state):
                now += timedelta(minutes=1) if state == "timeout" else timedelta(seconds=retry)
                slow.clear()
                release.clear()
                previous = first if state == "timeout" else failed
                during = self.watchlist.detail(0, layout)
                try:
                    self.assertTrue(during[2] and slow.wait(1))
                    self.assertEqual(during[:2], previous[:2])
                    self.assertTrue(self.watchlist.detail(0, layout, "en")[2])
                    self.assertEqual(sum(symbol == "TSLA" for symbol, _ in calls),
                                     {"timeout": 2, "limit": 3, "success": 4}[state])
                    # Switching cards while TSLA is blocked never returns the TSLA image.
                    self.assertNotEqual(settled(1)[0], during[0])
                finally:
                    release.set()
                failed = settled(0)
                if state != "success":
                    # Stale status appears beside the original data time and preserves every plot pixel.
                    box = rectangle_diffs(first[1], failed[1])
                    self.assertIsNotNone(box)
                    self.assertGreaterEqual(box[1], 690)
                    now += timedelta(seconds=pause - 1)
                    self.assertEqual(self.watchlist.detail(0, layout), failed)
                    retry = 1
                else:
                    box = rectangle_diffs(first[1], failed[1])
                    self.assertIsNotNone(box)
                    self.assertGreaterEqual(box[1], 320)
                    self.assertLessEqual(box[3], 712)

    def test_legacy_manifest_keeps_order_and_unsupported_pair(self):
        self.path.write_text(json.dumps([
            {"market": "COINBASE", "symbol": "BTC-USD", "name": "比特幣", "currency": "USD"},
            {"market": "TW", "symbol": "2330", "name": "台積電", "currency": "TWD"},
            {"market": "COINBASE", "symbol": "ETH-USD", "name": "以太幣", "currency": "USD"},
            {"market": "COINBASE", "symbol": "UNKNOWN-USD", "name": "Unknown", "currency": "USD"},
        ]),encoding="utf-8")
        loaded=Watchlist(self.path,self.providers)
        self.assertEqual([x["symbol"] for x in loaded.entries()],
                         ["BTC/USD","2330","ETH/USD","UNKNOWN/USD"])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))[0]["market"],"KRAKEN")
        feed=KrakenFeed()
        feed._message({"channel":"instrument","type":"snapshot","data":{"pairs":[{"symbol":"BTC/USD"}]}},())
        self.assertEqual(feed.cards((loaded.items[-1],))[loaded.items[-1]],"Kraken 不支援此交易對")

    def test_refresh_and_per_card_failure(self):
        self.watchlist.save(self.rows)
        self.watchlist.refresh()
        before = self.watchlist.snapshot()
        self.assertIsNone(rectangle_diffs(before[1], snapshot_pbm(tuple(self.watchlist.quotes.values()))))
        self.watchlist.refresh()
        self.assertEqual(self.watchlist.snapshot(), before)
        self.providers.updated = "2330"
        worker = Thread(target=self.watchlist.refresh)
        worker.start()
        try:
            self.assertTrue(self.providers.blocked.wait(1))
            self.assertEqual(self.watchlist.snapshot(), before)
        finally:
            self.providers.release.set()
            worker.join()
        after = self.watchlist.snapshot()
        x0, y0, x1, y1 = rectangle_diffs(before[1], after[1])
        self.assertTrue(24 <= x0 < x1 <= 304 and 120 <= y0 < y1 <= 330)
        self.providers.updated = None
        self.providers.quote_failure = "2330"
        self.watchlist.refresh()
        failed = self.watchlist.quotes[self.watchlist.items[0]]
        self.assertEqual((failed.status, failed.price, failed.time),
                         ("更新中斷", Decimal("1200005.00000012"), NOW - timedelta(days=1)))
        self.providers.quote_failure = None
        self.watchlist.refresh()
        self.assertEqual(self.watchlist.quotes[self.watchlist.items[0]].status, "已收盤")

    def test_paired_http_and_local_setting_boundary(self):
        server = build_server("0.0.0.0", 0, "4321", watchlist=self.watchlist)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        local = f"127.0.0.1:{server.server_port}"

        def request(method, route, headers=None, body=None, address="127.0.0.1"):
            connection = HTTPConnection(address, server.server_port, timeout=4)
            try:
                connection.request(method, route, body, headers or {})
                response = connection.getresponse()
                return response.status, dict(response.getheaders()), response.read()
            finally:
                connection.close()

        endpoint = "/boboview/watchlist"
        frame = "/panel/4321/kobo/boboview.pbm"
        self.assertEqual(request("GET", "/boboview/")[0], 200)
        self.assertEqual(request("GET", endpoint, {"Host": "example.invalid"})[0], 404)
        body = json.dumps({"items": self.rows, "revision": self.watchlist.settings()["revision"]})
        for origin in ("https://example.invalid", None):
            headers = {"Content-Type": "application/json"}
            if origin is not None:
                headers["Origin"] = origin
            self.assertEqual(request("POST", endpoint, headers, body)[0], 403)
        status, headers, bitmap = request("GET", frame)
        self.assertEqual(status, 200)
        self.assertEqual(len(bitmap), 66371)
        self.assertEqual(request("GET", frame, {"If-None-Match": headers["ETag"]})[0], 304)
        self.assertEqual(request("GET", frame.replace("4321", "4322"))[0], 404)
        self.assertEqual(request("POST", endpoint, {"Origin": "http://" + local,
                                                    "Content-Type": "application/json"}, body)[0], 200)
        self.assertEqual(request("POST", endpoint, {"Origin": "http://" + local,
                                                    "Content-Type": "application/json"}, body)[0], 409)
        self.assertNotEqual(request("GET", frame)[1]["ETag"], headers["ETag"])
        overview = request("GET", frame)[1]
        self.assertEqual(overview["X-BoboView-Count"], "6")
        detail = f"/panel/4321/kobo/boboview-detail.pbm?slot=1&revision={overview['X-BoboView-Revision']}"
        deadline = monotonic() + 2
        while True:
            code, detail_headers, bitmap = request("GET", detail)
            if detail_headers["X-BoboView-Pending"] == "0" or monotonic() >= deadline:
                break
            sleep(0.015)
        self.assertEqual((code, len(bitmap), detail_headers["X-BoboView-Pending"]), (200, 66371, "0"))
        self.assertEqual(request("GET", detail, {"If-None-Match": detail_headers["ETag"]})[0], 304)
        self.assertEqual(request("GET", detail + "&slot=2")[0], 404)
        self.assertEqual(request("GET", detail.replace("slot=1", "slot=6"))[0], 404)
        self.assertEqual(request("GET", detail.replace("4321", "4322"))[0], 404)
        for address in set(socket.gethostbyname_ex(socket.gethostname())[2]):
            if address.startswith("127."):
                continue
            self.assertEqual(request("GET", frame, address=address)[0], 200)
            self.assertEqual(request("GET", endpoint, {"Host": local}, address=address)[0], 404)
            self.assertEqual(request("POST", endpoint, {"Host": local, "Origin": "http://" + local,
                                                        "Content-Type": "application/json"},
                                     body, address=address)[0], 403)


if __name__ == "__main__":
    unittest.main()
