import pytest
from pydantic import ValidationError

from metanoia_ai.config import MissingLlmSettingError, Settings

REQUIRED_VARS = {
    "DATABASE_URL": "postgresql://user:fake-password@localhost:5432/test",
    "JWT_SECRET": "test-secret-at-least-32-bytes-long!!",
    "JWT_ISSUER": "METANOIA",
    "JWT_AUDIENCE": "METANOIA.Client",
    "BACKEND_BASE_URL": "https://backend.example.test",
}
LLM_VARS = {
    "LLM_MODEL": "fake-flash-lite",
    "GEMINI_API_KEY": "fake-gemini-key",
    "LLM_INPUT_PRICE_PER_1M": "0.1",
    "LLM_OUTPUT_PRICE_PER_1M": "0.4",
}
SIMILAR_VARS = [
    "SIMILAR_MIN_SIMILARITY",
    "SIMILAR_RRF_K",
    "SIMILAR_BRANCH_LIMIT",
    "SIMILAR_DEFAULT_LIMIT",
    "SIMILAR_EMBED_TIMEOUT_SECONDS",
]
CHAT_VARS = [
    "CHAT_HISTORY_LIMIT",
    "CHAT_MESSAGE_MAX_CHARS",
    "BREAKDOWN_MIN_SUBTASKS",
    "BREAKDOWN_MAX_SUBTASKS",
    "BREAKDOWN_MIN_MINUTES",
    "BREAKDOWN_MAX_MINUTES",
    "BREAKDOWN_MANUAL_MAX_MINUTES",
    "BREAKDOWN_WARNING_RATIO",
    "CHAT_LLM_TIMEOUT_SECONDS",
]
PROJECT_CHAT_VARS = [
    "CHAT_PROJECT_MESSAGE_MAX_CHARS",
    "CHAT_PROJECT_HISTORY_LIMIT",
    "CHAT_PROJECT_PROMPT_MAX_CHARS",
    "CHAT_PROJECT_EXISTING_TITLES_LIMIT",
    "PROJECT_MAX_MILESTONES",
    "PROJECT_MAX_TASKS_PER_MILESTONE",
    "PROJECT_MAX_TASKS",
    "PROJECT_TASK_MIN_MINUTES",
    "PROJECT_TASK_MAX_MINUTES",
    "PROJECT_MANUAL_MIN_MINUTES",
    "PROJECT_MANUAL_MAX_MINUTES",
    "PROJECT_MILESTONE_TITLE_MAX_CHARS",
    "CHAT_DAILY_WORK_HOURS",
    "CHAT_PROJECT_LLM_TIMEOUT_SECONDS",
    "CHAT_PROJECT_RETRY_BUDGET_SECONDS",
    "CHAT_PROJECT_MAX_RETRIES",
]
PRODUCTIVE_VARS = [
    "ONBOARDING_SELECTED_SCORE",
    "ONBOARDING_UNSELECTED_SCORE",
    "PRODUCTIVE_PRIOR_WEIGHT",
    "PRODUCTIVE_MIN_SESSION_MINUTES",
    "PRODUCTIVE_HOURS_WINDOW_DAYS",
    "PRODUCTIVE_LEARNING_PLANS",
]
BRIEFING_VARS = [
    "BRIEFING_TOP_COUNT",
    "BRIEFING_RISK_WINDOW_DAYS",
    "BRIEFING_AT_RISK_LIMIT",
    "BRIEFING_BIAS_MIN_K",
    "BRIEFING_BIAS_MIN_SAMPLES",
    "BRIEFING_SIMILAR_MIN_COUNT",
    "BRIEFING_SIMILAR_MIN_RATIO",
    "BRIEFING_SIMILAR_TIMEOUT_SECONDS",
    "BRIEFING_PRODUCTIVE_TOP_HOURS",
]
ANALYTICS_VARS = [
    "ANALYTICS_BIAS_MIN_SAMPLES",
    "ANALYTICS_BIAS_CONFIDENT_SAMPLES",
    "ANALYTICS_BIAS_NEUTRAL_BAND",
    "ANALYTICS_PROJECT_INSIGHT_MIN_PERCENT",
    "ANALYTICS_PROJECT_INSIGHT_MIN_TASKS",
    "ANALYTICS_INSIGHT_LIMIT",
    "ANALYTICS_TASK_LIMIT_MAX",
]
ASSISTANT_VARS = [
    "ASSISTANT_LLM_TIMEOUT_SECONDS",
    "ASSISTANT_BACKEND_TIMEOUT_SECONDS",
    "ASSISTANT_TEXT_MAX_CHARS",
    "ASSISTANT_HISTORY_MAX_TURNS",
    "ASSISTANT_HISTORY_MAX_CHARS",
    "ASSISTANT_MIN_CONFIDENCE",
    "ASSISTANT_MATCH_MIN_SCORE",
    "ASSISTANT_MATCH_MIN_GAP",
]
DOCUMENT_VARS = [
    "BACKEND_DOWNLOAD_TIMEOUT_SECONDS",
    "CHAT_DOCUMENT_MAX_FILES",
    "CHAT_DOCUMENT_MAX_FILE_BYTES",
    "CHAT_DOCUMENT_MAX_CHARS",
    "CHAT_DOCUMENT_MAX_PDF_PAGES",
]
OPTIONAL_VARS = [
    "FALLBACK_LLM_BASE_URL",
    "FALLBACK_LLM_MODEL",
    "FALLBACK_LLM_API_KEY",
    "JWT_LEEWAY_SECONDS",
    "KBIAS_ALPHA",
    "KBIAS_INITIAL",
    "KBIAS_OUTLIER_RATIO",
    "SCHEDULE_WINDOW_DAYS",
    "SCHEDULE_MIN_CHUNK_MINUTES",
    "SCHEDULE_ROUND_MINUTES",
    "SCHEDULE_TOP_PRODUCTIVE_HOURS",
    "LLM_MAX_RETRIES",
    *LLM_VARS,
    "EMBEDDING_MODEL",
    "EMBEDDING_DIMENSIONS",
    "EMBEDDING_PRICE_PER_1M",
    "MEMORY_TEXT_MAX_CHARS",
    *SIMILAR_VARS,
    *CHAT_VARS,
    *PROJECT_CHAT_VARS,
    *PRODUCTIVE_VARS,
    *BRIEFING_VARS,
    *ANALYTICS_VARS,
    *ASSISTANT_VARS,
    *DOCUMENT_VARS,
]
EMBEDDING_VARS = {
    "GEMINI_API_KEY": "fake-gemini-key",
    "EMBEDDING_MODEL": "fake-embedding",
    "EMBEDDING_PRICE_PER_1M": "0.15",
}


