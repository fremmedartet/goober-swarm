"""Static contract checks for the Goober Scout browser workflow."""
import unittest
from pathlib import Path


class ScoutUIContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text()

    def test_scout_tab_is_registered_and_switchable(self):
        self.assertIn('id="tab-scout"', self.html)
        self.assertIn('id="pane-scout"', self.html)
        self.assertIn("['tasks', 'chat', 'terms', 'scout', 'verse']", self.html)
        self.assertIn("else if (t === 'scout') refreshScout()", self.html)

    def test_ui_uses_existing_authenticated_scout_endpoints(self):
        for endpoint in (
            "/api/discovery/scout",
            "/api/discovery/scout/config",
            "/api/discovery/scout/run",
            "/api/discovery/scout/candidates",
        ):
            self.assertIn(endpoint, self.html)

    def test_candidate_actions_use_data_attributes_not_dynamic_inline_code(self):
        self.assertIn('data-scout-action="approve"', self.html)
        self.assertIn('data-scout-action="reject"', self.html)
        self.assertIn("button.dataset.candidateId", self.html)
        self.assertNotIn('onclick="decideScout(', self.html)

    def test_unverified_evidence_is_labelled_and_approval_is_confirmed(self):
        self.assertIn("Catalogue pricing hint (unverified)", self.html)
        self.assertIn("Approval does not verify pricing, terms, or quality", self.html)
        self.assertIn("async function decideScout", self.html)


    def fn(self, name):
        start = self.html.index("function " + name + "(")
        return self.html[start:self.html.index("\n}\n", start)]

    def test_bridge_history_is_escaped_and_handles_empty(self):
        """#32: events are built with textContent; links only for whole issue numbers; empty history is fine."""
        self.assertIn('id="bridgeHistory"', self.html)
        body = self.fn("renderBridgeHistory")
        self.assertNotIn("innerHTML", body)
        self.assertNotIn("insertAdjacentHTML", body)
        self.assertIn("No bridge events yet.", body)
        self.assertIn("Number.isInteger(ev.issue)", body)
        self.assertIn("slice(-20)", body)
        self.assertIn("renderBridgeHistory(d.history || [], d.repo || '')", self.fn("refreshBridge"))

    def test_update_check_panel(self):
        """#31: opt-in switch, manual check, and text-only rendering of the result."""
        for needle in ('id="updateEnabled"', "/api/update/config", "/api/update/check", "/api/update'"):
            self.assertIn(needle, self.html)
        for name in ("showUpdate", "refreshUpdate"):
            self.assertNotIn("innerHTML", self.fn(name))
        self.assertIn("startsWith('https://github.com/')", self.fn("showUpdate"))


if __name__ == "__main__":
    unittest.main()
