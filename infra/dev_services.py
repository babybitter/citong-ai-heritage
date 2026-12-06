import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime" / "infra"
NATIVE_ROOT = Path(
    os.environ.get(
        "CITONG_NATIVE_RUNTIME",
        str(
            Path(os.environ.get("LOCALAPPDATA", str(RUNTIME))) / "CitongZhihu" / "infra"
        ),
    )
)
PG_NAME = "postgresql-17.12-2-windows-x64-binaries.zip"
SW_NAME = "seaweedfs-4.56-windows_amd64.zip"
DOWNLOADS = [
    (PG_NAME, "https://get.enterprisedb.com/postgresql/" + PG_NAME),
    (
        PG_NAME + ".sha256",
        "https://get.enterprisedb.com/postgresql/" + PG_NAME + ".sha256",
    ),
    (
        SW_NAME,
        "https://github.com/seaweedfs/seaweedfs/releases/download/4.56/windows_amd64.zip",
    ),
    (
        SW_NAME + ".md5",
        "https://github.com/seaweedfs/seaweedfs/releases/download/4.56/windows_amd64.zip.md5",
    ),
]
PG_BIN = NATIVE_ROOT / "tools/postgres-17.12/pgsql/bin"
WEED = NATIVE_ROOT / "tools/seaweedfs-4.56/weed.exe"
VOLUME_LIMIT_MB = 64
MAX_VOLUMES = {"development": 4, "test": 32}


def capacity(environment):
    directory = NATIVE_ROOT / environment / "object-data"
    volumes = list(directory.rglob("*.dat")) if directory.exists() else []
    filesystem = directory if directory.exists() else NATIVE_ROOT
    return {
        "scope": "local filesystem counters; not writable-volume or S3 readiness proof",
        "configured_max_volumes_after_start": MAX_VOLUMES[environment],
        "configured_volume_limit_mb": VOLUME_LIMIT_MB,
        "existing_volume_files": len(volumes),
        "existing_volume_bytes": sum(path.stat().st_size for path in volumes),
        "filesystem_free_bytes": shutil.disk_usage(filesystem).free
        if filesystem.exists()
        else None,
        "note": "Metadata consumes slots too. Object deletion may retain log space until server compaction. A changed limit requires storage restart; verify actual write/read.",
    }


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def paths(environment):
    path = RUNTIME / environment
    assert path.resolve().is_relative_to(RUNTIME.resolve())
    return path


def prepare(environment):
    directory = paths(environment)
    credentials = directory / "credentials.json"
    if credentials.exists():
        values = json.loads(credentials.read_text(encoding="utf-8"))
    else:
        values = {
            key: secrets.token_hex(24)
            for key in ("pg_password", "redis_password", "s3_secret")
        }
        values["s3_access"] = "ct" + secrets.token_hex(10)
        write(credentials, json.dumps(values, indent=2))
    port_base = 18000 if environment == "development" else 28000
    values.update(
        environment=environment,
        database="citong_test" if environment == "test" else "citong_dev",
        user="ct_test" if environment == "test" else "ct_dev",
        bucket="citong-" + environment,
        pg_port=54329 if environment == "development" else 54330,
        redis_port=port_base + 379,
        s3_port=port_base + 333,
        master_port=port_base + 433,
        master_grpc=port_base + 434,
        volume_port=port_base + 435,
        volume_grpc=port_base + 436,
        filer_port=port_base + 437,
        filer_grpc=port_base + 438,
    )
    write(directory / "pg-password", values["pg_password"] + "\n")
    write(directory / "redis-password", values["redis_password"])
    write(
        directory / "redis.conf",
        "bind 0.0.0.0\nprotected-mode yes\nappendonly yes\nappendfsync everysec\ndir /data\nrequirepass "
        + values["redis_password"]
        + "\n",
    )
    env = {
        "CITONG_APP_ENV": environment,
        "CITONG_DATABASE_URL": f"postgresql://{values['user']}:{values['pg_password']}@127.0.0.1:{values['pg_port']}/{values['database']}",
        "CITONG_S3_ENDPOINT": f"http://127.0.0.1:{values['s3_port']}",
        "CITONG_S3_ACCESS_KEY": values["s3_access"],
        "CITONG_S3_SECRET_KEY": values["s3_secret"],
        "CITONG_S3_BUCKET": values["bucket"],
    }
    write(
        directory / "backend-native.env",
        "\n".join(k + "=" + str(v) for k, v in env.items()) + "\n",
    )
    if sys.platform == "win32":
        redis_url = "redis://127.0.0.1:6379/0"
        if environment == "test":
            port = 28380
            redis_url = f"redis://:{values['redis_password']}@127.0.0.1:{port}/0"
            write(
                directory / "redis-windows" / "redis.conf",
                f"bind 127.0.0.1\nprotected-mode yes\nport {port}\n"
                "dir ./\nappendonly yes\nappendfsync everysec\nlogfile redis.log\n"
                f"requirepass {values['redis_password']}\n",
            )
        windows_env = {**env, "CITONG_REDIS_URL": redis_url}
        write(
            directory / "backend-windows.env",
            "\n".join(f"{k}={v}" for k, v in windows_env.items()) + "\n",
        )
    env["CITONG_REDIS_URL"] = (
        f"redis://:{values['redis_password']}@127.0.0.1:{values['redis_port']}/0"
    )
    write(
        directory / "backend-compose.env",
        "\n".join(k + "=" + str(v) for k, v in env.items()) + "\n",
    )
    compose = {
        "COMPOSE_PROJECT_NAME": "citong-" + environment,
        "RUNTIME_DIR": directory.as_posix(),
        "PG_USER": values["user"],
        "PG_DATABASE": values["database"],
        "PG_PORT": values["pg_port"],
        "REDIS_PORT": values["redis_port"],
        "S3_PORT": values["s3_port"],
        "S3_ACCESS_KEY": values["s3_access"],
        "S3_SECRET_KEY": values["s3_secret"],
        "S3_BUCKET": values["bucket"],
        "S3_MAX_VOLUMES": MAX_VOLUMES[environment],
    }
    write(
        directory / "compose.env",
        "\n".join(k + "=" + str(v) for k, v in compose.items()) + "\n",
    )
    return values