@pytest.fixture
def env(monkeypatch):
    """Set the required variables and clear the optional ones."""
    for name, value in REQUIRED_VARS.items():
        monkeypatch.setenv(name, value)
    for name in OPTIONAL_VARS:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def load() -> Settings:
    # _env_file=None: never read the real .env in tests.
    return Settings(_env_file=None)


def test_reads_values_from_env(env):
    settings = load()
    assert settings.database_url.get_secret_value() == REQUIRED_VARS["DATABASE_URL"]
    assert settings.jwt_secret.get_secret_value() == REQUIRED_VARS["JWT_SECRET"]
    assert settings.jwt_issuer == "METANOIA"
    assert settings.jwt_audience == "METANOIA.Client"


def test_defaults(env):
    settings = load()
    assert settings.jwt_leeway_seconds == 300
    assert settings.kbias_alpha == 0.2
    assert settings.kbias_initial == 1.3
    assert settings.kbias_outlier_ratio == 5.0
    assert settings.schedule_window_days == 14
    assert settings.schedule_min_chunk_minutes == 30
    assert settings.schedule_round_minutes == 5
    assert settings.schedule_top_productive_hours == 3
    assert settings.overrun_extra_minutes_max == 480
    assert settings.schedule_lunch_break == "12:00-13:00"
    assert settings.llm_max_retries == 2


