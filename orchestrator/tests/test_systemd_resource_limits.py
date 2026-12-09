"""Deployment tests for aggregate systemd resource ceilings."""
from pathlib import Path
import re
import unittest


class TestOrchestratorServiceLimits(unittest.TestCase):
    def test_provisioned_service_has_aggregate_resource_ceilings(self):
        repo_root = Path(__file__).resolve().parents[2]
        provision = (repo_root / "scripts" / "provision.sh").read_text()
        marker = "cat << 'INNER_EOF' | sudo tee /etc/systemd/system/ai-orchestrator.service"
        self.assertIn(marker, provision)
        unit_start = provision.index(marker)
        heredoc_start = provision.index("\n", unit_start) + 1
        heredoc_end = provision.index("\nINNER_EOF", heredoc_start)
        unit = provision[heredoc_start:heredoc_end]
        service = re.search(r"(?ms)^\\[Service\\]\\n(.*?)(?=^\\[)", unit)
        self.assertIsNotNone(service, "ai-orchestrator.service must contain a [Service] section")
        directives = set(service.group(1).splitlines())
        self.assertIn("MemoryHigh=5G", directives)
        self.assertIn("MemoryMax=6G", directives)
        self.assertIn("TasksMax=512", directives)
        self.assertIn("CPUQuota=350%", directives)


if __name__ == "__main__":
    unittest.main()
