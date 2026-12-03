"""Watchlist, public quote adapters, and Kobo snapshot rendering."""

from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_CEILING
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread
from typing import Optional

from .boboview_sources import (
    CHART_INTERVAL, Card, Intraday, Item, MARKETS, PriceRule, Providers, QuoteError, TAIPEI, _positive, text_field,
)
from .i18n import EN, LANGUAGES, ZH, localized_asset, market_text, tr
from .kobo_fullscreen import PETS, SIZE, _button, _font, _monochrome, _sprite_luminance
from .kobo_ui import ROOT

MARKET_FRAME_ASSETS = ("boboview-demo.pbm", "boboview-empty.pbm", "boboview-offline.pbm")
MARKET_WALK_ASSET = "boboview-walk.pbm"
DETAIL_ASSETS = ("boboview-detail-loading.pbm", "boboview-detail-offline.pbm")
MARKET_ASSETS = (*MARKET_FRAME_ASSETS, *DETAIL_ASSETS, MARKET_WALK_ASSET)
SETTINGS = Path(__file__).with_name("boboview_settings.html")


def selections(raw):
    if not isinstance(raw, list) or len(raw) > 6:
        raise QuoteError("自選清單最多六檔。")
    result = []
    for row in raw:
        if not isinstance(row, dict):
            raise QuoteError("自選項目格式錯誤。")
        market = text_field(row.get("market"), 32)
        if market == "COINBASE":
            market = "KRAKEN"
        symbol = text_field(row.get("symbol"), 40).upper()
        if market == "KRAKEN":
            symbol = symbol.replace("-", "/")
        if market not in MARKETS or not MARKETS[market].fullmatch(symbol):
            raise QuoteError("請輸入有效的標的，例如台股 2330、美股 AAPL 或 Kraken BTC/USD。")
        key = (market, symbol)
        if key in result:
            raise QuoteError(f"{symbol} 已在清單中。")
        result.append(key)
    return tuple(result)


