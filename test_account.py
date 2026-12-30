import unittest
from unittest.mock import patch,Mock
import bot

class Account(unittest.TestCase):
    @patch("builtins.print")
    def test_read_only(self,_):
        c=Mock(spec=["get_account_info","get_wallet_balance","get_positions"])
        c.get_account_info.return_value={"result":{"marginMode":"ISOLATED_MARGIN"}}
        c.get_wallet_balance.return_value={"result":{"list":[{"coin":[]}]}}
        c.get_positions.return_value={"result":{"list":[]}}
        with patch.object(bot,"demo_client",return_value=c), patch.object(bot.sys,"argv",["bot.py","--account"]),patch.object(bot,"demo",True):
            bot.main()
        c.get_positions.assert_called_once()

    @patch("bot.time.sleep")
    def test_timeout(self,_):
        self.assertEqual(bot.retry_read(Mock(side_effect=[bot.requests.Timeout(),1])),1)

    def test_typo(self):
        with patch.object(bot.sys,"argv",["bot.py","--acount"]),self.assertRaises(SystemExit):
            bot.main()
