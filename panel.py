"""Scanner and Telegram panel. In --auto mode it can place Demo orders."""
import sqlite3
import extras
import research
import ui
import time
from datetime import datetime,timezone,timedelta
from statistics import mean


def clock():
    return datetime.now(timezone(timedelta(hours=3))).strftime("%d.%m %H:%M:%S МСК")


def indicators(b):
    p=[float(k[4]) for k in b]
    typical=[float(sum(k[2:5]))/3 for k in b]
    flows=[(v-typical[i-1],v*float(b[i][5])) for i,v in enumerate(typical) if i]
    def ratio(up,down):
        return 100*up/(up+down) if up+down else 50
    mfi=ratio(sum(v for d,v in flows[-14:] if d>0),sum(v for d,v in flows[-14:] if d<0))
    diff=[y-x for x,y in zip(p,p[1:])]
    up=mean(max(d,0) for d in diff[:14])
    down=mean(max(-d,0) for d in diff[:14])
    r=[ratio(up,down)]
    for d in diff[14:]:
        up=(13*up+max(d,0))/14
        down=(13*down+max(-d,0))/14
        r.append(ratio(up,down))
    def stoch(w):
        return 100*(w[-1]-min(w))/(max(w)-min(w)) if max(w)>min(w) else 50
    return mfi,mean(stoch(r[i-14:i]) for i in range(len(r)-2,len(r)+1))


def allowed(u,owner):
    m=u.get("message",{})
    return owner>0 and m.get("chat",{}).get("type")=="private" and m["chat"].get("id")==owner and m.get("from",{}).get("id")==owner


def context(t,oi,btc):
    reasons=[]
    if btc>=2: reasons.append("BTC растёт")
    if float(t["fundingRate"])<=-.003: reasons.append("отрицательный funding")
    if oi>=8: reasons.append("рост OI")
    if not 0<=float(t["ask1Price"])/float(t["bid1Price"])-1<=.0015: reasons.append("спред")
    return reasons


def momentum(a):
    old=max(range(30,40),key=lambda i:a[i][2])
    new=max(range(40,len(a)),key=lambda i:a[i][2])
    higher=a[new][2]>a[old][2]
    return (higher and indicators(a[:new+1])[0]<indicators(a[:old+1])[0],
            higher and a[new][5]<a[old][5]*3/4)


