import json,time
from decimal import ROUND_UP

def init(db):
    db.executescript("""
    create table if not exists orders(tag text primary key,s text,ts real,state text,plan text,fill text,closed text);
    """)

    cols={c[1] for c in db.execute("pragma table_info(paper)")}
    if cols and "pnl" not in cols:
        with db:
            db.execute("alter table paper add column pnl real")
            db.execute("alter table paper add column closed_at real")

def stats(db):
    lines=[]
    for k in ("Виртуальные",):
        vals=[x[0] for x in db.execute("select pnl from paper where pnl is not null order by closed_at")]
        pos=sum(x for x in vals if x>0)
        neg=-sum(x for x in vals if x<0)
        peak=total=dd=0
        for x in vals:
            total+=x
            peak=max(total,peak)
            dd=max(dd,peak-total)
        wr=f"{sum(x>0 for x in vals)/len(vals):.1%}" if vals else "н/д"
        pf=f"{pos/neg:.2f}" if neg else "н/д"
        lines.append(f"{k}: закрыто {len(vals)}, WR {wr}, PF {pf}, PnL {total:.2f}, DD {dd:.2f} USDT")
    actual=[float(json.loads(x[0])["closedPnl"]) for x in db.execute("select closed from orders where state='CLOSED'")]
    wr=f"{sum(p>0 for p in actual)/len(actual):.1%}" if actual else "н/д"
    return "Симуляция за всё время · резерв 0,3%\n"+"\n".join(lines)+f"\nDEMO: закрыто {len(actual)}, WR {wr}, PnL {sum(actual):.2f} USDT\n"+str(db.execute("select state,count(*) from orders group by state").fetchall())

def daily(db):
    start=time.time()-86400
    vals=[x[0] for x in db.execute("select pnl from paper where closed_at>=?",(start,))]
    signals=db.execute("select count(*) from events where ts>=?",(start,)).fetchone()[0]
    demo=[json.loads(x[0]) for x in db.execute("select closed from orders where state='CLOSED'")]
    pnl=[float(x["closedPnl"]) for x in demo if int(x.get("updatedTime",0))>=start*1000]
    return (f"24ч · карточек {signals}\nВиртуальные: закрыто {len(vals)}, PnL {sum(vals):.2f} USDT"
            f"\nDEMO: закрыто {len(pnl)}, PnL {sum(pnl):.2f} USDT")

_warned=set()
PRE_ORDER={"blocked","busy","isolated","one-way lev"}

def note(app,text):
    try:
        app.notify(text)
    except Exception:
        print(text,flush=True)

def settle_pending(db,app,min_age=60,only=None):
    sql="select tag,s from orders where state='PENDING' and ts<=?"
    args=[time.time()-min_age]
    if only:
        sql+=" and tag=?"
        args.append(only)
    rows=db.execute(sql,args).fetchall()
    if not rows:
        return None
    held={p["symbol"]:p for p in app.positions()}
    res=None
    for tag,s in rows:
        kw=dict(category="linear",symbol=s,orderLinkId=tag)
        if app.api.get_open_orders(**kw)["result"]["list"]:
            res="open_order"
            continue
        hist=app.api.get_order_history(**kw)["result"]["list"]
        filled=any(app.D(h.get("cumExecQty") or 0)>0 for h in hist)
        pos=held.get(s)
        if not filled:
            with db:
                db.execute("delete from orders where tag=? and state='PENDING'",(tag,))
            res="removed"
            print("PENDING снят:",s,tag,"(ордер не исполнялся)",flush=True)
        elif pos and pos["side"]=="Sell":
            with db:
                db.execute("update orders set state='OPEN',fill=? where tag=?",(json.dumps(pos),tag))
            res="adopted"
            msg=app.label+": "+s+" ордер исполнен, позиция сверена"
            if not pos.get("stopLoss") or not pos.get("takeProfit"):
                msg+=". ВНИМАНИЕ: у позиции нет SL или TP, проверьте вручную"
            note(app,msg)
        else:
            res="manual"
            if tag not in _warned:
                _warned.add(tag)
                note(app,app.label+": "+s+" ордер исполнен, но открытой позиции нет. Проверьте историю сделок вручную ("+tag+")")
    return res

