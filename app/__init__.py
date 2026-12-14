import os
import re
import time

import click
from flask import Flask, g, request
from flask_cors import CORS
from flask_jwt_extended import JWTManager, get_jwt_identity, verify_jwt_in_request
from flask_marshmallow import Marshmallow
from flask_restx import Api
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.flask import FlaskInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import REGISTRY, CollectorRegistry
from prometheus_flask_exporter import PrometheusMetrics
from werkzeug.middleware.proxy_fix import ProxyFix

from app.adapters.statistics import (
    RedisProjectMaterialStatistics,
    RedisProjectWorkStatistics,
    create_redis_client,
)
from app.database import init_db, set_db_globals, setup_listeners
from app.database.vacuum import start_background_task
from app.error_handlers import setup_error_handlers
from app.routes import register_namespaces, register_routes
from app.web.auth.jwt_callbacks import configure_jwt_callbacks
from app.utils.db_setting_tables import (
    set_admin,
    set_api_key_permissions,
    set_object_status,
    set_roles,
    set_system_settings,
)
from config import DevelopmentConfig, TestingConfig
from logger import setup_logger

authorizations = {
    "Bearer": {
        "type": "apiKey",
        "in": "header",
        "name": "Authorization",
        "description": "Добавьте JWT-токен в формате: Bearer <jwt_token>",
    },
    "API-Key": {
        "type": "apiKey",
        "in": "header",
        "name": "API-Key",
        "description": "Передайте API ключ в заголовке API-Key",
    },
}


ma = Marshmallow()


def setup_metrics(
    app: Flask, registry: CollectorRegistry = REGISTRY
) -> PrometheusMetrics:
    """Configure bounded application metrics for a Flask instance."""
    metrics = PrometheusMetrics(
        app,
        group_by="url_rule",
        excluded_paths=[r"^/metrics$"],
        registry=registry,
    )
    if "app_info" not in registry._names_to_collectors:
        # APP_VERSION is set by the production image build; local and dev/stage runs report "dev".
        metrics.info(
            "app_info",
            "Описание приложения",
            version=os.getenv("APP_VERSION") or "dev",
        )
    return metrics


def setup_tracing(app: Flask) -> None:
    """Configure OTLP trace export for a running application."""
    provider = TracerProvider(
        resource=Resource.create({"service.name": app.config["OTEL_SERVICE_NAME"]})
    )
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(
                endpoint=app.config["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"],
                timeout=app.config["OTEL_EXPORTER_OTLP_TIMEOUT"],
            )
        )
    )
    FlaskInstrumentor().instrument_app(app, tracer_provider=provider)


