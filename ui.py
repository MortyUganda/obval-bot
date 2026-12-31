import html, math, re, time
from datetime import datetime, timezone, timedelta

MSK = timezone(timedelta(hours=3))
BLOCKS = "▁▂▃▄▅▆▇█"
LINE = "━━━━━━━━━━━━━━"
MARGIN_NAMES = {"REGULAR_MARGIN": "Cross", "ISOLATED_MARGIN": "Isolated", "PORTFOLIO_MARGIN": "Portfolio"}
ACTIONS = {
    "сводка": "summary", "баланс": "summary", "позиции": "positions", "сделки": "trades",
    "статистика": "stats", "кандидаты": "candidates", "сигналы": "signals",
    "настройки": "settings", "интервал 60/180": "interval", "журнал": "journal",
    "за сутки": "daily", "пример сигнала": "example", "пауза": "pause", "продолжить": "resume",
}


def action(cmd):
    t = re.sub(r"[^\w/ ]", "", cmd or "").strip().lower()
    return ACTIONS.get(t)


def mode(app):
    if getattr(app, "live", False):
        return "LIVE"
    return "DEMO" if getattr(app, "demo", False) else "WATCH"


def esc(x):
    return html.escape(str(x))


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def num(x, n=2):
    try:
        return f"{float(x):,.{n}f}".replace(",", " ")
    except (TypeError, ValueError):
        return "н/д"


def sgn(x, n=2):
    try:
        return f"{float(x):+,.{n}f}".replace(",", " ")
    except (TypeError, ValueError):
        return "н/д"


def price(x):
    return f"{fnum(x):.6g}"


def bar(frac, width=12):
    frac = max(0.0, min(1.0, frac))
    n = round(frac * width)
    return "█" * n + "░" * (width - n)


def spark(vals, width=24):
    if not vals:
        return ""
    if len(vals) > width:
        step = len(vals) / width
        vals = [vals[int(i * step)] for i in range(width)]
    lo, hi = min(vals), max(vals)
    if hi == lo:
        return BLOCKS[0] * len(vals)
    return "".join(BLOCKS[round((v - lo) / (hi - lo) * 7)] for v in vals)


def clip(text, limit=3900):
    if len(text) <= limit:
        return text
    return text[:limit].rsplit("\n", 1)[0] + "\n…"


def stamp(ms):
    return datetime.fromtimestamp(int(ms) / 1000, MSK).strftime("%d.%m %H:%M")


def day_key(ms):
    return datetime.fromtimestamp(int(ms) / 1000, MSK).strftime("%d.%m")


def account_block(app, client):
    info = app.retry_read(client.get_account_info)["result"]
    w = app.retry_read(client.get_wallet_balance, accountType="UNIFIED")["result"]["list"][0]
    coin = next((x for x in w.get("coin", []) if x.get("coin") == "USDT"), {})
    equity = w.get("totalEquity") or coin.get("equity")
    wallet = w.get("totalWalletBalance") or coin.get("walletBalance")
    avail = w.get("totalAvailableBalance")
    upl = w.get("totalPerpUPL") or coin.get("unrealisedPnl")
    margin = MARGIN_NAMES.get(info.get("marginMode"), info.get("marginMode"))
    lines = [f"💼 Equity: <b>{num(equity)} USDT</b>", f"👛 Баланс: {num(wallet)} USDT"]
    if avail not in (None, ""):
        lines.append(f"🟢 Доступно: {num(avail)} USDT")
    if upl not in (None, ""):
        lines.append(f"📉 Нереализ. PnL: {sgn(upl)} USDT")
    lines.append(f"⚙️ Маржа: {esc(margin)}")
    return "\n".join(lines)


def open_positions(app, client):
    rows, cursor = [], ""
    while True:
        kw = dict(category="linear", settleCoin="USDT", limit=200)
        if cursor:
            kw["cursor"] = cursor
        r = app.retry_read(client.get_positions, **kw)["result"]
        rows += [p for p in r["list"] if fnum(p["size"])]
        cursor = r.get("nextPageCursor")
        if not cursor:
            break
    return rows


def closed_pnl(app, client, days=30):
    out, end = [], int(time.time() * 1000)
    for _ in range(math.ceil(days / 7)):
        start = end - 7 * 86400000 + 1
        cursor = ""
        while True:
            kw = dict(category="linear", startTime=start, endTime=end, limit=200)
            if cursor:
                kw["cursor"] = cursor
            r = app.retry_read(client.get_closed_pnl, **kw)["result"]
            out += r["list"]
            cursor = r.get("nextPageCursor")
            if not cursor:
                break
        end = start - 1
    out.sort(key=lambda x: int(x["updatedTime"]))
    return out