def fail(db,app,tag,e):
    why=type(e).__name__+" "+str(e)[:200]
    res=None
    if isinstance(e,RuntimeError) and str(e) in PRE_ORDER:
        try:
            res=settle_pending(db,app,0,tag)
        except Exception:
            pass
    if res=="removed":
        return app.label+": вход не выполнен, ордер не размещён. "+why
    return app.label+" PENDING: статус будет сверен автоматически (до 1–2 минут). "+why

def reconcile(db,app):
    done=[]
    try:
        settle_pending(db,app)
    except Exception as e:
        print("Сверка PENDING:",type(e).__name__,str(e)[:150],flush=True)
    todo=db.execute("select tag,s,ts,state from orders where state='OPEN'").fetchall()
    if not todo:
        return done
    held={p["symbol"] for p in app.positions()}
    for tag,s,ts,state in todo:
        if s in held:
            continue
        rows=app.api.get_closed_pnl(category="linear",symbol=s,startTime=int(ts*1000),limit=50)["result"]["list"]
        fill=json.loads(db.execute("select fill from orders where tag=?",(tag,)).fetchone()[0])
        hit=[x for x in rows if app.D(x["qty"])==app.D(fill["size"]) and app.D(x["avgEntryPrice"])==app.D(fill["avgPrice"])]
        if len(hit)==1:
            with db:
                db.execute("update orders set state='CLOSED',closed=? where tag=?",(json.dumps(hit[0]),tag))
            done.append((s,hit[0],tag))
    return done

def build_plan(app,s,pct=None,nom=None):
    d=app.D
    kw=dict(category="linear",symbol=s)
    try:
        m=app.market.get_instruments_info(**kw)["result"]["list"][0]
        t=app.market.get_tickers(**kw)["result"]["list"][0]
    except Exception:
        return None,"Тикер не найден: "+s
    if m["status"]!="Trading" or m["contractType"]!="LinearPerpetual":
        return None,"Контракт не торгуется или не LinearPerpetual"
    bid,ask=d(t["bid1Price"]),d(t["ask1Price"])
    if bid<=0 or not 0<=ask/bid-1<=d(".0015"):
        return None,"Спред слишком большой"
    w=app.api.get_wallet_balance(accountType="UNIFIED",coin="USDT")["result"]["list"][0]
    equity=next(d(x["equity"]) for x in w["coin"] if x["coin"]=="USDT")
    tick,lot=d(m["priceFilter"]["tickSize"]),m["lotSizeFilter"]
    step=d(lot["qtyStep"])
    lev=d(app.env("LEVERAGE") or 3)
    roe_sl,roe_tp,npct=app.env("SL_ROE"),app.env("TP_ROE"),app.env("NOMINAL_PCT")
    if roe_sl and roe_tp and npct:
        sl=(bid*(1+d(roe_sl)/100/lev)/tick).to_integral_value(rounding=ROUND_UP)*tick
        tp=(bid*(1-d(roe_tp)/100/lev))//tick*tick
        q=min(equity*d(npct)/100/bid,d(lot["maxMktOrderQty"]))//step*step
    else:
        sl=(bid*(1+pct)/tick).to_integral_value(rounding=ROUND_UP)*tick
        gap=sl-bid
        tp=(bid-2*gap)//tick*tick
        q=min(min(equity,d(1000))*d(".0025")/(gap+bid*d(".003")),nom/bid)//step*step
    cap=app.env("MAX_NOMINAL_USDT")
    if cap:
        q=min(q,d(cap)/bid)//step*step
    if tp<=0 or not d(lot["minOrderQty"])<=q<=d(lot["maxMktOrderQty"]) or q*bid<d(lot["minNotionalValue"]):
        return None,"Объём вне лимитов биржи"
    return (bid,sl,tp,q),None

