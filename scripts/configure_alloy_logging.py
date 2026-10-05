"""Merge the Printeze pipeline into an existing Grafana Cloud Alloy config.

Run on the host with sudo. Credentials stay in the existing protected files.
The existing host metrics and system-log pipelines are preserved.
"""
import argparse
import grp
import os
import re
import subprocess
import tempfile
from pathlib import Path

BEGIN = "// BEGIN PRINTEZE LOGGING (managed)"
END = "// END PRINTEZE LOGGING (managed)"
DROP = '''
  // Dedicated Printeze streams own these records; avoid duplicate ingestion.
  rule {
    source_labels = ["__journal__systemd_unit"]
    regex = "printezy(-cleanup)?\\\\.service"
    action = "drop"
  }
  rule {
    source_labels = ["__journal_syslog_identifier"]
    regex = "printeze[_-]nginx"
    action = "drop"
  }
'''


def merged_config(original, fragment):
    if not re.search(r'loki\.write\s+"grafana_cloud_loki"\s*\{', original):
        raise ValueError("Expected existing authenticated loki.write grafana_cloud_loki")
    original = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\s*", "", original, flags=re.S)
    original = original.replace('regex = "printeze-nginx"', 'regex = "printeze[_-]nginx"')
    label = 'discovery.relabel "logs_integrations_integrations_node_exporter_journal_scrape"'
    if label in original and "Dedicated Printeze streams own these records" not in original:
        marker = label + " {"
        original = original.replace(marker, marker + DROP, 1)
    return original.rstrip() + "\n\n" + BEGIN + "\n" + fragment.strip() + "\n" + END + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fragment", type=Path)
    parser.add_argument("--config", type=Path, default=Path("/etc/alloy/config.alloy"))
    args = parser.parse_args()
    source = args.config.read_text()
    candidate = merged_config(source, args.fragment.read_text())
    alloy_gid = grp.getgrnam("alloy").gr_gid
    with tempfile.NamedTemporaryFile(mode="w", dir=args.config.parent, suffix=".alloy", delete=False) as output:
        path = Path(output.name)
        output.write(candidate)
    try:
        os.chmod(path, 0o640)
        os.chown(path, 0, alloy_gid)
        # Validation errors can contain source lines: keep diagnostics on the
        # host, never emit credential-bearing config excerpts to CI/chat.
        validated = subprocess.run(["/usr/bin/alloy", "validate", str(path)], capture_output=True)
        if validated.returncode:
            diagnostics = Path("/var/log/printeze-alloy-validation.log")
            diagnostics.touch(mode=0o600, exist_ok=True)
            os.chmod(diagnostics, 0o600)
            diagnostics.write_bytes(validated.stdout + validated.stderr)
            raise SystemExit("Alloy validation failed; protected diagnostics are on the server")
        backup = args.config.with_suffix(".alloy.before-printeze")
        try:
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w") as snapshot:
                snapshot.write(source)
        os.chmod(backup, 0o600)
        if candidate != source:
            recent = args.config.with_suffix(".alloy.last-good")
            # This file also contains credentials; create private from the start.
            fd = os.open(recent, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as snapshot:
                snapshot.write(source)
            os.chmod(recent, 0o600)
            os.replace(path, args.config)
        os.chmod(args.config, 0o640)
        os.chown(args.config, 0, alloy_gid)
    finally:
        path.unlink(missing_ok=True)
    print("Printeze Alloy pipeline validated and installed")


if __name__ == "__main__":
    main()
