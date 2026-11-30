#!/bin/sh
set -eu

DOWNSAMPLED_BUCKET="${INFLUXDB_DOWNSAMPLED_BUCKET:-bedroom_5m}"
RAW_BUCKET="${DOCKER_INFLUXDB_INIT_BUCKET:-bedroom_raw}"
ORG="${DOCKER_INFLUXDB_INIT_ORG:-smart-bedroom}"

echo "[init] Creating downsampled bucket '${DOWNSAMPLED_BUCKET}' (retention 365d)..."
influx bucket create \
  --name "${DOWNSAMPLED_BUCKET}" \
  --org "${ORG}" \
  --retention 365d || true

echo "[init] Creating 5-minute downsampling Flux task..."
TASK_SCRIPT="option task = {name: \"downsample_bedroom_5m\", every: 5m, offset: 10s}

from(bucket: \"${RAW_BUCKET}\")
  |> range(start: -5m)
  |> filter(fn: (r) => r._measurement == \"env\" or r._measurement == \"light\" or r._measurement == \"sound\")
  |> filter(fn: (r) => r._field == \"temp\" or r._field == \"hum\" or r._field == \"light\" or r._field == \"level\" or r._field == \"triggers\")
  |> aggregateWindow(every: 5m, fn: mean, createEmpty: false)
  |> to(bucket: \"${DOWNSAMPLED_BUCKET}\", org: \"${ORG}\")
"

influx task create --org "${ORG}" "${TASK_SCRIPT}" || true
echo "[init] Downsampling setup complete."