def price_rule(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.get("operator") not in ("gte", "lte"):
        raise QuoteError("到價條件格式錯誤。")
    value = raw.get("price")
    if not isinstance(value, str) or len(value) > 40 or not value.strip():
        raise QuoteError("請輸入有效的正數到價價格。")
    price = _positive(value)
    if price is None:
        raise QuoteError("請輸入有效的正數到價價格。")
    return PriceRule(raw["operator"], format(price, "f"))


def item_payload(item):
    result = asdict(item)
    if result["alert"] is None:
        del result["alert"]
    return result


def item_key(item):
    return item.market, item.symbol


@dataclass(frozen=True)
class PriceObservation:
    stamp: datetime
    met: bool
    triggered: datetime = None


def observe_price(previous, card, now):
    rule, stamp = card.item.alert, card.time
    maximum_age = timedelta(minutes=45 if card.delayed else 10)
    if (not rule or not stamp or stamp.tzinfo is None or card.day is not None or
            card.status not in {"盤中", "延遲", "最新成交", "IEX 行情", "已收盤"} or
            card.price is None or _positive(card.price) is None or
            not timedelta(seconds=-30) <= now - stamp <= maximum_age or
            (previous and stamp <= previous.stamp)):
        return previous
    threshold = Decimal(rule.price)
    met = card.price >= threshold if rule.operator == "gte" else card.price <= threshold
    triggered = previous.triggered if previous and previous.met and met else (
        stamp if previous and not previous.met and met else None)
    return PriceObservation(stamp, met, triggered)


def _fit(draw, value, width, maximum, minimum):
    for size in range(maximum, minimum - 1, -1):
        font = _font(size)
        if draw.textlength(value, font=font) <= width:
            return value, font
    while value and draw.textlength(value + "…", font=font) > width:
        value = value[:-1]
    return value + "…", font


def _price_label(price):
    if price is None:
        return "—"
    whole, _, fractional = format(price, ",f").partition(".")
    return whole + "." + fractional.rstrip("0").ljust(2, "0")


@lru_cache(maxsize=1)
def _art():
    from PIL import Image

    icon = ROOT.parents[1] / "kobo-native" / "bobocoding-mouse.png"
    logo = Image.open(icon).convert("RGBA")
    logo = logo.crop(logo.getbbox())
    logo.thumbnail((52, 52), Image.Resampling.LANCZOS)
    sprite = Image.open(ROOT / "pets" / PETS[1] / "idle.png").convert("RGBA")
    sprite = sprite.crop(sprite.getbbox())
    sprite.thumbnail((44, 32), Image.Resampling.NEAREST)
    return logo, sprite


def _status_text(card, now, language):
    if "中斷" in card.status:
        status = "更新中斷"
    elif card.price is None:
        status = "等候報價" if "等候" in card.status else "未取價"
    elif card.day or card.status in ("已收盤", "休市", "收盤價"):
        status = "收盤"
    elif card.delayed:
        status = "延遲"
    else:
        status = {"最新成交": "最近成交", "IEX 行情": "IEX 成交"}.get(card.status, card.status)
    stamp = None
    if card.day is not None:
        stamp = card.day.strftime("%m/%d")
    elif card.time is not None:
        local = card.time.astimezone(TAIPEI)
        stamp = local.strftime("%m/%d" if status == "收盤" else "%H:%M" if local.date() == now else "%m/%d %H:%M")
    return " · ".join(filter(None, (market_text(language, status), stamp)))


def _alert_badge(draw, x, y, language):
    draw.rounded_rectangle((x - 52, y, x, y + 27), 3, fill=0)
    draw.text((x - 26, y + 13), tr(language, "到價"), font=_font(15), fill=255, anchor="mm")


def _draw_card(draw, box, card, now, language, triggered=None):
    x, y, right, bottom = box
    draw.rounded_rectangle((x, y, right - 1, bottom - 1), 6, outline=0, width=1)
    if card is None:
        draw.text(((x + right) // 2, (y + bottom) // 2), tr(language, "未設定"),
                  font=_font(23), fill=0, anchor="mm")
        return
    left = x + 16
    width = right - left - 16
    symbol = card.item.symbol
    badge_inline = triggered and draw.textlength(symbol, font=_font(16)) <= width - 61
    header_right = right - (76 if badge_inline else 16)
    if triggered:
        _alert_badge(draw, right - 16, y + (15 if badge_inline else 47), language)
    symbol, font = _fit(draw, symbol, header_right - left - 2, 25, 12)
    draw.text((left, y + 17), symbol, font=font, fill=0, anchor="lt", stroke_width=1)
    label_left = left + int(draw.textlength(symbol, font=font)) + 10
    name = tr(language, card.item.name)
    if header_right - label_left >= 37:
        name, font = _fit(draw, name, header_right - label_left, 17, 15)
        draw.text((label_left, y + 22), name, font=font, fill=0, anchor="lt")
    elif name:
        name, font = _fit(draw, name, width - (60 if triggered and not badge_inline else 0), 15, 15)
        draw.text((left, y + 46), name, font=font, fill=0, anchor="lt")
    price, font = _fit(draw, _price_label(card.price), width - 3, 45, 12)
    draw.text((left, y + 99), price, font=font, fill=0, anchor="ls", stroke_width=1)
    draw.text((left, y + 110), card.item.currency, font=_font(17), fill=0, anchor="lt")
    change = "—" if card.change is None else f"{card.change:+.2f}%"
    change, font = _fit(draw, change, 145, 22, 14)
    draw.text((left, y + 137), change, font=font, fill=0, anchor="lt")
    change_end = left + int(draw.textlength(change, font=font)) + 10
    draw.text((change_end, y + 140), tr(language, "近 24 小時" if card.item.market == "KRAKEN" else "較昨收"),
              font=_font(16), fill=0, anchor="lt")
    draw.line((left, y + 166, right - 16, y + 166), fill=0)
    status, font = _fit(draw, _status_text(card, now, language), width, 17, 14)
    draw.text((left, y + 180), status, font=font, fill=0, anchor="lt")


def _market_header(image, draw, language, detail=False):
    logo, _ = _art()
    image.paste(logo.convert("L"), (29, 30), logo.getchannel("A"))
    draw.text((91, 55), "boboView", font=_font(41), fill=0, anchor="lm", stroke_width=1)
    _button(draw, (464, 34, 608, 80), tr(language, "← 六卡總覽" if detail else "← 返回桌寵"))
    draw.line((24, 105, 608, 105), fill=0, width=2)


def _market_pbm(image):
    buffer = BytesIO()
    _monochrome(image).save(buffer, format="PPM")
    return buffer.getvalue()


def snapshot_pbm(cards=(), *, demo=False, offline=False, now=None, language=ZH, triggers=None):
    from PIL import Image, ImageDraw

    today = (now or datetime.now(TAIPEI)).astimezone(TAIPEI).date()
    image = Image.new("L", SIZE, 255)
    draw = ImageDraw.Draw(image)
    _, pet = _art()
    _market_header(image, draw, language)
    for index in range(6):
        left = 24 + index % 2 * 304
        top = 120 + index // 2 * 228
        _draw_card(draw, (left, top, left + 280, top + 210),
                   cards[index] if index < len(cards) else None, today, language,
                   (triggers or {}).get(index))
    image.paste(_sprite_luminance(pet, PETS[1]), (25, 802), pet.getchannel("A"))
    if demo:
        draw.text((328, 819), tr(language, "示意行情"), font=_font(18), fill=0, anchor="lm")
    draw.text((604, 819), tr(language, "區網離線" if offline else "台灣時間 · 每 60 秒檢查"),
              font=_font(17), fill=0, anchor="rm")
    return _market_pbm(image)


def _axis_price(value):
    return format(value.normalize(), ",f")


def _market_chart(draw, chart, rule, triggered, *, rolling=False):
    left, top, right, bottom = (112, 394, 586, 641) if chart.start else (112, 385, 586, 654)
    points = chart.points
    first = chart.start or points[0][0]
    last = chart.end or points[-1][0]
    low, high = min(value for _, value in points), max(value for _, value in points)
    if high == low:
        pad = low * Decimal("0.001") if chart.start else max(low * Decimal("0.001"), Decimal("0.0001"))
        low, high = max(Decimal(0), low - pad), high + pad
    raw_step = (high - low) / 4
    magnitude = Decimal(10) ** raw_step.adjusted()
    step = next(value * magnitude for value in (1, 2, 5, 10) if value * magnitude >= raw_step)
    low = low // step * step
    high = (high / step).to_integral_value(rounding=ROUND_CEILING) * step
    ticks = int((high - low) / step)
    span = (last - first).total_seconds()

    def x(stamp):
        return left + round((right - left) * (stamp - first).total_seconds() / span)

    def y(price):
        return bottom - round((bottom - top) * (price - low) / (high - low))

    draw.line((left, top, left, bottom, right, bottom), fill=0)
    threshold = Decimal(rule.price) if rule else None
    marker = y(threshold) if threshold is not None and low <= threshold <= high else None
    for index in range(ticks + 1):
        price = low + step * index
        row = y(price)
        label, font = _fit(draw, _axis_price(price), left - 35, 16, 13)
        draw.text((left - 13, row), label, font=font, fill=0, anchor="rm")
        if index and (marker is None or abs(marker - row) >= 9):
            for col in range(left + 3, right, 6):
                draw.point((col, row), fill=0)
    axis_steps = 4 if rolling else 3
    for index in range(axis_steps + 1):
        stamp = first + (last - first) * (index / axis_steps)
        if index in (0, axis_steps) or span >= 240:
            # Keep session endpoints exact and align intermediate labels to bars.
            if chart.start and not rolling and index not in (0, axis_steps):
                stamp = first + round((stamp - first) / CHART_INTERVAL) * CHART_INTERVAL
            label = stamp.strftime("%H:%M")
            if rolling and index in (0, axis_steps):
                label = stamp.strftime("%m/%d %H:%M")
            col, font = x(stamp), _font(17)
            if chart.start:
                draw.line((col, bottom, col, bottom + 4), fill=0)
            edge = round(draw.textlength(label, font=font) / 2)
            draw.text((min(col, 596 - edge), bottom + 12), label, font=font, fill=0, anchor="mt")
    if rolling:
        midnight = datetime.combine(last.date(), time.min, TAIPEI)
        col = x(midnight)
        for row in range(top, bottom, 6):
            draw.point((col, row), fill=0)
        label, font = midnight.strftime("%m/%d 00:00"), _font(15)
        edge = round(draw.textlength(label, font=font) / 2)
        draw.text((min(col, 596 - edge), bottom + 37), label, font=font, fill=0, anchor="mt")
    if marker is not None:
        for col in range(left + 2, right, 10):
            draw.line((col, marker, min(col + 4, right), marker), fill=0, width=2)
    for previous, current in zip(points, points[1:]):
        if current[0] - previous[0] <= CHART_INTERVAL:
            draw.line((x(previous[0]), y(previous[1]), x(current[0]), y(current[1])), fill=0, width=3)
    for index, (stamp, price) in enumerate(points):
        if (index == len(points) - 1 or
                ((index == 0 or stamp - points[index - 1][0] > CHART_INTERVAL) and
                 (index + 1 == len(points) or points[index + 1][0] - stamp > CHART_INTERVAL))):
            col, row = x(stamp), y(price)
            draw.ellipse((col - 2, row - 2, col + 2, row + 2), fill=0)
    if marker is not None and triggered and points[0][0] <= triggered <= points[-1][0]:
        col, row = x(triggered), marker
        draw.ellipse((col - 5, row - 5, col + 5, row + 5), outline=0, fill=255, width=2)


def _draw_detail_chart(draw, item, chart, notice, triggered, today, language):
    if item.market == "TW":
        title = tr(language, "今日走勢") if chart is None or chart.day == today else tr(language, "分時走勢") + f" · {chart.day:%Y/%m/%d}"
    else:
        title = tr(language, "分時走勢")
        if item.market == "US" and chart:
            title += f" · {chart.day:%Y/%m/%d}"
        subtitle = "正規盤 · IEX · 美東時間" if item.market == "US" else "近 24 小時 · 台北時間"
        draw.text((40, 369), tr(language, subtitle), font=_font(17), fill=0, anchor="lm")
    draw.text((40, 341), title, font=_font(24), fill=0, anchor="lm")
    if chart and chart.points:
        _market_chart(draw, chart, item.alert, triggered, rolling=item.market == "KRAKEN")
        if chart.start:
            last = chart.points[-1][0]
            draw.text((592, 703), tr(language, "區間截至") + f" · {last:%m/%d %H:%M}",
                      font=_font(16), fill=0, anchor="rm")
        if notice or (chart.live and len(chart.points) < 2):
            label = "走勢更新中斷" if notice else "盤中資料累積中"
            draw.text((40, 703), tr(language, label), font=_font(16), fill=0, anchor="lm")
    else:
        if not notice:
            notice = "盤中資料累積中" if chart and chart.live else "分時資料不足"
        message, font = _fit(draw, market_text(language, notice), 520, 22, 17)
        draw.text((316, 501), message, font=font, fill=0, anchor="mm")


@lru_cache(maxsize=32)
def detail_pbm(card=None, chart=None, notice="", triggered=None, *, today=None, language=ZH):
    from PIL import Image, ImageDraw

    image = Image.new("L", SIZE, 255)
    draw = ImageDraw.Draw(image)
    _market_header(image, draw, language, detail=True)
    _, pet = _art()
    image.paste(_sprite_luminance(pet, PETS[1]), (25, 802), pet.getchannel("A"))
    if card is None:
        draw.text((316, 401), tr(language, notice or "載入中"), font=_font(22), fill=0, anchor="mm")
        if notice == "無法取得詳情":
            draw.text((592, 816), tr(language, "更新中斷"), font=_font(16), fill=0, anchor="rm")
        return _market_pbm(image)
    item = card.item
    symbol, font = _fit(draw, item.symbol, 490, 33, 18)
    draw.text((40, 129), symbol, font=font, fill=0, anchor="lt", stroke_width=1)
    name_left = 40 + round(draw.textlength(symbol, font=font)) + 14
    if name_left < 490:
        name, font = _fit(draw, tr(language, item.name), 530 - name_left, 23, 17)
        draw.text((name_left, 135), name, font=font, fill=0, anchor="lt")
    if triggered:
        _alert_badge(draw, 594, 134, language)
    price, font = _fit(draw, _price_label(card.price), 460, 66, 27)
    draw.text((40, 238), price, font=font, fill=0, anchor="ls", stroke_width=1)
    currency_left = 40 + round(draw.textlength(price, font=font)) + 16
    draw.text((currency_left, 232), item.currency, font=_font(24), fill=0, anchor="ls")
    change = "—" if card.change is None else f"{card.change:+.2f}%"
    change, font = _fit(draw, change, 171, 24, 16)
    draw.text((40, 266), change, font=font, fill=0, anchor="lm")
    change_end = 40 + round(draw.textlength(change, font=font)) + 10
    draw.text((change_end, 266), tr(language, "近 24 小時" if item.market == "KRAKEN" else "較昨收"),
              font=_font(17), fill=0, anchor="lm")
    status = _status_text(card, today, language)
    if item.market != "TW" and card.time:
        status = tr(language, "報價") + " · " + status
    status, font = _fit(draw, status, 284, 19, 16)
    draw.text((587, 266), status, font=font, fill=0, anchor="rm")
    draw.line((40, 304, 592, 304), fill=0)
    _draw_detail_chart(draw, item, chart, notice, triggered, today, language)
    draw.line((40, 718, 592, 718), fill=0)
    draw.text((40, 751), tr(language, "到價條件"), font=_font(21), fill=0, anchor="lm")
    condition = "—"
    if item.alert:
        phrase = "{price} {currency} 以上" if item.alert.operator == "gte" else "{price} {currency} 以下"
        condition = tr(language, phrase, price=_price_label(Decimal(item.alert.price)), currency=item.currency)
    condition, font = _fit(draw, condition, 355, 22, 16)
    draw.text((592, 751), condition, font=font, fill=0, anchor="rm")
    if triggered:
        local = triggered.astimezone(TAIPEI)
        date_format = "%H:%M" if local.date() == today else "%m/%d %H:%M"
        draw.text((40, 787), tr(language, "首次到價") + " · " + local.strftime(date_format),
                  font=_font(18), fill=0, anchor="lm")
    footer = "台灣時間" if item.market == "TW" else "報價與到價 · 台北時間"
    draw.text((592, 816), tr(language, footer), font=_font(16), fill=0, anchor="rm")
    return _market_pbm(image)


def build_market_frames(directory, *, languages=LANGUAGES):
    stamp = datetime(2026, 12, 1, 11, 25, tzinfo=TAIPEI)
    rows = (
        ("TW", "2330", "台積電", "TWD", "1025", "1.49", "盤中"),
        ("KRAKEN", "BTC/USD", "比特幣", "USD", "94280.50", "-0.82", "最新成交"),
        ("TW", "0050", "元大台灣50", "TWD", "63.40", "0.63", "盤中"),
        ("KRAKEN", "ETH/USD", "以太幣", "USD", "3285.76", "2.14", "更新中斷"),
        ("US", "AAPL", "Apple", "USD", "248.65", "-0.42", "IEX 行情"),
        ("US", "NVDA", "NVIDIA", "USD", "182.72", "1.26", "IEX 行情"),
    )
    cards = tuple(Card(Item(*row[:4]), row[6], Decimal(row[4]), Decimal(row[5]),
                       stamp.replace(hour=5 if index >= 4 else 11, minute=(24, 25, 24, 18, 0, 0)[index]))
                  for index, row in enumerate(rows))
    for language in languages:
        frames = (snapshot_pbm(cards, demo=True, now=stamp, language=language),
                  snapshot_pbm(language=language),
                  snapshot_pbm(offline=True, language=language))
        for name, frame in zip(MARKET_FRAME_ASSETS, frames):
            file = localized_asset(name) if language == EN else name
            (directory / file).write_bytes(frame)
        for name, notice in zip(DETAIL_ASSETS, ("載入中", "無法取得詳情")):
            file = localized_asset(name) if language == EN else name
            (directory / file).write_bytes(detail_pbm(language=language, notice=notice))
    if ZH in languages:
        _build_market_walk(directory / MARKET_WALK_ASSET)


def _build_market_walk(path):
    from PIL import Image

    from .kobo_bobo_motion import motion_frames

    _, roam = next(motion_frames())
    width, height = 48, 36
    order = (9, 1, 2, 3, 4, 5)
    atlas = Image.new("1", (width, height * len(order)), 1)
    for index, pose in enumerate(order):
        # Use one crop for every pose to keep the feet on the same baseline.
        tile = roam[pose][1].crop((16, 35, 208, 179)).convert("L")
        tile = _monochrome(tile.resize((width, height), Image.Resampling.BOX))
        atlas.paste(tile, (0, index * height))
    atlas.save(path)


class WatchlistConflict(ValueError):
    def __init__(self):
        super().__init__("自選清單已由另一個視窗更新。請重新載入後再儲存。")


class WatchlistFile:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def _exclusive(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a+b") as file:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(file.fileno(), fcntl.LOCK_EX)
            yield

    @staticmethod
    def revision(items):
        data = json.dumps([item_payload(item) for item in items], ensure_ascii=False, sort_keys=True)
        return sha256(data.encode("utf-8")).hexdigest()

    def _read(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return (), False
        except (OSError, ValueError):
            raise QuoteError("無法讀取已儲存的 boboView 清單。") from None
        items = tuple(Item(market, symbol, text_field(row.get("name"), 80) or symbol,
                           text_field(row.get("currency"), 8) or
                           (symbol.split("/")[1] if market == "KRAKEN" else "USD" if market == "US" else "TWD"),
                           price_rule(row.get("alert")))
                      for row, (market, symbol) in zip(raw, selections(raw)))
        legacy = any((row.get("market"), row.get("symbol")) != (item.market, item.symbol)
                     for row, item in zip(raw, items))
        return items, legacy

    def load(self):
        with self._exclusive():
            items, legacy = self._read()
            if legacy:
                self._persist(items)
        return items

    def _persist(self, items):
        temporary = None
        try:
            with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as file:
                temporary = Path(file.name)
                json.dump([item_payload(item) for item in items], file, ensure_ascii=False, indent=2)
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def save(self, raw, providers, revision=None):
        keys = selections(raw)
        alerts = {key: price_rule(row["alert"]) for key, row in zip(keys, raw) if "alert" in row}
        existing = self.load()
        current = self.revision(existing)
        if revision is not None and revision != current:
            raise WatchlistConflict()
        known = {item_key(item): item for item in existing}

        def verify(key):
            try:
                item = known.get(key) or providers.validate(*key)
                return replace(item, alert=alerts[key]) if key in alerts else item
            except QuoteError as error:
                raise QuoteError(f"{key[1]}：{error}") from None

        with ThreadPoolExecutor(max_workers=6) as pool:
            items = tuple(pool.map(verify, keys))
        with self._exclusive():
            if self.revision(self._read()[0]) != current:
                raise WatchlistConflict()
            self._persist(items)
        return items


@dataclass
class CachedChart:
    chart: Optional[Intraday] = None
    future: Optional[Future] = None
    next_fetch: Optional[datetime] = None
    notice: str = ""


class Watchlist:
    def __init__(self, path, providers, *, clock=None):
        self.file = WatchlistFile(path)
        self.providers = providers
        self.lock = Lock()
        self.saving = Lock()
        self.wake = {market: Event() for market in MARKETS}
        self.stopping = Event()
        self.workers = []
        self.quotes = {}
        self.observations = {}
        self.chart_lock = Lock()
        self.chart_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="boboView intraday")
        self.charts = {}
        self.clock = clock or (lambda: datetime.now(TAIPEI))
        self.items = self.file.load()
        self._publish()

    def _publish(self):
        cards = tuple(self.quotes.get(item, Card(item, "等候報價")) for item in self.items)
        triggers = {index: self.observations[item].triggered for index, item in enumerate(self.items)
                    if item in self.observations}
        self.revision = self.file.revision(self.items)
        self.layout_revision = sha256(json.dumps(tuple(map(item_key, self.items))).encode("ascii")).hexdigest()
        now = datetime.now(TAIPEI)
        self.frames = {}
        for language in LANGUAGES:
            body = snapshot_pbm(cards, now=now, language=language, triggers=triggers)
            self.frames[language] = ('"' + sha256(body + self.layout_revision.encode("ascii")).hexdigest() + '"', body)

    def entries(self):
        with self.lock:
            return [item_payload(item) for item in self.items]

    def settings(self):
        with self.lock:
            items = [{**item_payload(item), "status": self.quotes[item].status if item in self.quotes else "等候報價"}
                     for item in self.items]
            revision = self.revision
        return {"items": items, "modes": self.providers.modes(), "revision": revision}

    def activity(self):
        modes = self.providers.modes()
        with self.lock:
            result = {}
            for market, state in modes.items():
                items = [item for item in self.items if item.market == market]
                cards = [self.quotes[item] for item in items if item in self.quotes]
                dates = sorted({f"{card.source} {card.day:%Y/%m/%d}" for card in cards if card.day and card.source})
                result[market] = {"status": state, "count": len(items),
                                  "quoted": sum(card.price is not None and "中斷" not in card.status for card in cards),
                                  "dates": dates}
            return result

    def snapshot(self, language=ZH):
        with self.lock:
            return self.frames[language]

    def overview(self, language=ZH):
        with self.lock:
            return (*self.frames[language], len(self.items), self.layout_revision)

    def _intraday(self, item, now):
        key = item_key(item)
        with self.chart_lock:
            if self.stopping.is_set():
                return None, "無法取得詳情", False
            cached = self.charts.setdefault(key, CachedChart())
            if cached.future is not None and cached.future.done():
                try:
                    chart = cached.future.result()
                    previous = cached.chart
                    if previous and previous.points and previous.start == chart.start and not chart.points:
                        raise QuoteError("分時資料不足")
                except QuoteError as error:
                    cached.notice = str(error)
                    cached.next_fetch = now + timedelta(seconds=60 if error.code == 429 else 30)
                else:
                    cached.chart = chart
                    cached.notice = ""
                    if chart.refresh_at is not None:
                        cached.next_fetch = chart.refresh_at
                cached.future = None
            if cached.future is None and (cached.next_fetch is None or now >= cached.next_fetch):
                cached.future = self.chart_pool.submit(self.providers.intraday, item, now)
                cached.next_fetch = now + timedelta(seconds=55)
            notice = cached.notice
            if cached.chart is None and not notice and cached.future is not None:
                notice = "載入中"
            return cached.chart, notice, cached.future is not None

    def detail(self, slot, revision, language=ZH):
        now = self.clock()
        with self.lock:
            if revision != self.layout_revision or not 0 <= slot < len(self.items):
                return None
            item = self.items[slot]
            card = self.quotes.get(item, Card(item, "等候報價"))
            observed = self.observations.get(item)
            # Submission is nonblocking and the provider runs on the chart executor.
            chart, notice, pending = self._intraday(item, now)
        body = detail_pbm(card, chart, notice, observed.triggered if observed else None,
                          today=now.astimezone(TAIPEI).date(), language=language)
        return '"' + sha256(body).hexdigest() + '"', body, pending

    def _apply_items(self, items):
        with self.lock:
            if items == self.items:
                return
            self.items = items
            known = {item_key(item): quote for item, quote in self.quotes.items()}
            self.quotes = {item: replace(known[item_key(item)], item=item)
                           for item in items if item_key(item) in known}
            self.observations = {item: self.observations[item] for item in items if item in self.observations}
            with self.chart_lock:
                for removed in self.charts.keys() - set(map(item_key, items)):
                    cached = self.charts.pop(removed)
                    if cached.future is not None:
                        cached.future.cancel()
            self._publish()
        self.providers.configure(items)
        for wake in self.wake.values():
            wake.set()

    def save(self, raw, revision=None):
        with self.saving:
            self._apply_items(self.file.save(raw, self.providers, revision))
        return self.entries()

    def _follow_file(self):
        while not self.stopping.wait(0.8):
            try:
                if not self.saving.acquire(blocking=False):
                    continue
                try:
                    self._apply_items(self.file.load())
                finally:
                    self.saving.release()
            except (OSError, QuoteError):
                # Keep serving the last valid list if an external edit is invalid.
                continue

    def refresh(self, market=None):
        with self.lock:
            items = tuple(item for item in self.items if market is None or item.market == market)
        now = datetime.now(TAIPEI)

        for updates in self.providers.updates(items, now):
            with self.lock:
                for item in self.items:
                    if item not in updates:
                        continue
                    update = updates[item]
                    previous = self.quotes.get(item)
                    if isinstance(update, Card):
                        if not (previous and previous.time and update.time and update.time < previous.time):
                            update = replace(update, item=item)
                            self.quotes[item] = update
                            observed = observe_price(self.observations.get(item), update, now)
                            if observed is not None:
                                self.observations[item] = observed
                    elif previous and previous.price is not None:
                        label = "收盤價・更新中斷" if previous.day else (
                            "IEX 更新中斷" if item.market == "US" else "更新中斷")
                        self.quotes[item] = replace(previous, status=label)
                    else:
                        self.quotes[item] = Card(item, update)
                self._publish()

    def _run(self, market, interval):
        wake = self.wake[market]
        while not self.stopping.is_set():
            wake.clear()
            self.refresh(market)
            wake.wait(interval)

    def start(self):
        self.providers.start(self.items)
        watcher = Thread(target=self._follow_file, name="boboView watchlist", daemon=True)
        watcher.start()
        self.workers.append(watcher)
        for market in MARKETS:
            worker = Thread(target=self._run, args=(market, 5 if market == "KRAKEN" else 45),
                            name=f"boboView {market}", daemon=True)
            worker.start()
            self.workers.append(worker)

    def stop(self):
        self.stopping.set()
        for wake in self.wake.values():
            wake.set()
        self.providers.stop()
        with self.chart_lock:
            self.chart_pool.shutdown(wait=False, cancel_futures=True)