def test_t1_old_daily_limit_variable_is_ignored(env):
    # Setting removed (BR-86); an old value left on Azure must not stop the app.
    env.setenv("QUOTA_DAILY_MAX", "50")
    assert not hasattr(load(), "quota_daily_max")


def test_starts_without_llm_settings(env):
    settings = load()
    assert settings.llm_model is None
    assert settings.gemini_api_key is None


def test_empty_value_counts_as_not_set(env):
    # Copying .env.example as-is must not stop the app.
    for name in LLM_VARS:
        env.setenv(name, "")
    settings = load()
    assert settings.llm_input_price_per_1m is None


def test_llm_config_when_all_set(env):
    for name, value in LLM_VARS.items():
        env.setenv(name, value)
    config = load().llm_config()
    assert config.model == "fake-flash-lite"
    assert config.api_key.get_secret_value() == "fake-gemini-key"
    assert config.max_retries == 2
    assert config.input_price_per_1m == 0.1
    assert config.output_price_per_1m == 0.4


@pytest.mark.parametrize("name", list(LLM_VARS))
def test_llm_config_fails_when_one_is_missing(env, name):
    for other, value in LLM_VARS.items():
        if other != name:
            env.setenv(other, value)
    settings = load()  # the app still starts
    with pytest.raises(MissingLlmSettingError, match=name):
        settings.llm_config()


def test_llm_error_does_not_show_secret(env):
    env.setenv("GEMINI_API_KEY", "fake-gemini-key")
    with pytest.raises(MissingLlmSettingError) as error:
        load().llm_config()
    assert "fake-gemini-key" not in str(error.value)


def test_values_can_be_changed(env):
    env.setenv("JWT_LEEWAY_SECONDS", "60")
    env.setenv("KBIAS_ALPHA", "0.3")
    env.setenv("KBIAS_INITIAL", "1.25")
    env.setenv("KBIAS_OUTLIER_RATIO", "4")
    settings = load()
    assert settings.jwt_leeway_seconds == 60
    assert settings.kbias_alpha == 0.3
    assert settings.kbias_initial == 1.25
    assert settings.kbias_outlier_ratio == 4


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("JWT_LEEWAY_SECONDS", "-1"),
        ("KBIAS_ALPHA", "0"),
        ("KBIAS_ALPHA", "0.31"),  # the DB rejects alpha > 0.30
        ("KBIAS_INITIAL", "0.4"),
        ("KBIAS_INITIAL", "3.1"),
        ("KBIAS_OUTLIER_RATIO", "1"),
        ("SCHEDULE_WINDOW_DAYS", "0"),
        ("SCHEDULE_MIN_CHUNK_MINUTES", "0"),
        ("SCHEDULE_ROUND_MINUTES", "0"),
        ("SCHEDULE_ROUND_MINUTES", "61"),
        ("SCHEDULE_TOP_PRODUCTIVE_HOURS", "0"),
        ("SCHEDULE_TOP_PRODUCTIVE_HOURS", "25"),
        ("LLM_MAX_RETRIES", "-1"),
        ("LLM_INPUT_PRICE_PER_1M", "-0.1"),
        ("LLM_OUTPUT_PRICE_PER_1M", "-0.1"),
    ],
)
def test_bad_values_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


@pytest.mark.parametrize("name", list(REQUIRED_VARS))
def test_missing_required_value_fails(env, name):
    env.delenv(name)
    with pytest.raises(ValidationError):
        load()


def test_secrets_are_hidden_when_printed(env):
    env.setenv("GEMINI_API_KEY", "fake-gemini-key")
    settings = load()
    for secret in ["fake-password", REQUIRED_VARS["JWT_SECRET"], "fake-gemini-key"]:
        assert secret not in repr(settings)
        assert secret not in str(settings)


# --- embedding (FR-19) ---


def test_embedding_defaults(env):
    settings = load()
    assert settings.embedding_model is None
    assert settings.embedding_price_per_1m is None
    assert settings.embedding_dimensions == 1536
    assert settings.memory_text_max_chars == 1000


