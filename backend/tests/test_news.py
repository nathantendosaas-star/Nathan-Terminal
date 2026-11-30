import unittest
from app.news.router import _classify, _plain_text

class InstrumentNewsTests(unittest.TestCase):
    def test_classifies_price_relevant_event_categories(self):
        self.assertEqual(_classify("Apple reports quarterly revenue guidance"), "earnings")
        self.assertEqual(_classify("NVIDIA announces layoffs and workforce reduction"), "workforce")
        self.assertEqual(_classify("Apple unveils a new product launch"), "products")
        self.assertEqual(_classify("Regulator opens antitrust investigation"), "regulation")
        self.assertEqual(_classify("Company announces major partnership agreement"), "contracts")
        self.assertEqual(_classify("New CEO appointed to board"), "leadership")

    def test_rss_html_is_stripped_and_whitespace_normalized(self):
        self.assertEqual(_plain_text("<p>New&nbsp; product</p>  launch"), "New product launch")

if __name__ == "__main__":
    unittest.main()