"""Read-only market-data adapters for the Windows dashboard."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
from threading import Event, Lock, Thread
from time import monotonic
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TAIPEI = timezone(timedelta(hours=8))
FUGLE = "https://api.fugle.tw/marketdata/v1.0/stock/intraday/"
ALPACA = "https://data.alpaca.markets/v2/stocks/snapshots"
ALPACA_ASSETS = "https://paper-api.alpaca.markets/v2/assets/"
ALPACA_BARS = "https://data.alpaca.markets/v2/stocks/bars"
ALPACA_CALENDAR = "https://paper-api.alpaca.markets/v2/calendar"
KRAKEN = "wss://ws.kraken.com/v2"
KRAKEN_OHLC = "https://api.kraken.com/0/public/OHLC"
CHART_INTERVAL = timedelta(minutes=5)
EXCHANGES = {
    "TWSE": "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL",
    "TPEx": "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes",
}
MARKETS = {
    "TW": re.compile(r"[0-9]{4,6}[A-Z]?"),
    "US": re.compile(r"[A-Z][A-Z0-9]{0,6}(?:\.[A-Z0-9]{1,3})?"),
    "KRAKEN": re.compile(r"[A-Z0-9]{2,14}/[A-Z0-9]{2,10}"),
}
COIN_NAMES = {"BTC": "比特幣", "ETH": "以太幣", "SOL": "Solana", "LTC": "萊特幣", "DOGE": "狗狗幣"}
US_NAMES = {"AAPL": "Apple", "NVDA": "NVIDIA", "SPY": "SPDR S&P 500 ETF", "QQQ": "Invesco QQQ ETF"}
TABLE_LIMIT = 32 * 1024 * 1024


class QuoteError(ValueError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PriceRule:
    operator: str
    price: str


@dataclass(frozen=True)
class Item:
    market: str
    symbol: str
    name: str
    currency: str
    alert: Optional[PriceRule] = None


@dataclass(frozen=True)
class Card:
    item: Item
    status: str
    price: Optional[Decimal] = None
    change: Optional[Decimal] = None
    time: Optional[datetime] = None
    delayed: bool = False
    day: Optional[date] = None
    source: Optional[str] = None


@dataclass(frozen=True)
class Intraday:
    day: date
    points: tuple
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    refresh_at: Optional[datetime] = field(default=None, compare=False)
    live: bool = False


def _chart_boundary(now):
    # Five-minute bars are keyed to the start of the interval on both providers.
    return now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0)


def text_field(value, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _number(value):
    try:
        number = Decimal(str(value).strip().replace(",", ""))
    except (ValueError, InvalidOperation):
        return None
    if number.is_finite() and len(number.as_tuple().digits) <= 36 and abs(number) < Decimal("1e18"):
        return number
    return None


def _positive(value):
    number = _number(value)
    return number if number is not None and number >= Decimal("1e-18") else None


def _change(price, previous):
    previous = _positive(previous)
    return (price - previous) * 100 / previous if previous is not None else None


def _stamp(value):
    if not isinstance(value, str):
        return None
    # Python 3.9 needs six fractional digits at most and does not accept a Z suffix.
    value = re.sub(r"(\.\d{6})\d+", r"\1", value)
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result if result.tzinfo is not None else None
    except ValueError:
        return None


def _fugle_time(value):
    try:
        micros = int(value)
        if micros >= 946684800000000:
            return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=micros)
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def _table_day(value):
    value = re.sub(r"[-/.\s]", "", str(value))
    if len(value) not in (7, 8) or not value.isascii() or not value.isdecimal():
        return None
    try:
        year = int(value[:-4]) + (1911 if len(value) == 7 else 0)
        return date(year, int(value[-4:-2]), int(value[-2:]))
    except ValueError:
        return None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _json_get(url, headers=None, limit=262144):
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "boboView/1.0", **(headers or {})})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=5) as response:
            body = response.read(limit + 1)
        if len(body) > limit:
            raise QuoteError("供應商回應超過大小上限")
        return json.loads(body, parse_float=Decimal)
    except HTTPError as error:
        messages = {401: "行情權限不足", 403: "行情權限不足", 404: "找不到代號或交易對", 429: "供應商查詢過於頻繁"}
        raise QuoteError(messages.get(error.code, "供應商暫時無法提供資料"), error.code) from None
    except TimeoutError:
        raise QuoteError("查詢逾時") from None
    except URLError as error:
        if isinstance(error.reason, ssl.SSLCertVerificationError):
            raise QuoteError("供應商連線憑證驗證失敗") from None
        raise QuoteError("查詢逾時" if isinstance(error.reason, TimeoutError) else "無法連線到供應商") from None
    except QuoteError:
        raise
    except (OSError, ValueError, HTTPException):
        raise QuoteError("供應商回應無法讀取") from None


def official_json(url):
    if url not in EXCHANGES.values():
        raise QuoteError("未知的官方收盤來源")
    if sys.platform != "win32":
        return _json_get(url, limit=TABLE_LIMIT)
    curl = Path(os.environ["SystemRoot"]) / "System32" / "curl.exe"
    try:
        result = subprocess.run(
            [str(curl), "--disable", "--silent", "--show-error", "--fail", "--proto", "=https",
             "--compressed", "--connect-timeout", "8", "--max-time", "65",
             "--max-filesize", str(TABLE_LIMIT), url],
            capture_output=True, timeout=68, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode:
            messages = {28: "官方收盤查詢逾時", 60: "官方收盤憑證驗證失敗"}
            raise QuoteError(messages.get(result.returncode, "官方收盤連線失敗"))
        if len(result.stdout) > TABLE_LIMIT:
            raise QuoteError("官方收盤回應超過大小上限")
        return json.loads(result.stdout, parse_float=Decimal)
    except subprocess.TimeoutExpired:
        raise QuoteError("官方收盤查詢逾時") from None
    except (OSError, json.JSONDecodeError, UnicodeError):
        raise QuoteError("無法讀取官方收盤資料") from None


def _from_close_table(rows, venue):
    if not isinstance(rows, list) or not rows:
        raise QuoteError(f"{venue} 收盤資料格式錯誤")
    fields = ("Code", "Name", "ClosingPrice", "Change") if venue == "TWSE" else (
        "SecuritiesCompanyCode", "CompanyName", "Close", "Change")
    code, name, close, delta = fields
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = text_field(row.get(code), 12)
        day = _table_day(row.get("Date"))
        if not MARKETS["TW"].fullmatch(symbol) or day is None:
            continue
        name_value = text_field(row.get(name), 80) or symbol
        price = _positive(row.get(close))
        difference = _number(row.get(delta))
        change = _change(price, price - difference) if price is not None and difference is not None else None
        card = Card(Item("TW", symbol, name_value, "TWD"), "收盤價" if price is not None else "尚無收盤價",
                    price, change, day=day, source=venue)
        if symbol not in result or day >= result[symbol].day:
            result[symbol] = card
    if not result:
        raise QuoteError(f"{venue} 無法辨識收盤欄位")
    return result


class OfficialCloses:
    def __init__(self, get=official_json):
        self.get = get
        self.lock = Lock()
        self.next_fetch = 0.0
        self.tables = {}
        self.errors = {}

    def read(self):
        with self.lock:
            if monotonic() >= self.next_fetch:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = {pool.submit(self.get, url): venue for venue, url in EXCHANGES.items()}
                    for future in as_completed(futures):
                        venue = futures[future]
                        try:
                            self.tables[venue] = _from_close_table(future.result(), venue)
                            self.errors.pop(venue, None)
                        except QuoteError as error:
                            self.errors[venue] = str(error)
                self.next_fetch = monotonic() + (45 if self.errors else 300)
            return dict(self.tables), dict(self.errors)


class KrakenFeed:
    def __init__(self, connect=None):
        self.connect = connect
        self.lock = Lock()
        self.ready = Event()
        self.changed = Event()
        self.stopping = Event()
        self.symbols = ()
        self.catalog = {}
        self.trades = {}
        self.changes = {}
        self.fresh_trades = set()
        self.fresh_changes = set()
        self.worker = None
        self.state = "Kraken 連線中"

    def configure(self, items):
        symbols = tuple(sorted(item.symbol for item in items if item.market == "KRAKEN"))
        with self.lock:
            if symbols != self.symbols:
                self.symbols = symbols
                self.changed.set()

    def start(self):
        if self.worker is None:
            self.worker = Thread(target=self._run, name="boboView Kraken", daemon=True)
            self.worker.start()

    def stop(self):
        self.stopping.set()
        self.changed.set()

    def item(self, symbol):
        self.ready.wait(7)
        with self.lock:
            if not self.ready.is_set():
                raise QuoteError(self.state)
            pair = self.catalog.get(symbol)
            if pair is None:
                raise QuoteError("Kraken 不支援此交易對")
            base, quote = pair
        return Item("KRAKEN", symbol, COIN_NAMES.get(base, base), quote)

    def cards(self, items):
        result = {}
        with self.lock:
            for item in items:
                symbol = item.symbol
                if self.ready.is_set() and symbol not in self.catalog:
                    result[item] = "Kraken 不支援此交易對"
                elif symbol in self.fresh_trades:
                    stamp, _, price = self.trades[symbol]
                    change = self.changes.get(symbol) if symbol in self.fresh_changes else None
                    result[item] = Card(item, "最新成交", price, change, stamp)
                elif symbol in self.trades:
                    stamp, _, price = self.trades[symbol]
                    result[item] = Card(item, "更新中斷", price, self.changes.get(symbol), stamp)
                else:
                    result[item] = self.state if self.state != "Kraken 已連線" else "等候 Kraken 成交"
        return result

    @staticmethod
    def _subscribe(socket, channel, symbols=None):
        params = {"channel": channel, "snapshot": True}
        if symbols is not None:
            params["symbol"] = list(symbols)
        socket.send(json.dumps({"method": "subscribe", "params": params}))

    def _message(self, message, symbols):
        if not isinstance(message, dict):
            return
        channel = message.get("channel")
        rows = message.get("data")
        with self.lock:
            if channel == "instrument" and isinstance(rows, dict) and isinstance(rows.get("pairs"), list):
                if message.get("type") == "snapshot":
                    self.catalog.clear()
                for row in rows["pairs"]:
                    if not isinstance(row, dict):
                        continue
                    symbol = text_field(row.get("symbol"), 26)
                    if MARKETS["KRAKEN"].fullmatch(symbol):
                        self.catalog[symbol] = tuple(symbol.split("/"))
                self.ready.set()
            if channel not in ("ticker", "trade") or not isinstance(rows, list):
                return
            for row in rows:
                if not isinstance(row, dict):
                    continue
                symbol = row.get("symbol")
                if symbol not in symbols:
                    continue
                if channel == "ticker":
                    change = _number(row.get("change_pct"))
                    if change is not None:
                        self.changes[symbol] = change
                        self.fresh_changes.add(symbol)
                else:
                    time, price = _stamp(row.get("timestamp")), _positive(row.get("price"))
                    trade_id = row.get("trade_id", 0)
                    if time is None or price is None or type(trade_id) is not int:
                        continue
                    previous = self.trades.get(symbol)
                    if previous is None or (time, trade_id) >= previous[:2]:
                        self.trades[symbol] = (time, trade_id, price)
                        self.fresh_trades.add(symbol)

    def _run(self):
        try:
            from websocket import WebSocketException, WebSocketTimeoutException, create_connection
        except ImportError:
            with self.lock:
                self.state = "缺少 websocket-client"
            return
        connect = self.connect or create_connection
        backoff = 1
        while not self.stopping.is_set():
            self.changed.clear()
            with self.lock:
                symbols = self.symbols
                self.fresh_trades.clear()
                self.fresh_changes.clear()
            socket = None
            connected_at = monotonic()
            try:
                socket = connect(KRAKEN, timeout=6)
                socket.settimeout(1)
                self._subscribe(socket, "instrument")
                subscribed = False
                received_at = monotonic()
                while not self.stopping.is_set() and not self.changed.is_set():
                    try:
                        payload = socket.recv()
                    except (TimeoutError, WebSocketTimeoutException):
                        if monotonic() - received_at > 15:
                            raise QuoteError("Kraken 串流逾時") from None
                        continue
                    if not payload:
                        raise QuoteError("Kraken 連線中斷")
                    received_at = monotonic()
                    message = json.loads(payload, parse_float=Decimal)
                    self._message(message, symbols)
                    if not subscribed and isinstance(message, dict) and message.get("success") is False:
                        raise QuoteError("Kraken 無法訂閱交易對清單")
                    if not subscribed and isinstance(message, dict) and message.get("channel") == "instrument":
                        with self.lock:
                            active = [symbol for symbol in symbols if symbol in self.catalog]
                            self.state = "Kraken 已連線"
                        if active:
                            self._subscribe(socket, "ticker", active)
                            self._subscribe(socket, "trade", active)
                        subscribed = True
            except (OSError, ValueError, WebSocketException) as error:
                with self.lock:
                    if isinstance(error, ssl.SSLCertVerificationError):
                        self.state = "Kraken 憑證驗證失敗"
                    elif getattr(error, "status_code", None) == 429:
                        self.state = "Kraken 達到連線額度限制（HTTP 429）"
                    else:
                        self.state = "Kraken 連線中斷"
            finally:
                if socket is not None:
                    try:
                        socket.close(timeout=1)
                    except (OSError, WebSocketException):
                        pass
                with self.lock:
                    self.fresh_trades.clear()
                    self.fresh_changes.clear()
            if self.changed.is_set():
                continue
            if monotonic() - connected_at >= 20:
                backoff = 1
            self.changed.wait(backoff)
            backoff = min(60, backoff * 2)


def _alpaca_card(item, snapshot):
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    trade = snapshot.get("latestTrade")
    trade = trade if isinstance(trade, dict) else {}
    price, stamp = _positive(trade.get("p")), _stamp(trade.get("t"))
    if price is None or stamp is None:
        return "IEX 尚無成交"
    daily = snapshot.get("dailyBar")
    previous = snapshot.get("prevDailyBar")
    change = None
    if isinstance(daily, dict) and isinstance(previous, dict):
        current_time, previous_time = _stamp(daily.get("t")), _stamp(previous.get("t"))
        try:
            eastern = ZoneInfo("America/New_York")
        except ZoneInfoNotFoundError:
            eastern = None
        if eastern is not None and current_time and previous_time:
            trade_day, current_day, previous_day = (
                value.astimezone(eastern).date() for value in (stamp, current_time, previous_time)
            )
            if current_day == trade_day and timedelta(0) < current_day - previous_day <= timedelta(days=7):
                change = _change(price, previous.get("c"))
    return Card(item, "IEX 行情", price, change, stamp)


class Providers:
    def __init__(self, key="", delayed=False, *, alpaca_key="", alpaca_secret="", get=_json_get,
                 official=official_json, kraken=None):
        self.key = key.strip()
        self.delayed = delayed
        self.get = get
        self.official = OfficialCloses(official)
        self.kraken = kraken or KrakenFeed()
        self.alpaca_headers = ({"APCA-API-KEY-ID": alpaca_key.strip(), "APCA-API-SECRET-KEY": alpaca_secret.strip()}
                               if alpaca_key.strip() and alpaca_secret.strip() else {})
        self.calendar_lock = Lock()
        self.calendar_day = None
        self.calendar_sessions = ()
        self.tw_mode = "官方收盤（缺少富果金鑰）" if not self.key else "富果盤中待更新"
        self.us_mode = "IEX 行情待更新" if self.alpaca_headers else "缺少 Alpaca 金鑰"

    def start(self, items):
        self.kraken.configure(items)
        self.kraken.start()

    def stop(self):
        self.kraken.stop()

    def configure(self, items):
        self.kraken.configure(items)

    def modes(self):
        with self.kraken.lock:
            return {"TW": self.tw_mode, "US": self.us_mode, "KRAKEN": self.kraken.state}

    def test_source(self, market):
        def outcome(error):
            return {401: "認證失敗（HTTP 401）", 403: "認證或行情權限不足（HTTP 403）",
                    429: "達到供應商查詢額度限制（HTTP 429）"}.get(error.code, str(error))

        if market == "TW":
            item = Item("TW", "2330", "台積電", "TWD")
            try:
                card = self._fugle_quote(item, datetime.now(TAIPEI))
            except QuoteError as error:
                result = ["富果 · " + outcome(error)]
                tables, errors = self.official.read()
                for venue, symbol in (("TWSE", "2330"), ("TPEx", "6488")):
                    card = tables.get(venue, {}).get(symbol)
                    if venue in errors:
                        result.append(f"{venue} · {errors[venue]}")
                    elif card and card.price is not None and card.day:
                        result.append(f"{venue} · {symbol} 收盤價 · {card.day:%Y/%m/%d}")
                    else:
                        result.append(f"{venue} · 尚無 {symbol} 收盤價")
                return "\n".join(result)
            return f"富果 · 2330 {card.status} {card.price} TWD · {card.time.astimezone(TAIPEI):%m/%d %H:%M}"
        if market == "US":
            if not self.alpaca_headers:
                return "Alpaca · 未設定完整的 Key ID 與 Secret Key"
            symbols = ("AAPL", "NVDA")
            try:
                data = self.get(ALPACA + "?" + urlencode({"symbols": ",".join(symbols), "feed": "iex"}),
                                self.alpaca_headers)
            except QuoteError as error:
                return "Alpaca · " + outcome(error)
            if not isinstance(data, dict):
                return "Alpaca · 供應商回應格式錯誤"
            cards = [_alpaca_card(Item("US", symbol, symbol, "USD"), data.get(symbol)) for symbol in symbols]
            return "\n".join(f"{card.item.symbol} · {card.status}"
                             + (f" {card.price} USD · {card.time.astimezone(TAIPEI):%m/%d %H:%M}"
                                if card.price is not None and card.time else "") for card in cards)
        item = Item("KRAKEN", "BTC/USD", "比特幣", "USD")
        self.start([item])
        try:
            deadline = monotonic() + 12
            while monotonic() < deadline:
                card = self.kraken.cards([item])[item]
                if isinstance(card, Card) and card.price is not None and card.change is not None:
                    return f"Kraken · BTC/USD {card.price} USD · {card.time.astimezone(TAIPEI):%m/%d %H:%M}"
                state = self.modes()["KRAKEN"]
                if any(word in state for word in ("缺少", "憑證", "額度")):
                    return state
                self.kraken.stopping.wait(0.2)
            return self.modes()["KRAKEN"] + " · 未在測試時間內收到成交與 24 小時漲跌幅"
        finally:
            self.stop()

    def _tw(self, route, symbol, query=""):
        if not self.key:
            raise QuoteError("缺少富果金鑰")
        data = self.get(FUGLE + route + "/" + symbol + query, {"X-API-KEY": self.key})
        if not isinstance(data, dict) or data.get("symbol") != symbol:
            raise QuoteError("富果查無此代號")
        return data

    def intraday(self, item, now=None):
        pattern = MARKETS.get(item.market)
        if pattern is None or not pattern.fullmatch(item.symbol):
            raise QuoteError("找不到代號或交易對")
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if item.market == "US":
            return self._us_intraday(item.symbol, now)
        if item.market == "KRAKEN":
            return self._kraken_intraday(item.symbol, now)
        data = self._tw("candles", item.symbol, "?timeframe=1")
        day, rows = _table_day(data.get("date")), data.get("data")
        if day is None or not isinstance(rows, list):
            raise QuoteError("供應商回應格式錯誤")
        points = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            stamp, price = _stamp(row.get("date")), _positive(row.get("close"))
            if stamp is not None and price is not None and stamp.astimezone(TAIPEI).date() == day:
                points[stamp.astimezone(TAIPEI)] = price
        if len(points) < 2:
            raise QuoteError("分時資料不足")
        return Intraday(day, tuple(sorted(points.items())))

    def _us_sessions(self, today, eastern):
        with self.calendar_lock:
            if self.calendar_day == today:
                return self.calendar_sessions
            query = urlencode({"start": today - timedelta(days=14), "end": today + timedelta(days=7)})
            rows = self.get(ALPACA_CALENDAR + "?" + query, self.alpaca_headers)
            if not isinstance(rows, list):
                raise QuoteError("供應商回應格式錯誤")
            sessions = []
            try:
                for row in rows:
                    day = date.fromisoformat(row["date"])
                    opening = datetime.combine(day, time.fromisoformat(row["open"]), eastern)
                    closing = datetime.combine(day, time.fromisoformat(row["close"]), eastern)
                    if opening >= closing:
                        raise ValueError
                    sessions.append((opening, closing))
            except (KeyError, TypeError, ValueError):
                raise QuoteError("供應商回應格式錯誤") from None
            self.calendar_day = today
            self.calendar_sessions = tuple(sorted(sessions))
            return self.calendar_sessions

    def _us_intraday(self, symbol, now):
        if not self.alpaca_headers:
            raise QuoteError("缺少 Alpaca 金鑰")
        try:
            eastern = ZoneInfo("America/New_York")
        except ZoneInfoNotFoundError:
            raise QuoteError("請在 Windows 安裝 tzdata") from None
        today = now.astimezone(eastern).date()
        sessions = self._us_sessions(today, eastern)
        session = next(((opening, closing) for opening, closing in reversed(sessions) if opening <= now), None)
        if session is None:
            raise QuoteError("查無美股交易時段")
        opening, closing = session
        boundary = _chart_boundary(now)
        cutoff = min(boundary, closing)
        if now < closing:
            refresh_at = min(boundary + CHART_INTERVAL, closing)
        else:
            tomorrow = datetime.combine(today + timedelta(days=1), time.min, eastern)
            refresh_at = next((start for start, _ in sessions if start > now), tomorrow)
        points = {}
        if cutoff >= opening + CHART_INTERVAL:
            query = {"symbols": symbol, "feed": "iex", "timeframe": "5Min",
                     "start": opening.astimezone(timezone.utc).isoformat(),
                     "end": (cutoff - CHART_INTERVAL).astimezone(timezone.utc).isoformat()}
            pages = 1
            while True:
                payload = self.get(ALPACA_BARS + "?" + urlencode(query), self.alpaca_headers)
                if not isinstance(payload, dict) or not isinstance(payload.get("bars"), dict):
                    raise QuoteError("供應商回應格式錯誤")
                bars = payload["bars"]
                if bars.keys() - {symbol} or not isinstance(bars.get(symbol, []), list):
                    raise QuoteError("供應商回應格式錯誤")
                for row in bars.get(symbol, []):
                    if not isinstance(row, dict):
                        continue
                    stamp, price = _stamp(row.get("t")), _positive(row.get("c"))
                    if stamp is None or price is None or not opening <= stamp < cutoff:
                        continue
                    end = stamp + CHART_INTERVAL
                    if end <= cutoff and not (stamp - opening) % CHART_INTERVAL:
                        points[end.astimezone(eastern)] = price
                token = payload.get("next_page_token")
                if not token:
                    break
                # A regular session contains at most 78 bars per symbol.
                if not isinstance(token, str) or token == query.get("page_token") or pages >= 78:
                    raise QuoteError("供應商回應格式錯誤")
                query["page_token"] = token
                pages += 1
        return Intraday(opening.date(), tuple(sorted(points.items())), opening, closing, refresh_at, now < closing)

    def _kraken_intraday(self, symbol, now):
        end = _chart_boundary(now)
        start = end - timedelta(days=1)
        first_stamp, end_stamp = int(start.timestamp()), int(end.timestamp())
        query = urlencode({"pair": symbol, "assetVersion": 1, "interval": 5, "since": first_stamp})
        payload = self.get(KRAKEN_OHLC + "?" + query, None)
        if not isinstance(payload, dict) or not isinstance(payload.get("error"), list):
            raise QuoteError("供應商回應格式錯誤")
        errors = payload["error"]
        if errors:
            if any("rate limit" in str(error).lower() or "throttled" in str(error).lower() for error in errors):
                raise QuoteError("供應商查詢過於頻繁", 429)
            if "EQuery:Unknown asset pair" in errors:
                raise QuoteError("Kraken 不支援此交易對")
            raise QuoteError("供應商暫時無法提供資料")
        result = payload.get("result")
        if not isinstance(result, dict) or set(result) - {"last"} != {symbol} or not isinstance(result[symbol], list):
            raise QuoteError("走勢標的與請求不符")
        points = {}
        step = int(CHART_INTERVAL.total_seconds())
        for row in result[symbol][:-1]:  # The API always includes the in-progress candle last.
            if not isinstance(row, list) or len(row) < 5 or type(row[0]) is not int:
                continue
            stamp, price = row[0], _positive(row[4])
            if first_stamp <= stamp <= end_stamp - step and stamp % step == 0 and price is not None:
                points[datetime.fromtimestamp(stamp + step, TAIPEI)] = price
        if not points:
            raise QuoteError("分時資料不足")
        return Intraday(end.astimezone(TAIPEI).date(), tuple(sorted(points.items())),
                        start.astimezone(TAIPEI), end.astimezone(TAIPEI), end + CHART_INTERVAL)

    def _official_symbol(self, symbol, reason):
        tables, errors = self.official.read()
        match = next((table[symbol] for table in tables.values() if symbol in table), None)
        self.tw_mode = f"官方收盤（{reason}）" + (" · 部分來源中斷" if errors else "")
        if match is not None:
            return match.item
        if errors:
            raise QuoteError(f"{reason}；官方收盤查詢未完成")
        raise QuoteError("官方上市／上櫃收盤表找不到代號")

    def validate(self, market, symbol):
        if market == "TW":
            try:
                data = self._tw("ticker", symbol)
                self._tw("quote", symbol)
            except QuoteError as error:
                return self._official_symbol(symbol, str(error))
            currency = text_field(data.get("tradingCurrency"), 8).upper() or "TWD"
            return Item(market, symbol, text_field(data.get("name"), 80) or symbol,
                        "TWD" if currency in ("NTD", "NT$") else currency)
        if market == "US":
            name = US_NAMES.get(symbol, symbol)
            if self.alpaca_headers:
                asset = self.get(ALPACA_ASSETS + symbol, self.alpaca_headers)
                if not isinstance(asset, dict) or asset.get("class") != "us_equity" or asset.get("symbol") != symbol:
                    raise QuoteError("Alpaca 查無此美股或 ETF")
                name = text_field(asset.get("name"), 80) or name
            return Item("US", symbol, name, "USD")
        return self.kraken.item(symbol)

    def _fugle_quote(self, item, now):
        data = self._tw("quote", item.symbol)
        trade = data.get("lastTrade")
        trade = trade if isinstance(trade, dict) else {}
        closed = data.get("isClose") is True and data.get("isDelayedClose") is not True
        price = _positive(data.get("closePrice")) if closed else _positive(trade.get("price"))
        stamp = _fugle_time(data.get("closeTime") if closed else trade.get("time"))
        if price is None or stamp is None:
            raise QuoteError("富果尚無成交行情")
        status = ("休市" if now.weekday() >= 5 and stamp.astimezone(TAIPEI).date() < now.date()
                  else "已收盤") if closed else "盤中" if data.get("isOpen") is True else "最新成交"
        delayed = self.delayed or data.get("isDelayed") is True
        return Card(item, "延遲" if delayed else status, price,
                    _change(price, data.get("previousClose")), stamp, delayed)

    def _tw_cards(self, items, now):
        def fetch(item):
            try:
                return self._fugle_quote(item, now)
            except QuoteError as error:
                return str(error)

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = dict(zip(items, pool.map(fetch, items)))
        fallback = {item: value for item, value in results.items() if isinstance(value, str)}
        if not fallback:
            self.tw_mode = "富果盤中／收盤" + ("（延遲）" if self.delayed else "")
            return results
        tables, errors = self.official.read()
        reasons = "、".join(dict.fromkeys(fallback.values()))
        self.tw_mode = ("部分使用" if len(fallback) < len(items) else "") + f"官方收盤（{reasons}）"
        if errors:
            self.tw_mode += " · 官方來源部分或全部中斷"
        for item, reason in fallback.items():
            for venue, table in tables.items():
                if item.symbol in table:
                    card = table[item.symbol]
                    if card.price is None:
                        results[item] = "官方收盤更新中斷" if venue in errors else card.status
                    else:
                        results[item] = replace(card, status="收盤價・更新中斷") if venue in errors else card
                    break
            else:
                results[item] = "官方收盤更新中斷" if errors else "官方尚無此股收盤" if not self.key else reason
        return results

    def _us_cards(self, items):
        if not self.alpaca_headers:
            self.us_mode = "缺少 Alpaca 金鑰"
            return dict.fromkeys(items, self.us_mode)
        query = urlencode({"symbols": ",".join(item.symbol for item in items), "feed": "iex"})
        try:
            rows = self.get(ALPACA + "?" + query, self.alpaca_headers)
            if not isinstance(rows, dict):
                raise QuoteError("供應商回應格式錯誤")
        except QuoteError as error:
            self.us_mode = "Alpaca：" + str(error)
            return dict.fromkeys(items, self.us_mode)
        self.us_mode = "IEX 行情"
        return {item: _alpaca_card(item, rows.get(item.symbol)) for item in items}

    def updates(self, items, now):
        by_market = {market: [item for item in items if item.market == market] for market in MARKETS}
        if by_market["KRAKEN"]:
            yield self.kraken.cards(by_market["KRAKEN"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = []
            if by_market["TW"]:
                futures.append(pool.submit(self._tw_cards, by_market["TW"], now))
            if by_market["US"]:
                futures.append(pool.submit(self._us_cards, by_market["US"]))
            for future in as_completed(futures):
                yield future.result()