def test_embedding_config_when_all_set(env):
    for name, value in EMBEDDING_VARS.items():
        env.setenv(name, value)
    config = load().embedding_config()
    assert config.model == "fake-embedding"
    assert config.api_key.get_secret_value() == "fake-gemini-key"
    assert config.dimensions == 1536
    assert config.price_per_1m == 0.15


def test_embedding_config_does_not_need_llm_settings(env):
    # Only the shared key: no LLM_MODEL, no LLM prices.
    for name, value in EMBEDDING_VARS.items():
        env.setenv(name, value)
    assert load().embedding_config().model == "fake-embedding"


@pytest.mark.parametrize("name", list(EMBEDDING_VARS))
def test_embedding_config_fails_when_one_is_missing(env, name):
    for other, value in EMBEDDING_VARS.items():
        if other != name:
            env.setenv(other, value)
    settings = load()  # the app still starts
    with pytest.raises(MissingLlmSettingError, match=name):
        settings.embedding_config()


def test_embedding_error_does_not_show_secret(env):
    env.setenv("GEMINI_API_KEY", "fake-gemini-key")
    with pytest.raises(MissingLlmSettingError) as error:
        load().embedding_config()
    assert "fake-gemini-key" not in str(error.value)


def test_embedding_values_can_be_changed(env):
    env.setenv("EMBEDDING_DIMENSIONS", "768")
    env.setenv("MEMORY_TEXT_MAX_CHARS", "500")
    settings = load()
    assert settings.embedding_dimensions == 768
    assert settings.memory_text_max_chars == 500


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("EMBEDDING_DIMENSIONS", "0"),
        ("EMBEDDING_PRICE_PER_1M", "-0.1"),
        ("MEMORY_TEXT_MAX_CHARS", "0"),
    ],
)
def test_bad_embedding_values_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


# --- similar tasks (FR-09) ---


def test_similar_defaults(env):
    settings = load()
    assert settings.similar_min_similarity == 0.5
    assert settings.similar_rrf_k == 60
    assert settings.similar_branch_limit == 20
    assert settings.similar_default_limit == 5
    assert settings.similar_embed_timeout_seconds == 1.5


def test_similar_values_can_be_changed(env):
    env.setenv("SIMILAR_MIN_SIMILARITY", "0.65")
    env.setenv("SIMILAR_RRF_K", "30")
    env.setenv("SIMILAR_BRANCH_LIMIT", "50")
    env.setenv("SIMILAR_DEFAULT_LIMIT", "10")
    env.setenv("SIMILAR_EMBED_TIMEOUT_SECONDS", "2")
    settings = load()
    assert settings.similar_min_similarity == 0.65
    assert settings.similar_rrf_k == 30
    assert settings.similar_branch_limit == 50
    assert settings.similar_default_limit == 10
    assert settings.similar_embed_timeout_seconds == 2


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SIMILAR_MIN_SIMILARITY", "-0.1"),
        ("SIMILAR_MIN_SIMILARITY", "1.1"),
        ("SIMILAR_RRF_K", "0"),
        ("SIMILAR_BRANCH_LIMIT", "0"),
        ("SIMILAR_BRANCH_LIMIT", "101"),
        ("SIMILAR_DEFAULT_LIMIT", "0"),
        ("SIMILAR_DEFAULT_LIMIT", "11"),
        ("SIMILAR_EMBED_TIMEOUT_SECONDS", "0"),
    ],
)
def test_bad_similar_values_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


# --- task chat (FR-08a) ---


def test_chat_defaults(env):
    settings = load()
    assert settings.chat_history_limit == 20
    assert settings.chat_message_max_chars == 2000
    assert (settings.breakdown_min_subtasks, settings.breakdown_max_subtasks) == (2, 10)
    assert (settings.breakdown_min_minutes, settings.breakdown_max_minutes) == (5, 120)
    assert settings.breakdown_manual_max_minutes == 480
    assert settings.breakdown_warning_ratio == 0.3
    assert settings.chat_llm_timeout_seconds == 20


