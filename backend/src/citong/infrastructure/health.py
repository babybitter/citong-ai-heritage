"""Bounded protocol probes. Never serialize driver exceptions or credentials."""

from contextlib import closing

import boto3
import psycopg
import redis
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from citong.settings import Settings


def database_health(settings: Settings) -> dict[str, str]:
    if not settings.database_url:
        return {"status": "not_configured", "code": "database_configuration_missing"}
    try:
        with (
            psycopg.connect(settings.database_url.get_secret_value(), connect_timeout=2) as conn,
            conn.cursor() as cursor,
        ):
            cursor.execute("SELECT 1")
            if cursor.fetchone() != (1,):
                return {"status": "unavailable", "code": "database_probe_invalid"}
    except psycopg.Error:
        return {"status": "unavailable", "code": "database_connection_or_auth_failed"}
    return {"status": "ready", "code": "database_select_ok"}


def object_client(settings: Settings):
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key.get_secret_value(),
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name="us-east-1",
        config=Config(
            connect_timeout=2,
            read_timeout=2,
            retries={"total_max_attempts": 1},
            s3={"addressing_style": "path"},
            signature_version="s3v4",
        ),
    )


def storage_health(settings: Settings) -> dict[str, str]:
    if not all(
        [settings.s3_endpoint, settings.s3_access_key, settings.s3_secret_key, settings.s3_bucket]
    ):
        return {"status": "not_configured", "code": "storage_configuration_missing"}
    try:
        with closing(object_client(settings)) as client:
            client.head_bucket(Bucket=settings.s3_bucket)
    except ClientError as exc:
        http_status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        code = {
            401: "storage_auth_denied",
            403: "storage_auth_denied",
            404: "storage_bucket_missing",
        }.get(http_status, "storage_service_error")
        return {"status": "unavailable", "code": code}
    except (BotoCoreError, ValueError):
        return {"status": "unavailable", "code": "storage_connection_failed"}
    return {"status": "ready", "code": "storage_authenticated_head_ok"}


def queue_health(settings: Settings) -> dict[str, str]:
    if not settings.redis_url:
        return {"status": "not_configured", "code": "queue_configuration_missing"}
    try:
        with redis.Redis.from_url(
            settings.redis_url.get_secret_value(),
            socket_connect_timeout=2,
            socket_timeout=2,
            retry_on_timeout=False,
        ) as client:
            if not client.ping():
                return {"status": "unavailable", "code": "queue_ping_invalid"}
    except (redis.RedisError, ValueError):
        return {"status": "unavailable", "code": "queue_connection_or_auth_failed"}
    return {"status": "ready", "code": "queue_ping_ok"}


def dependency_health(settings: Settings) -> dict[str, dict[str, str]]:
    return {
        "database": database_health(settings),
        "storage": storage_health(settings),
        "queue": queue_health(settings),
    }
