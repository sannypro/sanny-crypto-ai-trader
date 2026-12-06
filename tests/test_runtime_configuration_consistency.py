from pathlib import Path

from sanny_crypto.config import Settings


ROOT = Path(__file__).parents[1]


def test_default_and_paper_runner_research_capacity_stay_aligned():
    settings = Settings(_env_file=None)
    workflow = (ROOT / ".github" / "workflows" / "crypto-paper-scheduler.yml").read_text(
        encoding="utf-8"
    )
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")

    assert settings.paper_auto_entry_max_pairs == 200
    assert settings.market_data_candle_refresh_lookback_seconds == 14400
    assert settings.market_data_candle_refresh_pair_concurrency == 2
    assert settings.market_data_backfill_readiness_concurrency == 1
    assert settings.market_data_api_readiness_concurrency == 1
    main_source = (ROOT / "src" / "sanny_crypto" / "main.py").read_text(encoding="utf-8")
    assert "pair_concurrency=settings.market_data_candle_refresh_pair_concurrency" in main_source
    assert "readiness_concurrency=settings.market_data_backfill_readiness_concurrency" in main_source
    assert 'PAPER_AUTO_ENTRY_MAX_PAIRS: "200"' in workflow
    assert "PAPER_AUTO_ENTRY_MAX_PAIRS=200" in env_example
    assert 'PAPER_AUTO_ENTRY_MAX_PAIRS: "3"' not in workflow


def test_scheduler_status_running_means_loop_or_management_pass_is_active():
    scheduler = (ROOT / "src" / "sanny_crypto" / "paper" / "scheduler.py").read_text(
        encoding="utf-8"
    )
    assert "self._running = True" in scheduler
    assert "self._pass_active = True" in scheduler
    assert "running=self._running or self._pass_active" in scheduler


def test_paper_scheduler_cron_avoids_the_top_of_the_hour():
    workflow = (ROOT / ".github" / "workflows" / "crypto-paper-scheduler.yml").read_text(
        encoding="utf-8"
    )
    assert 'cron: "2/5 * * * *"' in workflow
    assert 'cron: "*/5 * * * *"' not in workflow