def download_tools():
    if not str(NATIVE_ROOT).isascii():
        raise RuntimeError(
            "PostgreSQL Windows needs an ASCII native runtime path; set CITONG_NATIVE_RUNTIME to a dedicated ASCII directory"
        )
    download_dir = RUNTIME / "downloads"
    download_dir.mkdir(parents=True, exist_ok=True)
    for name, url in DOWNLOADS:
        target = download_dir / name
        if target.exists():
            continue
        temporary = target.with_suffix(target.suffix + ".partial")
        with (
            urllib.request.urlopen(url, timeout=45) as response,
            temporary.open("wb") as stream,
        ):
            while chunk := response.read(1024 * 1024):
                stream.write(chunk)
        temporary.replace(target)
    for name, algorithm, target in [
        (PG_NAME, "sha256", NATIVE_ROOT / "tools/postgres-17.12"),
        (SW_NAME, "md5", NATIVE_ROOT / "tools/seaweedfs-4.56"),
    ]:
        archive = download_dir / name
        expected = (download_dir / (name + "." + algorithm)).read_text().split()[0]
        actual = hashlib.new(algorithm, archive.read_bytes()).hexdigest()
        if actual != expected:
            raise RuntimeError("Official archive checksum mismatch: " + name)
        with zipfile.ZipFile(archive) as files:
            for member in files.infolist():
                if name == PG_NAME and not any(
                    member.filename.startswith(prefix)
                    for prefix in ("pgsql/bin/", "pgsql/lib/", "pgsql/share/")
                ):
                    continue
                resolved = (target / member.filename).resolve()
                if not resolved.is_relative_to(target.resolve()):
                    raise RuntimeError("Unsafe archive member")
                if resolved.is_file() and not member.is_dir():
                    if (
                        hashlib.sha256(resolved.read_bytes()).digest()
                        != hashlib.sha256(files.read(member)).digest()
                    ):
                        raise RuntimeError(
                            "Extracted tool differs from verified archive: "
                            + member.filename
                        )
                elif not resolved.exists():
                    files.extract(member, target)


def run(command, **kwargs):
    return subprocess.run(
        [str(part) for part in command], check=True, timeout=45, **kwargs
    )


