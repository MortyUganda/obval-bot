import sqlite3,unittest
from unittest.mock import Mock
from decimal import Decimal as D
import research as r

class Research(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        import extras
        self.addCleanup(self.db.close)
        extras.init(self.db)
        r.init(self.db)
        self.app=Mock(D=D)
        self.app.positions.return_value=[]
        self.app.market.get_tickers.return_value={"result":{"list":[dict(bid1Price="100",ask1Price="100",fundingRate="0",price24hPcnt=".45")]}}
        self.app.api.get_wallet_balance.return_value={"result":{"list":[{"coin":[dict(coin="USDT",equity="1000")]}]}}
        self.z=list(map(D,["100","103","94",".7"]))

    def test_pending(self):
        self.app.execute.side_effect=TimeoutError()
        for _ in range(2):
            r.enter(self.db,self.app,"AAAUSDT",self.z)
        self.app.execute.assert_called_once()

    def test_busy(self):
        self.app.positions.return_value=[{"symbol":"MAGMAUSDT"}]
        r.enter(self.db,self.app,"AAA",self.z)
        self.app.execute.assert_not_called()

    def test_stats(self):
        import extras
        self.db.execute("create table events(ts real)")
        extras.paper(self.db,"ABC",self.z)
        self.assertIn("WR н/д",r.stats(self.db))
        self.app.market.get_tickers.return_value={"result":{"list":[{"lastPrice":"94"}]}}
        extras.monitor(self.db,self.app)
        self.assertIn("WR 100.0%",r.stats(self.db))
        self.assertIn("3.99 USDT",r.daily(self.db))

    def test_closed(self):
        self.app.execute.return_value=dict(size=".7",avgPrice="100")
        r.enter(self.db,self.app,"AAA",self.z)
        self.app.api.get_closed_pnl.return_value={"result":{"list":[dict(qty=".7",avgEntryPrice="100",closedPnl="3")]}}
        r.reconcile(self.db,self.app)
        self.assertIn("DEMO: закрыто 1",r.stats(self.db))
