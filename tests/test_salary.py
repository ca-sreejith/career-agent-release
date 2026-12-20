import unittest
from scripts.salary import lever_salary, jobicy_salary, format_range

class SalaryTests(unittest.TestCase):
    def test_lever_monthly(self):
        self.assertEqual(lever_salary({"salaryRange":{"min":20000,"max":25000,"currency":"INR","interval":"per-month-salary"}}),"₹20,000–₹25,000/month")
    def test_jobicy_legacy(self):
        self.assertEqual(jobicy_salary({"annualSalaryMin":"40000","annualSalaryMax":"60000","salaryCurrency":"USD"}),"USD 40,000–USD 60,000/year")
    def test_jobicy_period(self):
        self.assertEqual(jobicy_salary({"salaryMin":25,"salaryMax":35,"salaryCurrency":"USD","salaryPeriod":"hourly"}),"USD 25–USD 35/hour")
    def test_invalid_or_ambiguous(self):
        for low,high,cur,period in [(10,5,"INR","year"),(0,0,"INR","year"),(1,2,"","year"),(1,2,"INR",None),(float("nan"),None,"INR","year")]:
            self.assertEqual(format_range(low,high,cur,period),"")
    def test_one_bound(self):
        self.assertEqual(format_range(None,25000,"INR","month"),"Up to ₹25,000/month")
    def test_no_salary(self):
        self.assertEqual(lever_salary({}),"")
