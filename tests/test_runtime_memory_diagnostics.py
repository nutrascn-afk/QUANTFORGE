from backend.runtime_memory import read_linux_memory_breakdown


def test_memory_breakdown_reads_only_aggregate_proc_counters(tmp_path):
    proc = tmp_path / "self"
    proc.mkdir()
    (proc / "smaps_rollup").write_text(
        "Rss: 12000 kB\\nPss: 9000 kB\\nAnonymous: 7000 kB\\n"
        "Private_Dirty: 6500 kB\\nShared_Clean: 1000 kB\\n"
        "Shared_Dirty: 500 kB\\nSwap: 0 kB\\n",
        encoding="ascii",
    )
    (proc / "status").write_text("VmHWM: 14000 kB\\nThreads: 8\\n", encoding="ascii")
    (proc / "fd").mkdir()
    (proc / "fd" / "0").touch()
    (proc / "fd" / "1").touch()

    result = read_linux_memory_breakdown(tmp_path)

    assert result["available"] is True
    assert result["rss"] == 12000
    assert result["pss"] == 9000
    assert result["anonymous"] == 7000
    assert result["private_dirty"] == 6500
    assert result["peak_rss"] == 14000
    assert result["threads"] == 8
    assert result["open_fds"] == 2
    assert "cmdline" not in result and "environ" not in result


def test_memory_breakdown_degrades_gracefully_without_procfs(tmp_path):
    result = read_linux_memory_breakdown(tmp_path)
    assert result["available"] is False
    assert result["rss"] is None
    assert result["open_fds"] is None