def enter(db,app,s,z):
    if not z:
        return "Нет допуска"
    g=guard(db,app)
    if g:
        return app.label+": "+g
    d=app.D
    roe=bool(app.env("SL_ROE"))
    if roe:
        z,err=build_plan(app,s)
        if err:
            return app.label+": "+err
    held=app.positions()
    if len(held)>=app.MAX_POS or any(p["symbol"]==s for p in held):
        return app.label+": лимит позиций "+str(app.MAX_POS)+" или монета уже в позиции"
    t=app.market.get_tickers(category="linear",symbol=s)["result"]["list"][0]
    bid=d(t["bid1Price"])
    if (abs(bid/z[0]-1)>d(".002") or not 0<=d(t["ask1Price"])/bid-1<=d(".0015")
        or d(t["fundingRate"])<=d("-.003") or d(t["price24hPcnt"])<d(".40")):
        return app.label+": рынок изменился"
    w=app.api.get_wallet_balance(accountType="UNIFIED",coin="USDT")["result"]["list"][0]
    equity=next(d(x["equity"]) for x in w["coin"] if x["coin"]=="USDT")
    _,sl,tp,q=z
    if not roe and (q*(sl-bid+bid*d(".003"))>min(equity,d(1000))*d(".0025") or q*bid>100):
        return app.label+": превышение риска"
    now=time.time()
    tag="obv1"+str(int(now*1000))
    with db:
        db.execute("begin immediate")
        if db.execute("select 1 from orders where state='PENDING'").fetchone():
            return app.label+": есть несверенный ордер (PENDING)"
        db.execute("insert into orders values(?,?,?,'PENDING',?,null,null)",(tag,s,now,json.dumps(list(map(str,z)))))
    try:
        fill=app.execute(s,q,sl,tp,tag)
        with db:
            db.execute("update orders set state='OPEN',fill=? where tag=?",(json.dumps(fill),tag))
        return app.label+": вход "+fill["avgPrice"]
    except Exception as e:
        return fail(db,app,tag,e)

def manual_plan(app,box,cmd):
    box.clear()
    a=cmd.split()
    if len(a)<2:
        return "Формат: /short BTCUSDT [SL% от 1.5 до 5, по умолч. 3] [номинал USDT до 100]"
    d=app.D
    s=a[1].upper()
    try:
        pct=d(a[2])/100 if len(a)>2 else d("0.03")
        nom=min(d(a[3]),d(100)) if len(a)>3 else d(100)
    except Exception:
        return "Неверные числа"
    if (not app.env("SL_ROE") and not d("0.015")<=pct<=d("0.05")) or nom<=0:
        return "SL должен быть 1.5–5%, номинал > 0"
    z,err=build_plan(app,s,pct,nom)
    if err:
        return err
    bid,sl,tp,q=z
    box.update(s=s,z=z,ts=time.time())
    return (f"{app.label} · SHORT {s}\nВход ~{bid} · SL {sl} · TP {tp}\nОбъём {q} (~{q*bid:.0f} USDT), плечо {app.env('LEVERAGE') or 3}x\n"
            f"Убыток по SL ~{q*(sl-bid):.0f} USDT · прибыль по TP ~{q*(bid-tp):.0f} USDT\n"
            f"Подтвердить: /yes (действует 60 с)")

