import os, sys, time, sqlite3
os.environ["NO_PROXY"] = "bybit.com,.bybit.com,api.bybit.com,api-demo.bybit.com"
from decimal import Decimal as D, ROUND_UP
from pathlib import Path
import requests
import research
from dotenv import load_dotenv
from pybit.unified_trading import HTTP
from pybit.exceptions import InvalidRequestError


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", override=True)
env = os.getenv
demo = env("MODE") == "demo"
live = env("MODE") == "live"
trading = demo or live
label = "LIVE" if live else "DEMO"
ENDPOINT = "https://api.bybit.com" if live else "https://api-demo.bybit.com"
LEV = D(env("LEVERAGE") or 3)
MAX_POS = int(env("MAX_POSITIONS") or 3)
MARGIN = env("MARGIN_MODE") or "ISOLATED_MARGIN"
market = HTTP(timeout=8)


def ensure_leverage(symbol, lev="3"):
    try:
        api.set_leverage(category="linear", symbol=symbol,
                         buyLeverage=lev, sellLeverage=lev)
    except InvalidRequestError as e:
        if getattr(e, "status_code", None) != 110043:
            raise


def tg(method, **data):
    if not env("TG_TOKEN"):
        raise SystemExit("Telegram: заполните TG_TOKEN")
    proxy = env("TG_PROXY")
    proxies = {"http": proxy, "https": proxy} if proxy else None
    url = "https://api.telegram.org/bot"+env("TG_TOKEN","")+"/"+method
    for attempt in range(3):
        last = None
        for n in range(3):
            try:
                r = requests.post(url, json=data, timeout=(10,40), proxies=proxies).json()
                break
            except (requests.RequestException, ValueError) as e:
                last = e
                time.sleep(1+n)
        else:
            print("Telegram detail:", repr(last)[:300], flush=True)
            raise RuntimeError("Telegram: "+type(last).__name__) from None
        if r["ok"]:
            return r["result"]
        code = r.get("error_code")
        if code in (429,500,502,503,504) and attempt<2:
            wait = int((r.get("parameters") or {}).get("retry_after") or 2)
            time.sleep(min(wait,15)+1)
            continue
        raise RuntimeError("Telegram: код "+str(code)+": "+str(r.get("description",""))[:150])

def notify(msg):
    print(msg, flush=True)
    if env("TG_TOKEN"):
        try:
            tg("sendMessage", chat_id=env("TG_CHAT_ID"), text=msg)
        except RuntimeError as e:
            print(str(e), "Работа продолжается без уведомления.", flush=True)

def candles(symbol, minutes, now):
    time.sleep(0.3)
    rows = market.get_kline(category="linear", symbol=symbol, interval=str(minutes),
                            limit=55)["result"]["list"]
    step = minutes*60000
    bars = [(int(t), *map(D, a[:5])) for t,*a in reversed(rows) if int(t)+step<=now]
    if len(bars)<50 or now-bars[-1][0]>=2*step or any(
            b[0]-a[0]!=step for a,b in zip(bars,bars[1:])):
        raise ValueError("candles")
    return bars

def setup(a,b):
    # timestamp, open, high, low, close, volume
    for i in (-1,-2,-3):
        x = a[i]
        prev = a[i-20:i]
        level = min(k[3] for k in prev[-6:])
        if not (x[4]<level<=x[1] and x[5]>=sum(k[5] for k in prev)*D("0.06")):
            continue
        after = [k for k in b if k[0]>=x[0]+900000]
        if not 2<=len(after)<=7:
            continue
        r,c = after[-2:]
        if any(k[4]>=level for k in after):
            continue
        if r[2]>=level and r[4]<r[1] and c[4]<r[3]:
            return x[0], max(k[2] for k in after)*D("1.003")

def plan(price, high, tick, step, equity):
    stop = (high/tick).to_integral_value(rounding=ROUND_UP)*tick
    gap = stop-price
    if not price*D(".015")<=gap<=price*D(".05"):
        return
    qty = min(equity*D(".0025")/(gap+price*D(".003")),D(100)/price)//step*step
    return qty,stop,(price-2*gap)//tick*tick

def positions():
    return [p for p in api.get_positions(category="linear",settleCoin="USDT",
            limit=200)["result"]["list"] if D(p["size"])]

