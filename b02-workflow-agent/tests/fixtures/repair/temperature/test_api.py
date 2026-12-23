import unittest, urllib.request

class Conversion(unittest.TestCase):
    def test_points(self):
        for x,y in [(0,32),(-40,-40),(100,212)]:
            with urllib.request.urlopen(f"http://127.0.0.1:8090/?v={x}") as r:
                self.assertEqual(float(r.read()),y)
