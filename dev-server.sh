#!/usr/bin/env bash
# Arranca el servidor de desarrollo de video-assistant desacoplado de la terminal.
#
#   ./dev-server.sh [start|stop|restart|status|logs]
#
# Variables opcionales: PORT (8099), LOG (/tmp/opencode/vass-dev.log)
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"

PORT="${PORT:-8099}"
# export: the plugins ride inside this process and some build loopback URLs
# from PORT (va-movistar's license handoff); an unexported port leaves them
# minting 127.0.0.1:8098 → refused → 502 on every Widevine license
export PORT
LOG="${LOG:-/tmp/opencode/vass-dev.log}"
URL="http://localhost:$PORT"

# Config local: .env (claves de HA, URL pública…). Lo que ya venga en el
# entorno manda; el script solo rellena los huecos. Así el envío a reproductores
# no se queda cojo por reiniciar con este script.
if [[ -f .env ]]; then
  set -a; source .env; set +a
fi
export VASS_DATA_DIR="${VASS_DATA_DIR:-$PWD/data}"
export SUBCACHE="${SUBCACHE:-$PWD/data/subcache}"

running_pid() {
  pgrep -f "uvicorn .*vass.server:app.*--port $PORT" || true
}

wait_up() {
  for _ in {1..20}; do
    if curl -s -o /dev/null "$URL"; then return 0; fi
    sleep 0.5
  done
  return 1
}

do_start() {
  local pid
  pid=$(running_pid)
  if [[ -n "$pid" ]]; then
    echo "Ya está corriendo (PID $pid) → $URL"
    return 0
  fi
  mkdir -p "$(dirname "$LOG")"
  # --proxy-headers: behind NPM (va.docampo.net) uvicorn sees plain http and
  # would mint http:// stream urls — mixed content the browser blocks on the
  # https page. Trusting the proxy's X-Forwarded-* (nginx-proxy-manager sends
  # X-Forwarded-Proto: $scheme) makes request.base_url the real origin.
  setsid nohup .venv/bin/python -m uvicorn vass.server:app \
    --host 0.0.0.0 --port "$PORT" \
    --proxy-headers --forwarded-allow-ips=192.168.1.100 \
    > "$LOG" 2>&1 < /dev/null &
  if wait_up; then
    echo "Arrancado (PID $(running_pid)) → $URL"
    echo "Logs: $LOG"
  else
    echo "El servidor no respondió; últimos logs:" >&2
    tail -20 "$LOG" >&2
    return 1
  fi
}

do_stop() {
  local pid
  pid=$(running_pid)
  if [[ -z "$pid" ]]; then
    echo "No hay nada corriendo en el puerto $PORT."
    return 0
  fi
  kill $pid
  for _ in {1..20}; do
    [[ -z "$(running_pid)" ]] && break
    sleep 0.5
  done
  if [[ -n "$(running_pid)" ]]; then
    echo "No terminó, matando a la brava (PID $pid)"
    kill -9 $pid 2>/dev/null || true
  fi
  echo "Detenido."
}

case "${1:-start}" in
  start)   do_start ;;
  stop)    do_stop ;;
  restart) do_stop; do_start ;;
  status)
    pid=$(running_pid)
    if [[ -n "$pid" ]]; then
      echo "Corriendo (PID $pid) → $URL"
      echo "Logs: $LOG"
    else
      echo "Parado."
    fi
    ;;
  logs)    tail -f "$LOG" ;;
  *)
    echo "Uso: $0 [start|stop|restart|status|logs]" >&2
    exit 2
    ;;
esac
