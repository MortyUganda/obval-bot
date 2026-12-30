import unittest,sqlite3
from unittest.mock import Mock,patch
import extras

class Extras(unittest.TestCase):
    def test_missing(self):
        self.assertIn("0/4",extras.facts({}))

    @patch("extras.requests.get",side_effect=OSError)
    def test_offline(self,_):
        self.assertIn("нет данных",extras.fundamental("FAKE"))

    def test_watch(self):
        for p,state in [(104,"SL"),(93,"TP")]:
            db=sqlite3.connect(":memory:")
            extras.init(db)
            z=(100,103,94,1)
            self.assertTrue(extras.paper(db,"AAA",z))
            self.assertFalse(extras.paper(db,"BBB",z))
            app=Mock()
            app.market.get_tickers.return_value={"result":{"list":[{"lastPrice":p}]}}
            self.assertIn(state,extras.monitor(db,app))
            self.assertIsNone(extras.monitor(db,app))
            self.assertFalse(extras.paper(db,"BBB",z))
            db.close()
