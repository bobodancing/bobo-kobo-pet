"""Watchlist, public quote adapters, and Kobo snapshot rendering."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread
from .boboview_sources import Card, Item, MARKETS, Providers, QuoteError, TAIPEI, text_field
from .i18n import EN, LANGUAGES, ZH, localized_asset, market_text, tr
from .kobo_fullscreen import PETS, SIZE, _button, _font, _monochrome, _sprite_luminance
from .kobo_ui import ROOT

MARKET_FRAME_ASSETS = ("boboview-demo.pbm", "boboview-empty.pbm", "boboview-offline.pbm")
MARKET_WALK_ASSET = "boboview-walk.pbm"
MARKET_ASSETS = (*MARKET_FRAME_ASSETS, MARKET_WALK_ASSET)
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


def _draw_card(draw, box, card, now, language):
    x, y, right, bottom = box
    draw.rounded_rectangle((x, y, right - 1, bottom - 1), 6, outline=0, width=1)
    if card is None:
        draw.text(((x + right) // 2, (y + bottom) // 2), tr(language, "未設定"),
                  font=_font(23), fill=0, anchor="mm")
        return
    left = x + 16
    width = right - left - 16
    symbol = card.item.symbol
    symbol, font = _fit(draw, symbol, width, 25, 16)
    draw.text((left, y + 17), symbol, font=font, fill=0, anchor="lt", stroke_width=1)
    label_left = left + int(draw.textlength(symbol, font=font)) + 10
    name = tr(language, card.item.name)
    if right - label_left >= 55:
        name, font = _fit(draw, name, right - label_left - 12, 17, 15)
        draw.text((label_left, y + 22), name, font=font, fill=0, anchor="lt")
    elif name:
        name, font = _fit(draw, name, width, 15, 15)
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
    status = card.status + ("・延遲" if card.delayed and card.status != "延遲" else "")
    stamp = None
    if card.day is not None:
        stamp = card.day.strftime("%Y/%m/%d")
    elif card.time is not None:
        local = card.time.astimezone(TAIPEI)
        stamp = local.strftime("%H:%M" if local.date() == now.date() else "%m/%d %H:%M")
    if stamp:
        draw.text((right - 16, y + 181), stamp, font=_font(16), fill=0, anchor="rt")
        width -= int(draw.textlength(stamp, font=_font(16))) + 8
    status, font = _fit(draw, market_text(language, status), width, 17, 14)
    draw.text((left, y + 180), status, font=font, fill=0, anchor="lt")


def snapshot_pbm(cards=(), *, demo=False, offline=False, now=None, language=ZH):
    from PIL import Image, ImageDraw

    now = (now or datetime.now(TAIPEI)).astimezone(TAIPEI)
    image = Image.new("L", SIZE, 255)
    draw = ImageDraw.Draw(image)
    logo, pet = _art()
    image.paste(logo.convert("L"), (29, 30), logo.getchannel("A"))
    draw.text((91, 55), "boboView", font=_font(41), fill=0, anchor="lm", stroke_width=1)
    _button(draw, (464, 34, 608, 80), tr(language, "← 返回桌寵"))
    draw.line((24, 105, 608, 105), fill=0, width=2)
    for index in range(6):
        left = 24 + index % 2 * 304
        top = 120 + index // 2 * 228
        _draw_card(draw, (left, top, left + 280, top + 210),
                   cards[index] if index < len(cards) else None, now, language)
    image.paste(_sprite_luminance(pet, PETS[1]), (25, 802), pet.getchannel("A"))
    if demo:
        draw.text((328, 819), tr(language, "示意行情"), font=_font(18), fill=0, anchor="lm")
    draw.text((604, 819), tr(language, "區網離線" if offline else "台灣時間 · 每 60 秒檢查"),
              font=_font(17), fill=0, anchor="rm")
    buffer = BytesIO()
    _monochrome(image).save(buffer, format="PPM")
    return buffer.getvalue()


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
        data = json.dumps([asdict(item) for item in items], ensure_ascii=False, sort_keys=True)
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
                           (symbol.split("/")[1] if market == "KRAKEN" else "USD" if market == "US" else "TWD"))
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
                json.dump([asdict(item) for item in items], file, ensure_ascii=False, indent=2)
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def save(self, raw, providers, revision=None):
        keys = selections(raw)
        existing = self.load()
        current = self.revision(existing)
        if revision is not None and revision != current:
            raise WatchlistConflict()
        known = {(item.market, item.symbol): item for item in existing}

        def verify(key):
            try:
                return known.get(key) or providers.validate(*key)
            except QuoteError as error:
                raise QuoteError(f"{key[1]}：{error}") from None

        with ThreadPoolExecutor(max_workers=6) as pool:
            items = tuple(pool.map(verify, keys))
        with self._exclusive():
            if self.revision(self._read()[0]) != current:
                raise WatchlistConflict()
            self._persist(items)
        return items


class Watchlist:
    def __init__(self, path, providers):
        self.file = WatchlistFile(path)
        self.providers = providers
        self.lock = Lock()
        self.saving = Lock()
        self.wake = {market: Event() for market in MARKETS}
        self.stopping = Event()
        self.workers = []
        self.quotes = {}
        self.items = self.file.load()
        self._publish()

    def _publish(self):
        cards = tuple(self.quotes.get(item, Card(item, "等候報價")) for item in self.items)
        now = datetime.now(TAIPEI)
        self.frames = {}
        for language in LANGUAGES:
            body = snapshot_pbm(cards, now=now, language=language)
            self.frames[language] = ('"' + sha256(body).hexdigest() + '"', body)

    def entries(self):
        with self.lock:
            return [asdict(item) for item in self.items]

    def settings(self):
        with self.lock:
            items = [{**asdict(item), "status": self.quotes[item].status if item in self.quotes else "等候報價"}
                     for item in self.items]
            revision = self.file.revision(self.items)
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

    def _apply_items(self, items):
        with self.lock:
            if items == self.items:
                return
            self.items = items
            self.quotes = {item: self.quotes[item] for item in items if item in self.quotes}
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
                            self.quotes[item] = update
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