def test_chat_values_can_be_changed(env):
    env.setenv("CHAT_HISTORY_LIMIT", "10")
    env.setenv("BREAKDOWN_MAX_SUBTASKS", "8")
    env.setenv("BREAKDOWN_WARNING_RATIO", "0.5")
    settings = load()
    assert settings.chat_history_limit == 10
    assert settings.breakdown_max_subtasks == 8
    assert settings.breakdown_warning_ratio == 0.5


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CHAT_HISTORY_LIMIT", "0"),
        ("CHAT_MESSAGE_MAX_CHARS", "0"),
        ("BREAKDOWN_MIN_SUBTASKS", "0"),
        ("BREAKDOWN_MIN_MINUTES", "0"),
        ("BREAKDOWN_WARNING_RATIO", "0"),
        ("CHAT_LLM_TIMEOUT_SECONDS", "9"),
    ],
)
def test_bad_chat_values_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"BREAKDOWN_MIN_SUBTASKS": "11"}, id="min-subtasks-over-max"),
        pytest.param({"BREAKDOWN_MIN_MINUTES": "121"}, id="min-minutes-over-max"),
        pytest.param({"BREAKDOWN_MAX_MINUTES": "500"}, id="ai-max-over-manual-max"),
    ],
)
def test_breakdown_ranges_must_make_sense(env, changes):
    for name, value in changes.items():
        env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


# --- project chat (FR-08b-1) ---


def test_project_chat_defaults(env):
    s = load()
    assert s.chat_project_message_max_chars == 8000
    assert s.chat_project_history_limit == 20  # FR-08b-6
    assert s.chat_project_prompt_max_chars == 30000
    assert s.chat_project_existing_titles_limit == 50
    assert (s.project_max_milestones, s.project_max_tasks_per_milestone) == (8, 15)
    assert s.project_max_tasks == 40
    assert (s.project_task_min_minutes, s.project_task_max_minutes) == (15, 480)
    assert (s.project_manual_min_minutes, s.project_manual_max_minutes) == (5, 960)
    assert s.project_milestone_title_max_chars == 150
    assert s.chat_daily_work_hours == 6
    assert s.chat_project_llm_timeout_seconds == 30
    assert s.chat_project_retry_budget_seconds == 40
    assert s.chat_project_max_retries == 1


def test_project_chat_values_can_be_changed(env):
    env.setenv("PROJECT_MAX_TASKS", "30")
    env.setenv("CHAT_DAILY_WORK_HOURS", "7.5")
    env.setenv("CHAT_PROJECT_MAX_RETRIES", "0")
    s = load()
    assert s.project_max_tasks == 30
    assert s.chat_daily_work_hours == 7.5
    assert s.chat_project_max_retries == 0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CHAT_PROJECT_MESSAGE_MAX_CHARS", "0"),
        ("CHAT_PROJECT_HISTORY_LIMIT", "0"),
        ("CHAT_PROJECT_EXISTING_TITLES_LIMIT", "-1"),
        ("PROJECT_MAX_MILESTONES", "0"),
        ("PROJECT_TASK_MIN_MINUTES", "0"),
        ("PROJECT_MILESTONE_TITLE_MAX_CHARS", "151"),  # longer than the DB column
        ("CHAT_DAILY_WORK_HOURS", "0"),
        ("CHAT_DAILY_WORK_HOURS", "25"),
        ("CHAT_PROJECT_LLM_TIMEOUT_SECONDS", "9"),
        ("CHAT_PROJECT_RETRY_BUDGET_SECONDS", "0"),
        ("CHAT_PROJECT_MAX_RETRIES", "3"),
        ("CHAT_PROJECT_MAX_RETRIES", "-1"),
    ],
)
def test_bad_project_chat_values_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param(
            {"PROJECT_MAX_TASKS_PER_MILESTONE": "41"}, id="per-milestone-over-total"
        ),
        pytest.param({"PROJECT_TASK_MIN_MINUTES": "481"}, id="ai-min-over-ai-max"),
        pytest.param(
            {
                "PROJECT_MANUAL_MIN_MINUTES": "961",
                "PROJECT_TASK_MIN_MINUTES": "961",
                "PROJECT_TASK_MAX_MINUTES": "961",
            },
            id="manual-min-over-manual-max",
        ),
        pytest.param({"PROJECT_MANUAL_MIN_MINUTES": "20"}, id="manual-min-over-ai-min"),
        pytest.param({"PROJECT_TASK_MAX_MINUTES": "1000"}, id="ai-max-over-manual-max"),
        pytest.param(
            {"CHAT_PROJECT_MESSAGE_MAX_CHARS": "40000"}, id="message-over-prompt"
        ),
    ],
)
def test_project_ranges_must_make_sense(env, changes):
    for name, value in changes.items():
        env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