def position_card(p):
    short = p["side"] == "Sell"
    entry, mark = fnum(p["avgPrice"]), fnum(p["markPrice"])
    lev = fnum(p.get("leverage")) or 1
    value = fnum(p.get("positionValue"))
    margin = value / lev if lev else 0
    upnl = fnum(p.get("unrealisedPnl"))
    roe = 100 * upnl / margin if margin else 0
    sl, tp, liq = fnum(p.get("stopLoss")), fnum(p.get("takeProfit")), fnum(p.get("liqPrice"))
    icon = "🟢" if upnl >= 0 else "🔴"
    side = "🔻 SHORT" if short else "🔺 LONG"
    lines = [
        f"{icon} <b>{esc(p['symbol'])}</b> · {side} · {lev:g}x",
        f"Объём: <code>{esc(p['size'])}</code> ≈ {num(value, 0)} USDT · маржа {num(margin, 1)}",
        f"Вход <code>{price(entry)}</code> → марк <code>{price(mark)}</code>",
        f"PnL: <b>{sgn(upnl)} USDT</b> ({sgn(roe, 1)}% ROE)",
    ]
    if sl and tp and sl != tp and mark:
        frac = (sl - mark) / (sl - tp) if short else (mark - sl) / (tp - sl)
        lines.append(f"SL <code>{price(sl)}</code> {bar(frac)} TP <code>{price(tp)}</code>")
        lines.append(f"До TP {abs(mark - tp) / mark * 100:.1f}% · до SL {abs(sl - mark) / mark * 100:.1f}%")
    else:
        lines.append("⚠️ SL/TP не заданы")
    if liq and mark:
        lines.append(f"Ликвидация ≈ <code>{price(liq)}</code> ({abs(liq - mark) / mark * 100:.1f}% от цены)")
    return "\n".join(lines)


def positions(app, client):
    pos = open_positions(app, client)
    if not pos:
        return "📈 <b>Позиции</b>\nОткрытых позиций нет", []
    upl = sum(fnum(p.get("unrealisedPnl")) for p in pos)
    parts = [f"📈 <b>Открытые позиции · {len(pos)}</b> · PnL {sgn(upl)} USDT"]
    for p in pos:
        parts += [LINE, position_card(p)]
    return clip("\n".join(parts)), [p["symbol"] for p in pos]


def is_short(x):
    e, o, p = fnum(x.get("avgEntryPrice")), fnum(x.get("avgExitPrice")), fnum(x.get("closedPnl"))
    if e and o and abs(o - e) / e > 0.003 and p:
        return (e - o) * p > 0
    return x.get("side") == "Buy"


def trade_line(x):
    pnl = fnum(x["closedPnl"])
    lev = fnum(x.get("leverage")) or 1
    margin = fnum(x.get("cumEntryValue")) / lev
    roe = 100 * pnl / margin if margin else 0
    icon = "✅" if pnl > 0 else "❌" if pnl < 0 else "➖"
    side = "SHORT" if is_short(x) else "LONG"
    return (f"{icon} <b>{esc(x['symbol'])}</b> {side} {lev:g}x · {stamp(x['updatedTime'])}\n"
            f"   <code>{price(x['avgEntryPrice'])}</code> → <code>{price(x['avgExitPrice'])}</code>"
            f" · <b>{sgn(pnl)}</b> USDT ({sgn(roe, 0)}% ROE)")


def money(x):
    s = f"{fnum(x):.8f}".rstrip("0").rstrip(".")
    return "$" + (s or "0")


def closed_card(symbol, row, tag=""):
    pnl = fnum(row.get("closedPnl"))
    lev = fnum(row.get("leverage")) or 1
    value = fnum(row.get("cumEntryValue"))
    margin = value / lev if lev else 0
    roi = 100 * pnl / margin if margin else 0
    qty = row.get("closedSize") or row.get("qty")
    strategy = "Ручной вход" if str(tag).startswith("obm") else "ОБВАЛ 1.0 (авто)"
    side = "SHORT" if is_short(row) else "LONG"
    when = datetime.fromtimestamp(int(row["updatedTime"]) / 1000, MSK).strftime("%Y-%m-%d %H:%M:%S")
    icon = "✅" if pnl > 0 else "❌" if pnl < 0 else "➖"
    return "\n".join([
        f"{icon} <b>Позиция закрыта</b>",
        "",
        f"🪙 Символ: {esc(symbol)} · {side}",
        "🏦 Биржа: Bybit",
        f"🧠 Стратегия: {esc(strategy)}",
        f"📐 Размер: {esc(qty)} (≈ {num(value, 2)} USDT)",
        f"⚡ Плечо: {lev:g}x",
        f"📥 Цена входа: {money(row.get('avgEntryPrice'))}",
        f"📤 Цена выхода: {money(row.get('avgExitPrice'))}",
        f"💰 PnL: <b>{sgn(pnl)} USDT</b>",
        f"📊 ROI: <b>{sgn(roi, 2)}%</b>",
        "",
        f"⏰ Время: {when} МСК",
    ])


def trades(app, client, limit=10):
    rows = closed_pnl(app, client, 30)
    if not rows:
        return "🧾 <b>Сделки</b>\nЗакрытых сделок за 30 дней нет"
    parts = [f"🧾 <b>Последние сделки</b> · {min(limit, len(rows))} из {len(rows)}"]
    for x in reversed(rows[-limit:]):
        parts += [LINE, trade_line(x)]
    return clip("\n".join(parts))


