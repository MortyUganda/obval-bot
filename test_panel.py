import unittest
from unittest.mock import Mock,patch
import panel

class Panel(unittest.TestCase):
    def test_owner(self):
        u={"message":{"from":{"id":1},"chat":{"type":"private","id":1}}}
        self.assertTrue(panel.allowed(u,1))
        self.assertFalse(panel.allowed(u,2))
        u["message"]["chat"]["type"]="group"
        self.assertFalse(panel.allowed(u,1))

    def test_flat(self):
        self.assertEqual(panel.indicators([(0,1,1,1,1,1)]*50),(50,50))

    @patch("panel.indicators",return_value=(80,90))
    def test_cards(self,_):
        a=Mock()
        a.market.get_instruments_info.return_value={"result":{"list":[dict(contractType="LinearPerpetual",status="Trading",launchTime="0",baseCoin="AAA")]}}
        a.candles.return_value=[(0,1,1,1,1,1)]*50
        a.setup.return_value=(1,2)
        t=dict(symbol="AAAUSDT",fundingRate="0",ask1Price="1",bid1Price="1",lastPrice="1",price24hPcnt=".45",turnover24h="20000000")
        for oi,btc,f,expected in [(100,0,0,True),(110,0,0,False),(100,2,0,False),(100,0,-.004,False)]:
            t["fundingRate"]=f
            a.market.get_open_interest.return_value={"result":{"list":[dict(timestamp=0,openInterest=100),dict(timestamp=900000,openInterest=oi)]}}
            self.assertEqual(panel.analyze(a,t,900000,btc)[1],expected)