def analyze(app,t,now,btc,plans=None):
    s=t["symbol"]
    kw=dict(category="linear",symbol=s)
    meta=app.market.get_instruments_info(**kw)["result"]["list"][0]
    if meta["contractType"]!="LinearPerpetual" or meta["status"]!="Trading":
        return "",False
    scores=[]
    for h in (4,1):
        m,k=indicators(app.candles(s,h*60,now))
        scores.append((int(m>70)+int(k>50),h,m,k))
    score,h,m,k=max(scores)
    a,b=app.candles(s,15,now),app.candles(s,5,now)
    signal=app.setup(a,b)
    level=min(row[3] for row in a[-21:-1])
    oi=sorted(app.market.get_open_interest(**kw,intervalTime="15min",limit=2)["result"]["list"],key=lambda x:int(x["timestamp"]))
    if len(oi)!=2 or int(oi[1]["timestamp"])-int(oi[0]["timestamp"])!=900000 or abs(now-int(oi[1]["timestamp"]))>1200000:
        raise ValueError("stale OI")
    change=100*(float(oi[1]["openInterest"])/float(oi[0]["openInterest"])-1)
    reasons=context(t,change,btc)
    divergence,fading=momentum(a)
    if b[-1][4]>=b[-1][1]*103/100 and b[-1][5]>3*mean(row[5] for row in b[-21:-1]):
        reasons.append("ускорение 5m")
    hits=score+2
    ready=bool(signal and hits==4 and not reasons)
    age=(now-int(meta["launchTime"]))/86400000
    extra=""
    if plans is not None:
        extra=extras.fundamental(meta["baseCoin"])
        if ready:
            z=extras.risk(app,t,meta,signal)
            if z:
                plans[s]=z
                extra+=f"\n🎯 Расчёт: вход {z[0]} · SL {z[1]} · TP {z[2]} · кол-во {z[3]}"
            else:
                ready=False
                reasons.append("риск или лот")
    if (plans is not None and not ready and not signal and hits==4 and not reasons
            and app.env("ENTRY_MODE")=="early"):
        z,_=research.build_plan(app,s,app.D(app.env("EARLY_SL") or "3")/100,app.D(100))
        if z:
            plans[s]=z
            ready=True
            extra+="\n⚠️ Ранний вход без пробоя и ретеста"
            extra+=f"\n🎯 Расчёт: вход {z[0]} · SL {z[1]} · TP {z[2]} · кол-во {z[3]}"
    extra+=f"\nДивергенция MFI: {'да' if divergence else 'нет'} · спад объёма: {'да' if fading else 'нет'}"
    card=(f"🚨 PUMP DETECTED: {s} 🚨\n\n📈 Рост: {float(t['price24hPcnt']):+.2%}\n💵 Цена: {t['lastPrice']} USDT"
          f"\n💰 Оборот 24ч: {float(t['turnover24h']):,.0f} USDT\n⏱ Таймфрейм: {h}h\n🏷 Название: {meta['baseCoin']}"
          f"\nКонтракт на Bybit: {age:.0f} дней\n{extra}\n\n⚡ Техника: {hits}/4 (рост, оборот, MFI, StochRSI)"
          f"\nMFI {m:.1f} · StochRSI {k:.1f}\nСопротивление: {max(row[2] for row in a[-21:-1])} (20 × 15m)"
          f"\nПоддержка: {level}\nПробой и ретест: {'да' if signal else 'нет'}"
          f"\nOI 15м: {change:+.2f}% · Funding: {float(t['fundingRate']):+.4%}"
          f"\n📊 BTC 1ч: {btc:+.2f}%\nФильтры: {', '.join(reasons) or 'нет блокировок'}"
          f"\n🕐 {clock()}\n"+("SHORT подтверждён" if ready else "Наблюдение")+" · без ордера")
    return card,ready


def scan(app,plans,db):
    now=int(app.market.get_server_time()["time"])
    b=app.candles("BTCUSDT",5,now)
    btc=float(b[-1][4]/b[-13][4]-1)*100
    bm,bk=indicators(b)
    pool=[]
    rows=app.market.get_tickers(category="linear")["result"]["list"]
    for t in rows:
        if (t["symbol"].endswith("USDT") and float(t["price24hPcnt"] or 0)>=.4
            and float(t["turnover24h"] or 0)>=1e7 and float(t["lastPrice"])>.85*float(t["highPrice24h"])):
            pool.append(t)
    for t in sorted(pool,key=lambda x:float(x["turnover24h"]),reverse=True)[:10]:
        try:
            card,ready=analyze(app,t,now,btc,plans)
            if card:
                card+=f"\nBTC 5m: MFI {bm:.1f}, StochRSI {bk:.1f}"
            if ready and time.time()-now/1000>90:
                ready=False
                card=card.replace("SHORT подтверждён","Данные устарели")
        except Exception as e:
            card,ready="Ошибка данных: "+type(e).__name__,False
        if card:
            yield t["symbol"],card,ready


