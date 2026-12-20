import datetime as dt
import unittest
from scripts.official_preview import extract, parse_date

TODAY = dt.date(2026,12,15)
def table(*rows):
    return "<table>"+"".join("<tr>"+"".join("<td>"+v+"</td>" for v in row)+"</tr>" for row in rows)+"</table>"

class OfficialPreviewTests(unittest.TestCase):
    def test_active_and_expired(self):
        body=table(("Finance Officer","01-Dec-2026","20-Dec-2026"),("Bank Clerk","01-Dec-2026","14-Dec-2026"))
        self.assertEqual(len(extract("IBPS","https://www.ibps.in/recruitment/",body,TODAY)),1)
    def test_future_and_invalid(self):
        body=table(("Finance Officer","16-Dec-2026","20-Dec-2026"),("Finance Officer","01-Dec-2026","04-Jan-2026"),("Finance Officer","01-Dec-2026","unknown"))
        self.assertEqual(extract("IBPS","https://www.ibps.in/recruitment/",body,TODAY),[])
    def test_results_and_technical(self):
        body=table(("Bank Officer Result","01-Dec-2026","20-Dec-2026"),("Cyber Security Officer","01-Dec-2026","20-Dec-2026"))
        self.assertEqual(extract("IBPS","https://www.ibps.in/recruitment/",body,TODAY),[])
    def test_kerala_batch_not_job(self):
        body=table(("Extra Ordinary Gazette Date 30/11/2026","193/2026 to 220/2026","30-12-2026"))
        rows=extract("Kerala PSC","https://keralapsc.gov.in/notifications",body,TODAY)
        self.assertEqual(len(rows),1)
        self.assertIn("not verified",rows[0]["kind"])
    def test_deadline_inclusive(self):
        body=table(("Finance Officer","01-Dec-2026","15-Dec-2026"))
        self.assertEqual(len(extract("IBPS","https://www.ibps.in/recruitment/",body,TODAY)),1)