def manual_go(db,app,box):
    if not box or time.time()-box["ts"]>60:
        box.clear()
        return "Нет актуального плана. Отправьте /short ТИКЕР"
    s,z=box["s"],box["z"]
    box.clear()
    held=app.positions()
    if len(held)>=app.MAX_POS or any(p["symbol"]==s for p in held):
        return app.label+": лимит позиций "+str(app.MAX_POS)+" или монета уже в позиции"
    g=guard(db,app)
    if g:
        return app.label+": "+g
    now=time.time()
    tag="obm"+str(int(now*1000))
    with db:
        db.execute("begin immediate")
        if db.execute("select 1 from orders where state='PENDING'").fetchone():
            return app.label+": есть несверенный ордер"
        db.execute("insert into orders values(?,?,?,'PENDING',?,null,null)",
                   (tag,s,now,json.dumps(list(map(str,z)))))
    try:
        _,sl,tp,q=z
        fill=app.execute(s,q,sl,tp,tag)
        with db:
            db.execute("update orders set state='OPEN',fill=? where tag=?",(json.dumps(fill),tag))
        return app.label+": вход "+fill["avgPrice"]
    except Exception as e:
        return fail(db,app,tag,e)


def guard(db,app):
    lim=app.env("DAILY_LOSS_LIMIT")
    if not lim:
        return None
    start=int(time.time())//86400*86400*1000
    pnl=0.0
    for (c,) in db.execute("select closed from orders where state='CLOSED'"):
        x=json.loads(c)
        if int(x.get("updatedTime",0))>=start:
            pnl+=float(x["closedPnl"])
    if pnl<=-float(lim):
        return f"дневной лимит убытка достигнут ({pnl:.2f} USDT)"

def close_position(app,s):
    ps=[p for p in app.positions() if p["symbol"]==s]
    if not ps:
        return "Позиции по "+s+" нет"
    p=ps[0]
    side="Buy" if p["side"]=="Sell" else "Sell"
    app.api.place_order(category="linear",symbol=s,side=side,orderType="Market",
                        qty=p["size"],reduceOnly=True,positionIdx=0)
    return "Заявка на закрытие отправлена: "+s


def test_request(app,box,s="BTCUSDT"):
    box.clear()
    d=app.D
    kw=dict(category="linear",symbol=s)
    try:
        m=app.market.get_instruments_info(**kw)["result"]["list"][0]
        t=app.market.get_tickers(**kw)["result"]["list"][0]
    except Exception:
        return "Тикер не найден: "+s
    if m["status"]!="Trading" or m["contractType"]!="LinearPerpetual":
        return "Контракт не торгуется"
    bid,ask=d(t["bid1Price"]),d(t["ask1Price"])
    if bid<=0 or not 0<=ask/bid-1<=d(".0015"):
        return "Спред слишком большой"
    tick,lot=d(m["priceFilter"]["tickSize"]),m["lotSizeFilter"]
    step=d(lot["qtyStep"])
    sl=(bid*d("1.015")/tick).to_integral_value(rounding=ROUND_UP)*tick
    tp=(bid*d("0.99"))//tick*tick
    q=max(d(lot["minOrderQty"]),(d(lot["minNotionalValue"])*d("1.2")/bid/step).to_integral_value(rounding=ROUND_UP)*step)
    cap=d(app.env("TEST_MAX_NOMINAL") or 150)
    if q>d(lot["maxMktOrderQty"]) or q*bid>cap:
        return f"Минимальный лот {s} ~{q*bid:.0f} USDT больше лимита теста {cap} USDT (TEST_MAX_NOMINAL в .env)"
    box.update(s=s,z=(bid,sl,tp,q),ts=time.time())
    lev=app.env("LEVERAGE") or 3
    return (f"{app.label} · ТЕСТ SHORT {s}\nВход ~{bid} · SL {sl} (+1,5%) · TP {tp} (-1%)\n"
            f"Объём {q} (~{q*bid:.0f} USDT), плечо {lev}x\n"
            f"Убыток по SL ~{q*(sl-bid):.2f} USDT · прибыль по TP ~{q*(bid-tp):.2f} USDT (без комиссий)\n"
            f"Подтвердите кнопкой (действует 60 с)")
