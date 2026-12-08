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


def test_paper_scheduler_periodic_trigger_remains_paused_until_approved():
    workflow = (ROOT / ".github" / "workflows" / "crypto-paper-scheduler.yml").read_text(
        encoding="utf-8"
    )
    assert "schedule:" not in workflow
    assert "workflow_dispatch:" in workflow
    assert "The periodic schedule is intentionally paused" in workflow



def test_historical_backfill_worker_can_initialize_for_on_demand_triggers_without_autostart():
    from types import SimpleNamespace

    from pydantic import SecretStr

    from sanny_crypto.main import _historical_backfill_worker_mode

    github_settings = SimpleNamespace(
        paper_position_scheduler_autostart=False,
        market_data_candle_refresh_enabled=False,
        backfill_github_actions_mode=True,
        backfill_admin_token=None,
    )
    cron_settings = SimpleNamespace(
        paper_position_scheduler_autostart=False,
        market_data_candle_refresh_enabled=False,
        backfill_github_actions_mode=False,
        backfill_admin_token=SecretStr("x" * 40),
    )

    assert _historical_backfill_worker_mode(
        github_settings, paper_scheduler_enabled=False
    ) == (True, False)
    assert _historical_backfill_worker_mode(
        cron_settings, paper_scheduler_enabled=False
    ) == (True, False)


def test_historical_backfill_background_loop_still_requires_all_operator_gates():
    from types import SimpleNamespace

    from pydantic import SecretStr

    from sanny_crypto.main import _historical_backfill_worker_mode

    settings = SimpleNamespace(
        paper_position_scheduler_autostart=True,
        market_data_candle_refresh_enabled=True,
        backfill_github_actions_mode=False,
        backfill_admin_token=SecretStr("x" * 40),
    )
    assert _historical_backfill_worker_mode(
        settings, paper_scheduler_enabled=True
    ) == (True, True)

    settings.paper_position_scheduler_autostart = False
    assert _historical_backfill_worker_mode(
        settings, paper_scheduler_enabled=True
    ) == (True, False)

    settings.paper_position_scheduler_autostart = True
    settings.backfill_github_actions_mode = True
    assert _historical_backfill_worker_mode(
        settings, paper_scheduler_enabled=True
    ) == (True, False)


def test_historical_backfill_worker_stays_uninitialized_without_trigger_or_background_gate():
    from types import SimpleNamespace

    from sanny_crypto.main import _historical_backfill_worker_mode

    settings = SimpleNamespace(
        paper_position_scheduler_autostart=False,
        market_data_candle_refresh_enabled=False,
        backfill_github_actions_mode=False,
        backfill_admin_token=None,
    )
    assert _historical_backfill_worker_mode(
        settings, paper_scheduler_enabled=False
    ) == (False, False)