def run(app,auto=False):
    owner=int(app.env("TG_CHAT_ID") or 0)
    if owner<=0 or not app.env("TG_TOKEN"):
        raise SystemExit("Нужны TG_TOKEN и личный TG_CHAT_ID")
    db=sqlite3.connect(app.ROOT/"panel.db")
    db.execute("create table if not exists events(s text,ready integer,ts real,card text)")
    extras.init(db)
    manual={}
    plans={}
    next_check=0
    keys=[["📊 Сводка","📈 Позиции"],["🧾 Сделки","🏆 Статистика"],["🔎 Кандидаты","📡 Сигналы"],
          ["⚙️ Настройки","⏱ Интервал 60/180"],["📒 Журнал","🗓 За сутки"],["⏸ Пауза","▶️ Продолжить"],["🧪 Тест BTC SHORT"]]
    def send(text,link=None,confirm=None,html=False,rows=None):
        markup={"keyboard":keys,"resize_keyboard":True}
        if link:
            btn=[[{"text":"Открыть Bybit","url":"https://www.bybit.com/trade/usdt/"+link}]]
            if auto:
                lev=app.env("LEVERAGE") or "3"
                if app.env("SL_ROE"):
                    btn.append([{"text":f"🔻 {app.label} SHORT {lev}x","callback_data":f"p|{link}|3"}])
                else:
                    btn.append([{"text":f"🔻 SHORT SL {p}%","callback_data":f"p|{link}|{p}"} for p in (2,3,5)])
            markup={"inline_keyboard":btn}
        elif confirm:
            markup={"inline_keyboard":[[{"text":"✅ Подтвердить","callback_data":"y|"+confirm},
                                         {"text":"❌ Отмена","callback_data":"n|"+confirm}]]}
        elif rows:
            markup={"inline_keyboard":rows}
        data=dict(chat_id=owner,text=text,reply_markup=markup)
        if html:
            data.update(parse_mode="HTML",disable_web_page_preview=True)
        try:
            app.tg("sendMessage",**data)
        except RuntimeError as e:
            print("Сообщение не отправлено:",e,flush=True)
    def private(fn,*args):
        try:
            return fn(app,app.demo_client(),*args)
        except (Exception,SystemExit) as e:
            return "Приватные данные недоступны: "+type(e).__name__+". Проверьте ключи и режим (--auto или --live)."
    def on_button(q):
        if q.get("from",{}).get("id")!=owner or q.get("message",{}).get("chat",{}).get("id")!=owner:
            return
        try:
            app.tg("answerCallbackQuery",callback_query_id=q["id"])
        except Exception:
            pass
        if not auto:
            return send("Только в режимах --auto и --live")
        act,_,rest=q.get("data","").partition("|")
        sym,_,pct=rest.partition("|")
        if act=="p":
            text=research.manual_plan(app,manual,f"/short {sym} {pct}")
            send(text,confirm=sym if manual else None)
        elif act=="y":
            if manual.get("s")!=sym:
                manual.clear()
                send("План устарел. Нажмите SHORT на свежей карточке или отправьте /short")
            else:
                send(research.manual_go(db,app,manual))
        elif act=="n":
            manual.clear()
            send("Отменено")
        elif act=="c":
            send(f"Закрыть {sym} по рынку?",rows=[[{"text":"✅ Да, закрыть","callback_data":"cc|"+sym},
                                                     {"text":"❌ Нет","callback_data":"n|x"}]])
        elif act=="cc":
            try:
                send(research.close_position(app,sym))
            except Exception as e:
                send("Не удалось закрыть: "+type(e).__name__+" "+str(e))
    offset=0
    paused=db.execute("pragma user_version").fetchone()[0]==1
    due=0
    it=None
    cards={}
    status="первый скан ещё не завершён"
    send(f"ОБВАЛ 1.0 · {ui.mode(app)} · "+("авто-вход включён. " if auto else "наблюдение. ")+("Пауза" if paused else "Сканер включён"))
    while True:
        try:
            for u in app.tg("getUpdates",offset=offset,timeout=0 if it else 3,allowed_updates=["message","callback_query"]):
                offset=u["update_id"]+1
                if "callback_query" in u:
                    on_button(u["callback_query"])
                    continue
                if not allowed(u,owner):
                    continue
                cmd=u["message"].get("text","")
                if cmd in ("/test","🧪 Тест BTC SHORT"):
                    text=research.test_request(app,manual) if auto else "Только в режимах --auto и --live"
                    send(text,confirm=manual.get("s") if auto and manual else None)
                    continue
                act=ui.action(cmd)
                if act in ("pause","resume"):
                    paused=act=="pause"
                    db.execute("pragma user_version="+str(int(paused)))
                    it=None
                    due=0
                if act=="daily":
                    send(research.daily(db))
                elif cmd.startswith("/short"):
                    text=research.manual_plan(app,manual,cmd) if auto else "Только в режимах --auto и --live"
                    send(text,confirm=manual.get("s") if auto and manual else None)
                elif cmd=="/yes":
                    send(research.manual_go(db,app,manual) if auto else "Только в режимах --auto и --live")
                elif act=="summary":
                    send(private(ui.summary,status,len(cards)),html=True)
                elif act=="positions":
                    try:
                        text,syms=ui.positions(app,app.demo_client())
                        rows=[[{"text":"✖️ Закрыть "+x,"callback_data":"c|"+x}] for x in syms] if auto else None
                        send(text,html=True,rows=rows)
                    except (Exception,SystemExit) as e:
                        send("Приватные данные недоступны: "+type(e).__name__)
                elif act=="trades":
                    send(private(ui.trades),html=True)
                elif act=="stats":
                    send(private(ui.stats),html=True)
                elif act=="candidates":
                    send("\n".join(("🟢 " if r else "⚠️ " if c.startswith("Ошибка") else "👁 ")+s+" · "+("SHORT" if r else c.splitlines()[0] if c.startswith("Ошибка") else "наблюдение") for s,(c,r) in cards.items()) or "Нет кандидатов")
                elif act=="signals":
                    rows=db.execute("select card from events order by ts desc limit 3").fetchall()
                    send("\n\n".join(x[0] for x in rows) or "История пуста")
                elif act=="journal":
                    rows=db.execute("select s,entry,sl,tp,q,state from paper order by rowid desc limit 10").fetchall()
                    send("Виртуальные SHORT\n"+("\n".join(f"{s}: {state} вход {e} SL {sl} TP {tp} объём {q}" for s,e,sl,tp,q,state in rows) or "Пусто"))
                elif act=="example":
                    send("ПРИМЕР · не рыночные данные\n🚨 PUMP DETECTED: TRBUSDT 🚨\n📈 Рост: +43.07%\n💵 Цена: 20.772 USDT\n💰 Оборот 24ч: 10,338,562 USDT\n⏱ Таймфрейм: 4h\n🏷 Название: TRB\n🏦 Капитализация: $59,065,990\n📅 Возраст проекта: 32.7 мес.\n⚡ Техника: 4/4\n🧠 Фундаментал: 3/4\n🕐 "+clock()+"\n📊 BTC 1ч: +0.35%\nНаблюдение · без ордера")
                elif act in ("settings","interval"):
                    if act=="interval":
                        with db:
                            db.execute("insert or replace into prefs values('interval',?)",("180" if extras.pref(db,"interval","60")=="60" else "60",))
                        due=0
                    send(ui.settings(app,extras.pref(db,"interval","60"),paused),html=True)
                else:
                    send(("Пауза" if paused else "Наблюдение")+" · "+status)
            if time.monotonic()>=next_check:
                next_check=time.monotonic()+15
                day=str(int(time.time()//86400))
                last=extras.pref(db,"report","")
                if last!=day:
                    if last:
                        send(research.daily(db))
                    with db:
                        db.execute("insert or replace into prefs values('report',?)",(day,))
                if auto:
                    for sym,row,tag in research.reconcile(db,app):
                        send(ui.closed_card(sym,row,tag),html=True)
                msg=extras.monitor(db,app)
                if msg:
                    send(msg)
            if paused:
                continue
            if it is None and time.monotonic()>=due:
                plans.clear()
                it=scan(app,plans,db)
                cards={}
            if it is not None:
                item=next(it,None)
                if item is None:
                    it=None
                    due=time.monotonic()+int(extras.pref(db,"interval","60"))
                    status="Скан "+clock()+f", кандидатов: {len(cards)}"
                    print(status,flush=True)
                    continue
                s,c,r=item
                cards[s]=(c,r)
                if not c.startswith("Ошибка") and not db.execute("select 1 from events where s=? and ready>=? and ts>?",(s,int(r),time.time()-86400)).fetchone():
                    with db:
                        db.execute("insert into events values(?,?,?,?)",(s,int(r),time.time(),c))
                    if r and auto:
                        c=c.replace(" · без ордера","")+"\n"+research.enter(db,app,s,plans.get(s))
                    elif r:
                        c+="\n"+("Виртуальная позиция открыта" if extras.paper(db,s,plans.get(s)) else "Виртуальный лимит занят")
                    with db:
                        db.execute("update events set card=? where rowid=(select max(rowid) from events where s=?)",(c,s))
                    send(c,s)
        except Exception as e:
            status="Ошибка "+type(e).__name__+" "+str(e)
            print(status,flush=True)
            it=None
            due=time.monotonic()+30
            time.sleep(5)
