import json, tempfile, unittest, sys
from pathlib import Path
from gate import gate

def summary(counts):
    return {"benchmark":"demo","rows":[dict(task=str(t),run=i+1,utility=i<c,input=8,output=2,seconds=1)
           for t,c in enumerate(counts) for i in range(3)]}

class GateTest(unittest.TestCase):
    def test_loss(self):
        self.assertEqual(gate(summary([3,0]),summary([1,3]))["status"],"FAIL")
    def test_small(self):
        self.assertEqual(gate(summary([3]*3),summary([3]*3))["status"],"REVIEW")
    def test_missing(self):
        a,b=summary([3]),summary([3])
        b["rows"].pop()
        self.assertEqual(gate(a,b)["status"],"ERROR")
    def test_cost_and_majority(self):
        a,b=summary([3]*5),summary([2]*5)
        for r in b["rows"]: r["seconds"]=1.25
        self.assertEqual(gate(a,b)["status"],"PASS")
        self.assertEqual(gate(a,b,strict=True)["status"],"FAIL")
        for r in b["rows"]: r["seconds"]=1.26
        self.assertEqual(gate(a,b)["status"],"REVIEW")
        self.assertEqual(gate(a,b,tests=False)["status"],"FAIL")
    def test_other(self):
        self.assertEqual(gate(summary([3]*5+[1,2]),summary([3]*5+[0,0]))["status"],"REVIEW")
    def test_invalid(self):
        a,b=summary([3]),summary([3])
        b["benchmark"]="other"
        self.assertEqual(gate(a,b)["status"],"ERROR")
        self.assertEqual(gate(a,summary([3,3]))["status"],"ERROR")
        a["rows"][0]["run"]=2
        self.assertEqual(gate(a,a)["status"],"ERROR")

if __name__=="__main__": unittest.main()