# --- productive hours (FR-18) ---


def test_productive_defaults(env):
    s = load()
    assert s.onboarding_selected_score == 0.8
    assert s.onboarding_unselected_score == 0.3
    assert s.productive_prior_weight == 5
    assert s.productive_min_session_minutes == 25
    assert s.productive_hours_window_days == 90
    assert s.productive_learning_plans == ("Premium",)
    assert s.assistant_plans == ("Premium",)


def test_productive_values_can_be_changed(env):
    env.setenv("ONBOARDING_SELECTED_SCORE", "0.9")
    env.setenv("ONBOARDING_UNSELECTED_SCORE", "0.2")
    env.setenv("PRODUCTIVE_PRIOR_WEIGHT", "2.5")
    env.setenv("PRODUCTIVE_MIN_SESSION_MINUTES", "30")
    env.setenv("PRODUCTIVE_HOURS_WINDOW_DAYS", "60")
    env.setenv("PRODUCTIVE_LEARNING_PLANS", " Cao cấp , Tiêu chuẩn ")
    s = load()
    assert (s.onboarding_selected_score, s.onboarding_unselected_score) == (0.9, 0.2)
    assert s.productive_prior_weight == 2.5
    assert s.productive_min_session_minutes == 30
    assert s.productive_hours_window_days == 60
    assert s.productive_learning_plans == ("Cao cấp", "Tiêu chuẩn")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ONBOARDING_SELECTED_SCORE", "1.1"),
        ("ONBOARDING_UNSELECTED_SCORE", "-0.1"),
        ("PRODUCTIVE_PRIOR_WEIGHT", "0"),
        ("PRODUCTIVE_MIN_SESSION_MINUTES", "0"),
        ("PRODUCTIVE_HOURS_WINDOW_DAYS", "0"),
        ("PRODUCTIVE_LEARNING_PLANS", "Cao cấp,,Tiêu chuẩn"),
    ],
)
def test_bad_productive_values_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


@pytest.mark.parametrize(("selected", "unselected"), [("0.3", "0.3"), ("0.2", "0.3")])
def test_selected_score_must_be_higher(env, selected, unselected):
    env.setenv("ONBOARDING_SELECTED_SCORE", selected)
    env.setenv("ONBOARDING_UNSELECTED_SCORE", unselected)
    with pytest.raises(ValidationError):
        load()


# --- daily briefing (FR-12) ---


def test_briefing_defaults(env):
    s = load()
    assert s.briefing_top_count == 3
    assert s.briefing_risk_window_days == 14
    assert s.briefing_at_risk_limit == 5
    assert s.briefing_bias_min_k == 1.1
    assert s.briefing_bias_min_samples == 5  # T16: same as the analytics threshold
    assert s.briefing_similar_min_count == 2
    assert s.briefing_similar_min_ratio == 1.3
    assert s.briefing_similar_timeout_seconds == 3
    assert s.briefing_productive_top_hours == 3


