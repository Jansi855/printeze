import tempfile
from pathlib import Path
from django.test import override_settings


def isolate_gap(test):
    directory = tempfile.TemporaryDirectory()
    test.addCleanup(directory.cleanup)
    setting = override_settings(ANALYTICS_GAP_FILE=Path(directory.name) / 'gap')
    setting.enable()
    test.addCleanup(setting.disable)