def create_app(config_name="development", *, start_background_tasks=True):
    """Функция для создания экземпляра приложения"""
    app = Flask(__name__)
    # Выбираем конфигурацию
    if config_name == "development":
        setup_metrics(app)
        app.config.from_object(DevelopmentConfig)
    elif config_name == "testing":
        app.config.from_object(TestingConfig)
    elif config_name == "local_development":
        app.config.from_object(DevelopmentConfig)
    else:
        raise ValueError(f"Неизвестное имя конфигурации: {config_name}")

    if config_name != "testing":
        setup_tracing(app)

    # from_url создаёт pool, но не выполняет сетевой запрос. Это сохраняет
    # запуск приложения независимым от доступности Redis до первого обращения.
    app.extensions["redis"] = create_redis_client(app.config["REDIS_URL"])

    @app.cli.command("rebuild-project-work-statistics")
    def rebuild_project_work_statistics() -> None:
        """Populate Redis aggregates for all existing project specifications."""
        count = RedisProjectWorkStatistics(app.extensions["redis"]).recalculate_all()
        click.echo(f"Rebuilt project-work statistics for {count} projects")

    @app.cli.command("rebuild-project-material-statistics")
    def rebuild_project_material_statistics() -> None:
        """Populate Redis material aggregates for all existing project specifications."""
        count = RedisProjectMaterialStatistics(
            app.extensions["redis"]
        ).recalculate_all()
        click.echo(f"Rebuilt project-material statistics for {count} projects")

    # Добавляем ProxyFix для корректной обработки заголовков от прокси-сервера
    app.wsgi_app = ProxyFix(
        app.wsgi_app,
        x_for=1,  # Используем 1 прокси для заголовка X-Forwarded-For
        x_proto=1,  # Учитываем X-Forwarded-Proto (HTTP/HTTPS)
        x_host=1,  # Учитываем X-Forwarded-Host
        x_port=1,  # Учитываем X-Forwarded-Port
    )
    # Инициализация базы данных
    engine, Session, Base = init_db(app.config["SQLALCHEMY_DATABASE_URI"], config_name)
    set_db_globals(engine, Session, Base)
    logger = setup_logger()
    logger.info("База данных успешно инициализирована.", extra={"login": "init"})

    # Запуск фоновой задачи при старте приложения

    # Инициализация ролей и админа

    set_roles()

    set_admin()

    set_api_key_permissions()

    set_system_settings()

    set_object_status()

    if config_name != "testing" and start_background_tasks:
        setup_listeners()
        with app.app_context():
            start_background_task()

    # Инициализация JWT
    try:
        jwt = JWTManager(app)
        configure_jwt_callbacks(app, jwt)
        logger.info(
            f"JWT инициализирован. {app.config['JWT_ACCESS_TOKEN_EXPIRES']}",
            extra={"login": "init"},
        )
    except Exception as e:
        logger.error(f"Ошибка при инициализации JWT: {e}", extra={"login": "init"})
        raise

    # Регистрация маршрутов
    try:
        register_routes(app)
        logger.info("Маршруты успешно зарегистрированы.", extra={"login": "init"})
    except Exception as e:
        logger.error(f"Ошибка при регистрации маршрутов: {e}", extra={"login": "init"})
        raise

    # Инициализация Marshmallow
    ma.init_app(app)

    # Инициализация API
    api = Api(
        app,
        doc="/swagger",
        security=[{"Bearer": []}, {"API-Key": []}],
        authorizations=authorizations,
    )
    # Регистрация маршрутов
    register_namespaces(api)

    setup_error_handlers(app)

    @app.before_request
    def inject_user_info():
        try:
            verify_jwt_in_request(optional=True)
            g.user_info = get_jwt_identity() or "anonymous"
        except Exception:
            g.user_info = "anonymous"

    @app.before_request
    def start_timer():
        g.start_time = time.time()

    @app.after_request
    def log_request(response):
        try:
            path = request.path

            # Не логируем /metrics
            if path == "/metrics":
                return response

            duration = time.time() - g.get("start_time", time.time())
            method = request.method
            status = response.status_code
            user_agent = request.headers.get("User-Agent", "unknown")
            user_info = getattr(g, "user_info", "anonymous")

            logger.info(
                f"{method} {path} {status} {round(duration * 1000)}ms {user_agent}",
                extra={"login": user_info},
            )
        except Exception as e:
            logger.error(f"Error while logging request: {e}")
        return response

    # Cookies from the frontend require an explicit origin and credentials.
    configured_origin = app.config.get("ORIGIN")
    frontend_origin = (
        f"https://{configured_origin}"
        if configured_origin and "://" not in configured_origin
        else configured_origin
    )
    if frontend_origin:
        cors_origins = [frontend_origin]
        if config_name in {"development", "local_development", "testing"}:
            cors_origins.extend(
                [
                    re.compile(r"^https?://localhost(?::[0-9]+)?$"),
                    re.compile(r"^https?://127\.0\.0\.1(?::[0-9]+)?$"),
                ]
            )
        CORS(
            app,
            resources={r"/*": {"origins": cors_origins}},
            supports_credentials=True,
        )
    else:
        CORS(app, resources={r"/*": {"origins": "*"}})

    return app
