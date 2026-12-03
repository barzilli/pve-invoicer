from pathlib import Path

import pytest

from pve_invoicer.config import ConfigError, load_config

EXAMPLE = Path(__file__).parent.parent / "config.example.yaml"


def test_example_config_loads():
    cfg = load_config(EXAMPLE, env={"PVE_TOKEN_SECRET": "s", "SMTP_PASSWORD": "p"})
    assert cfg.currency == "USD"
    assert str(cfg.rates.disk_gib_month) == "0.096"
    assert cfg.proxmox.token_secret == "s" and cfg.smtp.password == "p"
    assert cfg.smtp.bcc == ("accounts@example.net",)
    assert cfg.timezone.key == "America/Los_Angeles"


def test_missing_secret():
    with pytest.raises(ConfigError, match="PVE_TOKEN_SECRET"):
        load_config(EXAMPLE, env={})


def test_negative_rate(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(EXAMPLE.read_text().replace("network_gb: 0.045", "network_gb: -1"))
    with pytest.raises(ConfigError, match="network_gb"):
        load_config(p, env={"PVE_TOKEN_SECRET": "s"})


def test_due_days_from_example():
    assert load_config(EXAMPLE, env={"PVE_TOKEN_SECRET": "s"}).due_days == 14


@pytest.mark.parametrize("line, expected", [("  due_days: 0\n", 0), ("", 0), ("  due_days: 30\n", 30)])
def test_due_days_optional(tmp_path, line, expected):
    p = tmp_path / "c.yaml"
    text = EXAMPLE.read_text()
    old = next(l for l in text.splitlines(keepends=True) if l.startswith("  due_days:"))
    p.write_text(text.replace(old, line))
    assert load_config(p, env={"PVE_TOKEN_SECRET": "s"}).due_days == expected


def test_negative_due_days(tmp_path):
    p = tmp_path / "c.yaml"
    text = EXAMPLE.read_text()
    old = next(l for l in text.splitlines(keepends=True) if l.startswith("  due_days:"))
    p.write_text(text.replace(old, "  due_days: -1\n"))
    with pytest.raises(ConfigError, match="due_days"):
        load_config(p, env={"PVE_TOKEN_SECRET": "s"})