def stats(app, client, days=30):
    rows = closed_pnl(app, client, days)
    if not rows:
        return f"🏆 <b>Статистика · {days} дн.</b>\nЗакрытых сделок нет"
    p = [fnum(x["closedPnl"]) for x in rows]
    wins = [v for v in p if v > 0]
    losses = [v for v in p if v < 0]
    n, total = len(p), sum(p)
    wr = len(wins) / n * 100
    gw, gl = sum(wins), -sum(losses)
    aw = gw / len(wins) if wins else 0
    al = gl / len(losses) if losses else 0
    cum, run_sum, peak, dd = [], 0.0, 0.0, 0.0
    for v in p:
        run_sum += v
        cum.append(run_sum)
        peak = max(peak, run_sum)
        dd = max(dd, peak - run_sum)
    streak, kind = 0, 0
    for v in reversed(p):
        s = 1 if v > 0 else -1 if v < 0 else 0
        if kind == 0:
            kind = s
        if s == kind and s != 0:
            streak += 1
        else:
            break
    by_day = {}
    for x in rows:
        k = day_key(x["updatedTime"])
        by_day[k] = by_day.get(k, 0.0) + fnum(x["closedPnl"])
    last = list(by_day.items())[-7:]
    top = max((abs(v) for _, v in last), default=0) or 1
    table = "\n".join(
        f"{k}  {v:>9.2f}  " + ("█" if v >= 0 else "▒") * max(1, round(abs(v) / top * 10))
        for k, v in last)
    lines = [f"🏆 <b>Статистика · {days} дн.</b>", LINE,
             f"Сделок: <b>{n}</b> · ✅ {len(wins)} / ❌ {len(losses)} · WR <b>{wr:.1f}%</b>",
             f"Итог: <b>{sgn(total)} USDT</b> · на сделку {sgn(total / n)}"]
    if gl:
        lines.append(f"Profit factor: <b>{gw / gl:.2f}</b>")
    if aw and al:
        be = al / (aw + al) * 100
        lines.append(f"Ср. прибыль {sgn(aw)} · ср. убыток {sgn(-al)} · payoff {aw / al:.2f}")
        lines.append(f"Безубыточный WR: {be:.1f}% (ваш {wr:.1f}%)")
    lines.append(f"Лучшая {sgn(max(p))} · худшая {sgn(min(p))}")
    lines.append(f"Макс. просадка: {sgn(-dd)} USDT")
    if streak:
        lines.append(f"Серия: {streak} {'✅' if kind > 0 else '❌'} подряд")
    lines.append(f"Кривая: {spark(cum)}")
    lines.append("<pre>" + esc(table) + "</pre>")
    return clip("\n".join(lines))


def summary(app, client, status="", ncards=0):
    block = account_block(app, client)
    pos = open_positions(app, client)
    rows = closed_pnl(app, client, 7)
    today = datetime.now(MSK).strftime("%d.%m")
    day = [fnum(x["closedPnl"]) for x in rows if day_key(x["updatedTime"]) == today]
    upl = sum(fnum(p.get("unrealisedPnl")) for p in pos)
    lines = [f"📊 <b>Сводка · {mode(app)}</b>", LINE, block, LINE,
             f"📈 Открыто позиций: <b>{len(pos)}</b>" + (f" · PnL {sgn(upl)} USDT" if pos else ""),
             f"🗓 Сегодня закрыто: {len(day)} · <b>{sgn(sum(day))} USDT</b>"]
    if status:
        lines.append("🔎 " + esc(status))
    return clip("\n".join(lines))


def settings(app, interval, paused):
    e = app.env
    lev = fnum(e("LEVERAGE") or 3) or 3
    lines = [f"⚙️ <b>Настройки · {mode(app)}</b>", LINE,
             f"Маржа: {esc(e('MARGIN_MODE') or 'ISOLATED_MARGIN')} · плечо {lev:g}x"]
    if e("SL_ROE") and e("TP_ROE"):
        sl, tp = fnum(e("SL_ROE")), fnum(e("TP_ROE"))
        lines.append(f"TP {tp:g}% / SL {sl:g}% ROE → по цене {tp / lev:.1f}% / {sl / lev:.1f}%")
    else:
        lines.append("SL 1.5–5% по сигналу, цель 2R")
    if e("NOMINAL_PCT"):
        lines.append(f"Номинал: {esc(e('NOMINAL_PCT'))}% депозита" + (f" (не более {esc(e('MAX_NOMINAL_USDT'))} USDT)" if e("MAX_NOMINAL_USDT") else ""))
    if e("DAILY_LOSS_LIMIT"):
        lines.append(f"Дневной лимит убытка: {esc(e('DAILY_LOSS_LIMIT'))} USDT")
    lines.append(f"Вход: {'ранний + по сигналу' if e('ENTRY_MODE') == 'early' else 'только по сигналу'}")
    lines.append("Фильтр: рост ≥40%, оборот ≥10 млн USDT, откат <15%, до 10 монет")
    lines.append(f"Интервал скана: {esc(interval)} с · {'⏸ пауза' if paused else '▶️ работает'}")
    return "\n".join(lines)
