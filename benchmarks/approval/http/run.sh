#!/usr/bin/env bash
set -euo pipefail
umask 077
export LAB=$(mktemp -d)
export OUT="$PWD/build/approval-http"
mkdir -p "$OUT"
# Truncate only our outputs on repeated local runs.
for f in warmup jmeter jmeter_rows requests waves faults; do rm -f "$OUT/$f.csv"; done
d=benchmarks/approval/http
export MYSQL_ROOT_PASSWORD=$(openssl rand -hex 20)
export SPRING_JWT_SECRET=$(openssl rand -hex 24)
trap 'docker rm -f "$my" "$rd" >/dev/null 2>&1 || true; rm -rf "$LAB"' EXIT
my=$(docker run -d -e MYSQL_ROOT_PASSWORD -e MYSQL_ROOT_HOST=% -p 127.0.0.1::3306 mysql:8.0.40 --performance-schema=ON)
rd=$(docker run -d -p 127.0.0.1::6379 redis:7.2-alpine)
export SQL_PORT=$(docker port "$my" 3306/tcp | cut -d: -f2)
export REDIS_PORT=$(docker port "$rd" 6379/tcp | cut -d: -f2)
python3 -m venv "$LAB/venv"
source "$LAB/venv/bin/activate"
pip -q install 'pymysql[rsa]==1.1.2' redis==5.2.1 PyJWT==2.10.1 requests==2.32.5
python "$d/build.py" "$LAB"
curl -fsSL --retry 2 https://archive.apache.org/dist/jmeter/binaries/apache-jmeter-5.6.3.tgz -o "$LAB/jmeter.tgz"
curl -fsSL --retry 2 https://archive.apache.org/dist/jmeter/binaries/apache-jmeter-5.6.3.tgz.sha512 -o "$LAB/checksum"
grep -iq "$(sha512sum "$LAB/jmeter.tgz" | cut -d' ' -f1)" "$LAB/checksum"
tar -xzf "$LAB/jmeter.tgz" -C "$LAB"
{ java -version 2>&1; uname -sm; nproc; sha256sum "$LAB"/*.jar | sed 's| /.*\/| |'; } > "$OUT/environment.txt"
python -u "$d/compare.py"
