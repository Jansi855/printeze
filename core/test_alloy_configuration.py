import json
import re

from django.conf import settings
from django.test import SimpleTestCase

from scripts.configure_alloy_logging import merged_config


class AlloyConfigurationTests(SimpleTestCase):
    source = '''prometheus.remote_write "host_metrics" {
  endpoint { url = "https://metrics.example.test/push" }
}
loki.write "grafana_cloud_loki" {
  endpoint { url = "https://logs.example.test/push" }
}
discovery.relabel "logs_integrations_integrations_node_exporter_journal_scrape" {
  targets = []
}
'''

    def test_repeated_configuration_keeps_metrics_and_one_app_pipeline(self):
        fragment = (settings.BASE_DIR / "deploy/grafana/printeze.alloy").read_text()
        first = merged_config(self.source, fragment)
        self.assertEqual(merged_config(first, fragment), first)
        self.assertIn('prometheus.remote_write "host_metrics"', first)
        self.assertEqual(first.count('loki.source.journal "printeze_app"'), 1)

    def test_upgrade_suppresses_both_old_and_current_nginx_tags(self):
        old = self.source.replace("  targets = []", '''  // Dedicated Printeze streams own these records
  rule { regex = "printeze-nginx" }
  targets = []''')
        upgraded = merged_config(old, "// example pipeline")
        literal = re.search(r'regex = ("printeze[^"\n]*")', upgraded).group(1)
        pattern = json.loads(literal)
        self.assertTrue(re.fullmatch(pattern, "printeze_nginx"))
        self.assertTrue(re.fullmatch(pattern, "printeze-nginx"))

    def test_missing_authenticated_writer_does_not_produce_broken_configuration(self):
        with self.assertRaises(ValueError):
            merged_config('prometheus.exporter.self "existing" {}', "// example")
