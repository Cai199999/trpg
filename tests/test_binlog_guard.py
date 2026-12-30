"""MySQL binlog 守卫脚本：计划计算与解析纯逻辑测试（不执行真实清理）。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "binlog_guard.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("binlog_guard_module", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_parse_binlog_files_ignores_noise_and_sorts_by_name() -> None:
    module = _load_module()
    raw = """
    /var/lib/mysql/binlog.000092 1073711183 1798615000
    /var/lib/mysql/binlog.index 400 1798614000
    /var/lib/mysql/binlog.000090 1073768981 1798613000
    /var/lib/mysql/binlog.000091 1075711899 1798614000
    """
    files = module.parse_binlog_files(raw)
    assert [item.name for item in files] == [
        "binlog.000090",
        "binlog.000091",
        "binlog.000092",
    ]
    assert files[0].size_bytes == 1073768981


def test_build_purge_plan_keeps_latest_n_and_returns_target() -> None:
    module = _load_module()
    files = [
        module.BinlogFile(name=f"binlog.{index:06d}", size_bytes=100, mtime=index)
        for index in range(90, 95)
    ]
    plan = module.build_purge_plan(files, keep_last=3)
    assert plan is not None
    assert plan.target == "binlog.000092"
    assert plan.delete_names == ("binlog.000090", "binlog.000091")
    assert plan.keep_names == ("binlog.000092", "binlog.000093", "binlog.000094")
    assert plan.freed_bytes == 200
    assert plan.sql == "PURGE BINARY LOGS TO 'binlog.000092'"

    assert module.build_purge_plan(files[:3], keep_last=3) is None
    with pytest.raises(ValueError):
        module.build_purge_plan(files, keep_last=0)


def test_purge_plan_rejects_unsafe_target_name() -> None:
    module = _load_module()
    files = [
        module.BinlogFile(name="binlog.000001", size_bytes=1, mtime=1),
        module.BinlogFile(name="zzz';DROP", size_bytes=1, mtime=2),
    ]
    with pytest.raises(ValueError):
        module.build_purge_plan(files, keep_last=1)