def test_briefing_values_can_be_changed(env):
    env.setenv("BRIEFING_TOP_COUNT", "5")
    env.setenv("BRIEFING_RISK_WINDOW_DAYS", "7")
    env.setenv("BRIEFING_BIAS_MIN_K", "1.2")
    env.setenv("BRIEFING_SIMILAR_TIMEOUT_SECONDS", "1.5")
    s = load()
    assert s.briefing_top_count == 5
    assert s.briefing_risk_window_days == 7
    assert s.briefing_bias_min_k == 1.2
    assert s.briefing_similar_timeout_seconds == 1.5


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("BRIEFING_TOP_COUNT", "0"),
        ("BRIEFING_TOP_COUNT", "11"),
        ("BRIEFING_RISK_WINDOW_DAYS", "0"),
        ("BRIEFING_AT_RISK_LIMIT", "0"),
        ("BRIEFING_BIAS_MIN_K", "1"),  # "0% more time" makes no sense
        ("BRIEFING_BIAS_MIN_K", "3.1"),  # K never goes above 3.0
        ("BRIEFING_BIAS_MIN_SAMPLES", "0"),
        ("BRIEFING_SIMILAR_MIN_COUNT", "0"),
        ("BRIEFING_SIMILAR_MIN_RATIO", "1"),
        ("BRIEFING_SIMILAR_TIMEOUT_SECONDS", "0"),
        ("BRIEFING_PRODUCTIVE_TOP_HOURS", "0"),
        ("BRIEFING_PRODUCTIVE_TOP_HOURS", "25"),
    ],
)
def test_bad_briefing_values_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


# --- project chat documents (FR-08b-2) ---


def test_document_defaults(env):
    s = load()
    assert s.backend_base_url == "https://backend.example.test"
    assert s.backend_download_timeout_seconds == 15
    assert s.chat_document_max_files == 3
    assert s.chat_document_max_file_bytes == 20 * 1024 * 1024
    assert s.chat_document_max_chars == 80_000
    assert s.chat_document_max_pdf_pages == 100


def test_document_values_can_be_changed(env):
    env.setenv("CHAT_DOCUMENT_MAX_FILES", "2")
    env.setenv("CHAT_DOCUMENT_MAX_CHARS", "200000")
    env.setenv("BACKEND_DOWNLOAD_TIMEOUT_SECONDS", "7.5")
    s = load()
    assert s.chat_document_max_files == 2
    assert s.chat_document_max_chars == 200_000
    assert s.backend_download_timeout_seconds == 7.5


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("BACKEND_BASE_URL", "backend.example.test"),  # no http(s)://
        ("BACKEND_DOWNLOAD_TIMEOUT_SECONDS", "0"),
        ("BACKEND_DOWNLOAD_TIMEOUT_SECONDS", "-1"),
        ("CHAT_DOCUMENT_MAX_FILES", "0"),
        ("CHAT_DOCUMENT_MAX_FILES", "11"),
        ("CHAT_DOCUMENT_MAX_FILE_BYTES", "0"),
        ("CHAT_DOCUMENT_MAX_FILE_BYTES", "20971521"),  # over 20 MB
        ("CHAT_DOCUMENT_MAX_CHARS", "-1"),
        ("CHAT_DOCUMENT_MAX_CHARS", "200001"),  # #16
        ("CHAT_DOCUMENT_MAX_PDF_PAGES", "0"),
    ],
)
def test_bad_document_values_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


# --- personal analytics (FR-20) ---


def test_analytics_defaults(env):
    s = load()
    assert s.analytics_bias_min_samples == 5
    assert s.analytics_bias_confident_samples == 10
    assert s.analytics_bias_neutral_band == 0.10
    assert s.analytics_project_insight_min_percent == 20
    assert s.analytics_project_insight_min_tasks == 3
    assert s.analytics_insight_limit == 3
    assert s.analytics_task_limit_max == 200
    # FR-20 #13: the briefing and the Dashboard use the same sample threshold.
    assert s.briefing_bias_min_samples == s.analytics_bias_min_samples


def test_analytics_values_can_be_changed(env):
    env.setenv("ANALYTICS_BIAS_MIN_SAMPLES", "3")
    env.setenv("ANALYTICS_BIAS_NEUTRAL_BAND", "0.05")
    s = load()
    assert s.analytics_bias_min_samples == 3
    assert s.analytics_bias_neutral_band == 0.05


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ANALYTICS_BIAS_MIN_SAMPLES", "0"),
        ("ANALYTICS_BIAS_MIN_SAMPLES", "11"),  # above the confident threshold
        ("ANALYTICS_BIAS_CONFIDENT_SAMPLES", "0"),
        ("ANALYTICS_BIAS_NEUTRAL_BAND", "-0.1"),
        ("ANALYTICS_BIAS_NEUTRAL_BAND", "1"),
        ("ANALYTICS_PROJECT_INSIGHT_MIN_PERCENT", "0"),
        ("ANALYTICS_PROJECT_INSIGHT_MIN_TASKS", "0"),
        ("ANALYTICS_INSIGHT_LIMIT", "0"),
        ("ANALYTICS_TASK_LIMIT_MAX", "0"),
    ],
)
def test_bad_analytics_values_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