def execute(s,q,sl,tp,tag):
    if api.endpoint!=ENDPOINT or (live and env("LIVE_CONFIRM")!="YES_REAL_MONEY"):
        raise RuntimeError("blocked")
    kw = dict(category="linear",symbol=s)
    held = positions()
    if len(held)>=MAX_POS or any(x["symbol"]==s for x in held) or api.get_open_orders(**kw)["result"]["list"]:
        raise RuntimeError("busy")
    if api.get_account_info()["result"]["marginMode"]!=MARGIN:
        raise RuntimeError("isolated")
    ensure_leverage(s, str(LEV))
    p = api.get_positions(**kw)["result"]["list"]
    if len(p)!=1 or p[0]["positionIdx"]!=0 or D(p[0]["leverage"])!=LEV:
        raise RuntimeError("one-way lev")
    order=api.place_order(**kw,side="Sell",orderType="Market",qty=str(q),positionIdx=0,
        orderLinkId=tag,stopLoss=str(sl),takeProfit=str(tp),tpslMode="Full",
        slTriggerBy="MarkPrice",tpTriggerBy="MarkPrice")
    for _ in range(5):
        time.sleep(1)
        ps = [x for x in positions() if x["symbol"]==s]
        if ps:
            p=ps[0]
            if p["side"]!="Sell":
                raise RuntimeError("unexpected")
            history=api.get_order_history(**kw,orderId=order["result"]["orderId"])["result"]["list"]
            if not history:
                continue
            if history[0]["orderLinkId"]!=tag or D(history[0]["cumExecQty"])!=D(p["size"]):
                raise RuntimeError("unexpected")
            if D(p.get("stopLoss") or 0)==sl and D(p.get("takeProfit") or 0)==tp:
                return p
            api.place_order(**kw,side="Buy",orderType="Market",qty=p["size"],reduceOnly=True)
            raise RuntimeError("protection")
    raise RuntimeError("unknown fill")

def scan(db):
    now=int(market.get_server_time()["time"])
    if demo and positions():
        return
    rows=market.get_tickers(category="linear")["result"]["list"]
    pool=[t for t in rows if t["symbol"].endswith("USDT") and
          D(t["price24hPcnt"])>=D(".40") and D(t["turnover24h"])>=10000000
          and D(t["lastPrice"])>D(".85")*D(t["highPrice24h"])]
    for t in sorted(pool,key=lambda x:D(x["turnover24h"]),reverse=True)[:10]:
        s=t["symbol"]
        if db.execute("select 1 from signals where s=? and ts>?",(s,now-86400000)).fetchone():
            continue
        result=setup(candles(s,15,now),candles(s,5,now))
        if not result:
            continue
        stamp,high=result
        kw=dict(category="linear",symbol=s)
        m=market.get_instruments_info(**kw)["result"]["list"][0]
        if m["status"]!="Trading" or m["contractType"]!="LinearPerpetual":
            continue
        equity=D(1000)
        if demo:
            coins=api.get_wallet_balance(accountType="UNIFIED",coin="USDT")["result"]["list"][0]["coin"]
            equity=D(coins[0]["equity"])
        t=market.get_tickers(**kw)["result"]["list"][0]
        price=D(t["bid1Price"])
        if price<=0 or not 0<=D(t["ask1Price"])-price<=price*D(".0015"):
            continue
        lot=m["lotSizeFilter"]
        z=plan(price,high,D(m["priceFilter"]["tickSize"]),D(lot["qtyStep"]),equity)
        if not z:
            continue
        q,sl,tp=z
        if not D(lot["minOrderQty"])<=q<=D(lot["maxMktOrderQty"]) or q*price<D(lot["minNotionalValue"]):
            continue
        tag="ob"+str(stamp)+s[:18]
        if demo and db.execute("select 1 from signals where ts>=?",(now-now%86400000,)).fetchone():
            return
        db.execute("insert into signals values(?,?,?)",(tag,s,now))
        db.commit()
        notify(f"Кандидат {s} bid {price} SL {sl} TP {tp} объём {q}")
        if demo:
            execute(s,q,sl,tp,tag)
            return

def retry_read(fn, **kw):
    for n in range(3):
        try:
            return fn(**kw)
        except (requests.Timeout, requests.ConnectionError):
            if n==2:
                raise
            time.sleep(2**n)

_client = None

def demo_client():
    global _client
    if _client is not None:
        return _client
    if live:
        key, secret = env("BYBIT_LIVE_KEY"), env("BYBIT_LIVE_SECRET")
        if not key or not secret:
            raise SystemExit("Заполните BYBIT_LIVE_KEY и BYBIT_LIVE_SECRET в .env")
        client=HTTP(testnet=False,demo=False,api_key=key,api_secret=secret,
                    force_retry=False,max_retries=1,timeout=20)
    else:
        if not env("BYBIT_KEY") or not env("BYBIT_SECRET"):
            raise SystemExit("Заполните BYBIT_KEY и BYBIT_SECRET в .env")
        client=HTTP(demo=True,testnet=False,api_key=env("BYBIT_KEY"),api_secret=env("BYBIT_SECRET"),
                    force_retry=False,max_retries=1,timeout=20)
    if client.endpoint!=ENDPOINT:
        raise SystemExit("Адрес не соответствует режиму "+label)
    _client=client
    return client

