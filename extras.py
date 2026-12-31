import time
from datetime import date
from decimal import Decimal as D
import requests

cache={}

def facts(data):
    md=data.get("market_data") or {}
    cap=(md.get("market_cap") or {}).get("usd")
    rank=data.get("market_cap_rank")
    age=None
    if data.get("genesis_date"):
        age=(date.today()-date.fromisoformat(data["genesis_date"])).days/30.4375
    supply=md.get("max_supply")
    circ=md.get("circulating_supply")
    share=circ/supply if supply and circ is not None else None
    checks=[15e6<=cap<=1e9 if cap else None,age>=8 if age is not None else None,
            rank>50 if rank else None,share>=.5 if share is not None else None]
    n=sum(x is not None for x in checks)
    return ("🏦 Капитализация: "+(f"${cap:,.0f}" if cap else "н/д")+
            "\n📅 Возраст проекта: "+(f"{age:.1f} мес." if age is not None else "н/д")+
            f"\nРанг: {rank or 'н/д'} · В обращении: "+(f"{share:.1%}" if share is not None else "н/д")+
            f"\n🧠 Фундаментал: {checks.count(True)}/{n} · проверено {n}/4")

def fundamental(base):
    if base in cache and cache[base][0]>time.time():
        return cache[base][1]
    url="https://api.coingecko.com/api/v3/"
    def get(path,**params):
        r=requests.get(url+path,params=params,timeout=5)
        r.raise_for_status()
        return r.json()
    try:
        hits=[x for x in get("search",query=base)["coins"] if x["symbol"].upper()==base.upper()]
        if len(hits)!=1:
            raise ValueError()
        data=get("coins/"+hits[0]["id"],localization="false",tickers="false")
        if data["symbol"].upper()!=base.upper():
            raise ValueError()
        out="CoinGecko: "+data["name"]+"\n"+facts(data)
    except Exception:
        out="🧠 CoinGecko: нет данных или неоднозначный тикер"
    cache[base]=(time.time()+(300 if out.startswith("🧠") else 3600),out)
    return out

def init(db):
    import research
    db.execute("create table if not exists prefs(k text primary key,v text)")
    db.execute("create table if not exists paper(s text,entry real,sl real,tp real,q real,state text,opened real)")
    research.init(db)

def pref(db,key,default):
    row=db.execute("select v from prefs where k=?",(key,)).fetchone()
    return row[0] if row else default

def paper(db,s,z):
    if not z or db.execute("select 1 from paper where state='OPEN' or opened>?",(time.time()-86400,)).fetchone():
        return False
    with db:
            db.execute("insert into paper(s,entry,sl,tp,q,state,opened) values(?,?,?,?,?,'OPEN',?)",(s,*map(float,z),time.time()))
    return True

def monitor(db,app):
    row=db.execute("select rowid,s,sl,tp from paper where state='OPEN'").fetchone()
    if row:
        i,s,sl,tp=row
        p=float(app.market.get_tickers(category="linear",symbol=s)["result"]["list"][0]["lastPrice"])
        state="SL" if p>=sl else "TP" if 0<p<=tp else None
        if state:
            with db:
                db.execute("update paper set state=?,pnl=(entry-?-entry*0.003)*q,closed_at=? where rowid=?",(state,p,time.time(),i))
            return f"Виртуальный SHORT {s}: {state}, наблюдаемая цена {p}. Без ордера."

def risk(app,t,meta,signal):
    if getattr(app,"api",None) is not None and app.env("SL_ROE") and app.env("TP_ROE") and app.env("NOMINAL_PCT"):
        import research
        z,_=research.build_plan(app,t["symbol"])
        return z
    price=D(str(t["bid1Price"]))
    lot=meta["lotSizeFilter"]
    z=app.plan(price,signal[1],D(meta["priceFilter"]["tickSize"]),D(lot["qtyStep"]),D(1000))
    if z:
        q,sl,tp=z
        if D(lot["minOrderQty"])<=q<=D(lot["maxMktOrderQty"]) and q*price>=D(lot["minNotionalValue"]):
            return price,sl,tp,q
        
def private(app,cmd):
    client=app.demo_client()
    if cmd=="Баланс":
        w=app.retry_read(client.get_wallet_balance,accountType="UNIFIED",coin="USDT")["result"]["list"][0]
        c=next((x for x in w["coin"] if x["coin"]=="USDT"),{})
        return f"DEMO USDT: {c.get('walletBalance','н/д')} · Equity: {c.get('equity','н/д')}"
    rows=app.retry_read(client.get_positions,category="linear",settleCoin="USDT",limit=200)["result"]["list"]
    return "DEMO · только чтение\n"+("\n".join(f"{x['symbol']} {x['side']} {x['size']}" for x in rows if D(x["size"])) or "Нет USDT-позиций")