# --- voice assistant (FR-22) ---


def test_assistant_defaults(env):
    s = load()
    assert s.assistant_llm_timeout_seconds == 10
    assert s.assistant_backend_timeout_seconds == 5
    assert s.assistant_text_max_chars == 500
    assert s.assistant_history_max_turns == 6
    assert s.assistant_history_max_chars == 2000
    assert s.assistant_min_confidence == 0.5
    assert s.assistant_match_min_score == 0.8
    assert s.assistant_match_min_gap == 0.2
    assert s.assistant_local_router is True
    assert s.assistant_local_min_score == 0.45
    assert s.assistant_local_min_gap == 0.05


def test_assistant_values_can_be_changed(env):
    env.setenv("ASSISTANT_LLM_TIMEOUT_SECONDS", "12.5")
    env.setenv("ASSISTANT_HISTORY_MAX_TURNS", "0")
    s = load()
    assert s.assistant_llm_timeout_seconds == 12.5
    assert s.assistant_history_max_turns == 0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ASSISTANT_LLM_TIMEOUT_SECONDS", "9"),  # Gemini needs >= 10 s
        ("ASSISTANT_BACKEND_TIMEOUT_SECONDS", "0"),
        ("ASSISTANT_TEXT_MAX_CHARS", "0"),
        ("ASSISTANT_HISTORY_MAX_TURNS", "-1"),
        ("ASSISTANT_HISTORY_MAX_CHARS", "-1"),
        ("ASSISTANT_MIN_CONFIDENCE", "1.1"),
        ("ASSISTANT_MATCH_MIN_SCORE", "0"),
        ("ASSISTANT_MATCH_MIN_SCORE", "1.5"),
        ("ASSISTANT_MATCH_MIN_GAP", "1"),
    ],
)
def test_bad_assistant_values_are_rejected(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        load()


def test_lunch_break_setting(env):
    from datetime import time

    from metanoia_ai.domain.free_time import DailyBreak

    assert load().lunch_breaks() == (DailyBreak(time(12), time(13)),)
    env.setenv("SCHEDULE_LUNCH_BREAK", "11:30 - 12:30")
    assert load().lunch_breaks() == (DailyBreak(time(11, 30), time(12, 30)),)
    env.setenv("SCHEDULE_LUNCH_BREAK", "none")
    assert load().lunch_breaks() == ()


@pytest.mark.parametrize("value", ["noon", "13:00-12:00", "12:00"])
def test_bad_lunch_break_stops_the_app(env, value):
    env.setenv("SCHEDULE_LUNCH_BREAK", value)
    with pytest.raises(ValidationError):
        load()


def test_fallback_llm_is_off_by_default(env):
    assert load().fallback_llm() is None


@pytest.mark.parametrize(
    "values",
    [
        {"FALLBACK_LLM_MODEL": "llama"},
        {"FALLBACK_LLM_API_KEY": "fake-groq-key"},
        {"FALLBACK_LLM_MODEL": "llama", "FALLBACK_LLM_API_KEY": "  "},
    ],
)
def test_fallback_llm_needs_model_and_key(env, values):
    for name, value in values.items():
        env.setenv(name, value)
    assert load().fallback_llm() is None


def test_fallback_llm_when_set(env):
    env.setenv("FALLBACK_LLM_MODEL", "llama")
    env.setenv("FALLBACK_LLM_API_KEY", "fake-groq-key")
    config = load().fallback_llm()
    assert config.base_url == "https://api.groq.com/openai/v1"
    assert config.model == "llama"
    assert "fake-groq-key" not in repr(config)
