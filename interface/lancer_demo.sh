#!/usr/bin/env bash
# Relance la démo : coupe les serveurs restés ouverts, puis ouvre deux
# fenêtres Terminal (backend agent et page), et enfin la page dans le navigateur.
#
#   interface/lancer_demo.sh              # Oreus, puis Gemini en secours, puis déterministe
#   interface/lancer_demo.sh --sans-oreus # Gemini (si configuré), puis déterministe
#   interface/lancer_demo.sh --sans-llm   # agent déterministe uniquement
#
# macOS uniquement (Terminal.app via osascript).

set -euo pipefail

RACINE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$RACINE/interface/lancer_demo.sh"
PORT_PAGE=8765
PORT_BACKEND=8791
PORT_ANCIEN_RELAIS=8790 # ancien interface/depth_proxy.py
PYTHON="$RACINE/.venv/bin/python"

MODE=tout
AVEC_OREUS=1
AVEC_GEMINI=1
for argument in "$@"; do
  case "$argument" in
    --sans-oreus) AVEC_OREUS=0 ;;
    --sans-llm) AVEC_OREUS=0; AVEC_GEMINI=0 ;;
    --backend) MODE=backend ;; # utilisé par la fenêtre du backend
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "Option inconnue : $argument" >&2; exit 2 ;;
  esac
done

# La configuration des modèles est lue dans .env, sans être affichée.
# (.env n'est lu par aucun module Python, et n'est pas chargeable par `source`.)
charger_modeles() {
  local fichier="$RACINE/.env" ligne nom valeur
  [[ -f "$fichier" ]] || return 0
  while IFS= read -r ligne || [[ -n "$ligne" ]]; do
    [[ "$ligne" =~ ^[[:space:]]*(LLM_PROVIDERS|(OREUS|GEMINI)_[A-Z_]+)[[:space:]]*=[[:space:]]*(.*)$ ]] || continue
    nom=${BASH_REMATCH[1]}
    valeur=${BASH_REMATCH[3]}
    if [[ "$nom" == LLM_PROVIDERS && ${LLM_PROVIDERS+x} ]]; then
      continue
    fi
    valeur=${valeur%"${valeur##*[![:space:]]}"} # espaces de fin
    if [[ "$valeur" =~ ^\"(.*)\"$ || "$valeur" =~ ^\'(.*)\'$ ]]; then
      valeur=${BASH_REMATCH[1]}
    fi
    export "$nom=$valeur"
  done < "$fichier"
}

if [[ $MODE == backend ]]; then
  cd "$RACINE"
  charger_modeles
  if [[ $AVEC_OREUS -eq 0 ]]; then
    unset OREUS_BASE_URL OREUS_API_KEY OREUS_MODEL
  fi
  if [[ $AVEC_GEMINI -eq 0 ]]; then
    unset GEMINI_API_KEY
    export LLM_PROVIDERS=""
  fi
  [[ -n "${OREUS_MODEL:-}" ]] && echo "Oreus : configuré." || echo "Oreus : désactivé."
  [[ -n "${GEMINI_API_KEY:-}" ]] && echo "Gemini (secours) : configuré." || echo "Gemini (secours) : désactivé."
  echo "Dernier recours : agent déterministe."
  export UI_PORT=$PORT_BACKEND
  exec "$PYTHON" -m agent.ui_server
fi

if [[ ! -x "$PYTHON" ]]; then
  echo "Venv introuvable ($PYTHON). Créer le venv et installer requirements.txt." >&2
  exit 1
fi

# --- 1. Couper ce qui tourne encore -----------------------------------------

couper_port() {
  local port=$1 pids
  pids=$(lsof -ti "tcp:$port" -sTCP:LISTEN 2>/dev/null || true)
  [[ -z "$pids" ]] && return 0
  echo "Port $port : arrêt de $(echo "$pids" | tr '\n' ' ')"
  kill $pids 2>/dev/null || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    lsof -ti "tcp:$port" -sTCP:LISTEN >/dev/null 2>&1 || return 0
    sleep 0.3
  done
  kill -9 $pids 2>/dev/null || true
}

for port in "$PORT_PAGE" "$PORT_BACKEND" "$PORT_ANCIEN_RELAIS"; do
  couper_port "$port"
done

# --- 2. Deux terminaux ---------------------------------------------------------

ouvrir_terminal() {
  local titre=$1 commande=$2 script
  # La commande passe en argument : aucun échappement AppleScript à gérer.
  printf -v script "printf '\\\\033]0;%s\\\\007'; cd %q && %s" "$titre" "$RACINE" "$commande"
  osascript \
    -e 'on run argv' \
    -e 'tell application "Terminal" to do script (item 1 of argv)' \
    -e 'end run' \
    "$script" >/dev/null
}

configuration_llm=""
if [[ ${LLM_PROVIDERS+x} ]]; then
  printf -v configuration_llm 'LLM_PROVIDERS=%q ' "$LLM_PROVIDERS"
fi
option_oreus=""
[[ $AVEC_OREUS -eq 0 ]] && option_oreus=" --sans-oreus"
[[ $AVEC_GEMINI -eq 0 ]] && option_oreus=" --sans-llm"
ouvrir_terminal "Backend agent :$PORT_BACKEND" "$configuration_llm$(printf '%q' "$SCRIPT") --backend$option_oreus"
ouvrir_terminal "Page :$PORT_PAGE" "python3 -m http.server $PORT_PAGE --bind 127.0.0.1"
osascript -e 'tell application "Terminal" to activate' >/dev/null

# --- 3. Attendre les deux serveurs, puis ouvrir la page ------------------------

attendre() {
  local url=$1 nom=$2
  if curl -s -o /dev/null --retry 30 --retry-connrefused --retry-delay 1 "$url"; then
    echo "$nom prêt : $url"
  else
    echo "$nom ne répond pas : regarder sa fenêtre Terminal." >&2
    return 1
  fi
}

attendre "http://127.0.0.1:$PORT_BACKEND/ui/state" "Backend agent"
attendre "http://127.0.0.1:$PORT_PAGE/" "Page"

# Chrome de préférence : la dictée l'exige, et Firefox en DNS over HTTPS ne
# résout pas les noms Tailscale (*.ts.net) des caméras de la sandbox.
if [[ -d "/Applications/Google Chrome.app" ]]; then
  open -a "Google Chrome" "http://127.0.0.1:$PORT_PAGE/"
else
  echo "Chrome introuvable : ouverture dans le navigateur par défaut." >&2
  open "http://127.0.0.1:$PORT_PAGE/"
fi