def start(environment):
    if sys.platform != "win32":
        raise RuntimeError("Native launcher supports Windows; use compose on Linux")
    values = prepare(environment)
    download_tools()
    directory = NATIVE_ROOT / environment
    directory.mkdir(parents=True, exist_ok=True)
    write(directory / "pg-password", values["pg_password"] + "\n")
    data = directory / "postgres-data"
    if not (data / "PG_VERSION").exists():
        run(
            [
                PG_BIN / "initdb.exe",
                "-D",
                data,
                "-U",
                values["user"],
                "--pwfile",
                directory / "pg-password",
                "--auth=scram-sha-256",
                "--encoding=UTF8",
                "--locale=C",
            ],
            stdout=subprocess.DEVNULL,
        )
    pg_env = dict(
        os.environ,
        PGPASSWORD=values["pg_password"],
        PGUSER=values["user"],
        PGHOST="127.0.0.1",
        PGPORT=str(values["pg_port"]),
    )
    status = subprocess.run(
        [str(PG_BIN / "pg_ctl.exe"), "-D", str(data), "status"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if status.returncode:
        run(
            [
                PG_BIN / "pg_ctl.exe",
                "-D",
                data,
                "-l",
                directory / "postgres.log",
                "-o",
                f"-h 127.0.0.1 -p {values['pg_port']}",
                "-w",
                "start",
            ],
            stdout=subprocess.DEVNULL,
        )
    query = subprocess.run(
        [
            str(PG_BIN / "psql.exe"),
            "-d",
            "postgres",
            "-tAc",
            f"SELECT 1 FROM pg_database WHERE datname='{values['database']}'",
        ],
        env=pg_env,
        capture_output=True,
        check=True,
    )
    if query.stdout.strip() != b"1":
        run([PG_BIN / "createdb.exe", values["database"]], env=pg_env)
    s3_dir = directory / "object-data"
    s3_dir.mkdir(exist_ok=True)
    pid_file = directory / "seaweed.pid"
    if pid_file.exists():
        raise RuntimeError(
            "seaweed.pid exists: inspect status/stop the owned process before restarting"
        )
    command = [
        str(WEED),
        "mini",
        "-dir=" + str(s3_dir),
        "-ip=127.0.0.1",
        "-ip.bind=127.0.0.1",
        "-admin.ui=false",
        "-webdav=false",
        "-admin.port.legacy=0",
        "-s3.port.iceberg=0",
        "-s3.port.lance=0",
        f"-master.volumeSizeLimitMB={VOLUME_LIMIT_MB}",
        f"-volume.max={MAX_VOLUMES[environment]}",
    ]
    for flag, value in [
        ("s3.port", values["s3_port"]),
        ("master.port", values["master_port"]),
        ("master.port.grpc", values["master_grpc"]),
        ("volume.port", values["volume_port"]),
        ("volume.port.grpc", values["volume_grpc"]),
        ("filer.port", values["filer_port"]),
        ("filer.port.grpc", values["filer_grpc"]),
        ("admin.port", values["filer_grpc"] + 1),
        ("admin.port.grpc", values["filer_grpc"] + 2),
        ("s3.port.grpc", values["filer_grpc"] + 3),
    ]:
        command.append(f"-{flag}={value}")
    process_env = dict(
        os.environ,
        AWS_ACCESS_KEY_ID=values["s3_access"],
        AWS_SECRET_ACCESS_KEY=values["s3_secret"],
        S3_BUCKET=values["bucket"],
        WEED_ADMIN_PASSWORD=values["s3_secret"],
    )
    with (directory / "seaweed.log").open("ab") as log:
        process = subprocess.Popen(
            command,
            env=process_env,
            cwd=directory,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    write(pid_file, str(process.pid))
    print(
        json.dumps(
            {
                "environment": environment,
                "postgres_port": values["pg_port"],
                "s3_port": values["s3_port"],
                "queue": "not_configured",
                "capacity": capacity(environment),
                "message": "Started processes; run authenticated health probes before declaring ready",
            }
        )
    )


def stop(environment):
    directory = NATIVE_ROOT / environment
    if (directory / "postgres-data/PG_VERSION").exists():
        status = subprocess.run(
            [
                str(PG_BIN / "pg_ctl.exe"),
                "-D",
                str(directory / "postgres-data"),
                "status",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if status.returncode == 0:
            run(
                [
                    PG_BIN / "pg_ctl.exe",
                    "-D",
                    directory / "postgres-data",
                    "-m",
                    "fast",
                    "-w",
                    "stop",
                ]
            )
        elif status.returncode != 3:
            raise RuntimeError(
                "PostgreSQL status failed; inspect this environment before stopping"
            )
    stop_storage(environment)
    print("Stopped only the selected environment's owned processes; data retained")


def stop_storage(environment):
    directory = NATIVE_ROOT / environment
    pid_file = directory / "seaweed.pid"
    if pid_file.exists():
        pid = int(pid_file.read_text())
        inspection = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"Get-CimInstance Win32_Process -Filter 'ProcessId = {pid}' | Select-Object ExecutablePath,CommandLine | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        if inspection.stdout.strip():
            process = json.loads(inspection.stdout)
            if (
                Path(process["ExecutablePath"]).resolve() != WEED.resolve()
                or str(directory / "object-data") not in process["CommandLine"]
            ):
                raise RuntimeError("PID identity mismatch; refusing stop")
            run(["powershell", "-NoProfile", "-Command", f"Stop-Process -Id {pid}"])
        pid_file.unlink()


def main():
    parser = argparse.ArgumentParser(description=(
    'Isolated, loopback-only developer services; no installation or OS feature changes.\n'
    '\n'
    'Native mode supplies PostgreSQL and S3. On Windows, prepare also writes the\n'
    'application profile for the separately installed community Redis distribution.\n'
    'Run from the repository: python infra/dev_services.py prepare|start|stop|status --env test'
))
    parser.add_argument("command", choices=["prepare", "start", "stop", "status"])
    parser.add_argument("--env", choices=["development", "test"], required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.env)
        print(
            "Prepared local untracked credentials/configuration: .runtime/infra/"
            + args.env
        )
    elif args.command == "start":
        start(args.env)
    elif args.command == "stop":
        stop(args.env)
    else:
        directory = paths(args.env)
        print(
            json.dumps(
                {
                    "environment": args.env,
                    "configuration_exists": (
                        directory / "backend-native.env"
                    ).is_file(),
                    "seaweed_pid_record_exists": (
                        NATIVE_ROOT / args.env / "seaweed.pid"
                    ).is_file(),
                    "capacity": capacity(args.env),
                    "message": "PID record is not readiness; call /api/health/ready with this environment's settings",
                }
            )
        )


if __name__ == "__main__":
    main()