def account(client):
    info=retry_read(client.get_account_info)["result"]
    print("Bybit "+label+": авторизация успешна. Маржа:",info["marginMode"])
    wallet=retry_read(client.get_wallet_balance,accountType="UNIFIED",coin="USDT")["result"]["list"][0]
    coin=next((c for c in wallet["coin"] if c["coin"]=="USDT"),{})
    print("USDT баланс:",coin.get("walletBalance") or "нет данных",
          "equity:",coin.get("equity") or "нет данных")
    print("Доступно по счёту (USD):",wallet.get("totalAvailableBalance") or "не предоставлено")
    cursor=""
    count=0
    while True:
        page=retry_read(client.get_positions,category="linear",settleCoin="USDT",
                        limit=200,cursor=cursor)["result"]
        for p in page["list"]:
            if D(p["size"]):
                count+=1
                print(p["symbol"],p["side"],p["size"])
        cursor=page.get("nextPageCursor")
        if not cursor:
            break
    print("Открытых USDT-позиций:",count)

def main():
    global api
    args=sys.argv[1:]
    if args==["--panel"]:
        if env("MODE","watch")!="watch":
            raise SystemExit("Для панели установите MODE=watch")
        import panel
        return panel.run(sys.modules[__name__])
    if args==["--auto"]:
        if not demo or env("AUTO_DEMO")!="YES":
            raise SystemExit("Нужны MODE=demo и AUTO_DEMO=YES")
        api=demo_client()
        if api.get_account_info()["result"]["marginMode"]!=MARGIN:
            raise SystemExit("Режим маржи счёта должен быть "+MARGIN+" (отдельный Demo)")
        import panel
        return panel.run(sys.modules[__name__],True)
    if args==["--live"]:
        if not live or env("AUTO_LIVE")!="YES" or env("LIVE_CONFIRM")!="YES_REAL_MONEY":
            raise SystemExit("Нужны MODE=live, AUTO_LIVE=YES и LIVE_CONFIRM=YES_REAL_MONEY")
        api=demo_client()
        if api.get_account_info()["result"]["marginMode"]!=MARGIN:
            raise SystemExit("Режим маржи счёта должен быть "+MARGIN)
        import panel
        return panel.run(sys.modules[__name__],True)
    if args and args not in ([x] for x in ("--account","--telegram","--diag","--chat","--test","--once")):
        raise SystemExit("Укажите один параметр: --auto --live --account --telegram --diag --chat --test --once")
    if args==["--account"]:
        try:
            account(demo_client())
        except Exception as e:
            code=getattr(e,"status_code",None)
            hint={10002:"синхронизируйте часы Windows",10003:"проверьте ключ Demo",
                  10004:"проверьте секрет и подпись",10005:"проверьте права чтения",
                  10010:"проверьте разрешённые IP"}
            raise SystemExit(f"Bybit Demo: {type(e).__name__} {code or ''} {hint.get(code,'')}") from None
        return
    if args==["--telegram"]:
        print("Telegram: @"+tg("getMe")["username"])
        return
    if "--diag" in sys.argv:
        for host,path in [("api.telegram.org","/"),("api.bybit.com","/v5/market/time"),("api-demo.bybit.com","/v5/market/time")]:
            try:
                res=retry_read(requests.get,url="https://"+host+path,timeout=15,allow_redirects=False)
                print(host,"HTTP",res.status_code)
            except requests.RequestException as e:
                print(host,type(e).__name__)
        return
    if "--chat" in sys.argv:
        print([u["message"]["chat"]["id"] for u in tg("getUpdates") if
               u.get("message",{}).get("chat",{}).get("type")=="private"])
        return
    if "--test" in sys.argv:
        if not env("TG_CHAT_ID"):
            raise SystemExit("Сначала получите TG_CHAT_ID через --chat")
        tg("sendMessage",chat_id=env("TG_CHAT_ID"),text="ОБВАЛ: связь установлена")
        print("OK")
        return
    if env("MODE","watch") not in ("watch","demo","live"):
        raise ValueError("mode")
    if trading:
        raise SystemExit("Торговля только через --auto или --live")
    db=sqlite3.connect(ROOT/("demo.db" if demo else "watch.db"))
    db.execute("create table if not exists signals(tag text primary key,s text,ts integer)")
    notify("ОБВАЛ: "+("DEMO" if demo else "наблюдение"))
    while True:
        scan(db)
        if "--once" in sys.argv:
            print("Сканирование завершено")
            return
        time.sleep(60)

if __name__=="__main__":
    try:
        main()
    except Exception as e:
        msg="Остановка: "+type(e).__name__+". Проверьте настройки, доступ к API, позиции и ордера."
        if isinstance(e,RuntimeError) and str(e) in ("account","one-way lev","busy","protection","unknown fill","isolated"):
            msg+=" "+str(e)
        if isinstance(e,RuntimeError) and str(e).startswith("Telegram:"):
            print(str(e))
        else:
            print(msg)
            if trading and "--chat" not in sys.argv and "--test" not in sys.argv:
                try:
                    tg("sendMessage",chat_id=env("TG_CHAT_ID"),text=msg)
                except Exception:
                    pass
        sys.exit(1)
