#!/usr/bin/env bash
# Instala ou atualiza o Troca Fundo. Pergunta antes de mudar qualquer coisa que já existe.
set -euo pipefail
cd "$(dirname "$0")/.."
[ "$(id -u)" = 0 ] || { echo "Rode como root: sudo ./scripts/instalar.sh"; exit 1; }
sim() { read -rp "$1 (s/N) " r; [ "${r,,}" = s ]; }
ocupada() { ss -ltnH "sport = :$1" | grep -q .; }

if ! command -v docker >/dev/null; then
  sim "O Docker não está instalado. Instalar agora? (ele cria regras próprias de rede)" || exit 1
  curl -fsSL https://get.docker.com -o /tmp/get-docker.sh && sh /tmp/get-docker.sh
fi
docker compose version >/dev/null || { echo "Falta o 'docker compose'. Me envie esta mensagem."; exit 1; }
if command -v systemctl >/dev/null && ! systemctl is-enabled docker >/dev/null 2>&1; then
  systemctl enable docker || echo "Aviso: não consegui ligar o Docker na inicialização."
fi

[ -f .env ] && . ./.env
if [ -z "${DOMINIO:-}" ]; then
  read -rp "Endereço do sistema (ex.: video.seudominio.com.br): " DOMINIO
fi
DOMINIO=${DOMINIO,,}
[[ "$DOMINIO" =~ ^[a-z0-9.-]+\.[a-z]{2,}$ ]] || { echo "Endereço inválido."; exit 1; }

if [ -z "${MODO:-}" ]; then
  CADDY=$(docker ps --filter publish=443 --format '{{.Names}} {{.Image}}' | awk '$2 ~ /caddy/ && $1 !~ /^troca-fundo-/ {print $1; exit}')
  if [ -n "$CADDY" ]; then
    MODO=caddy
    PROXY_NET=$(docker inspect -f '{{range $k,$v := .NetworkSettings.Networks}}{{println $k}}{{end}}' "$CADDY" | head -1)
  elif ocupada 80 || ocupada 443; then MODO=proxy
  else MODO=https
  fi
  APP_PORT=8787; while ocupada $APP_PORT; do APP_PORT=$((APP_PORT+1)); done
  NUCLEOS=$(nproc); CPUS=$(( NUCLEOS > 1 ? NUCLEOS - 1 : 1 ))
  TOTAL=$(free -m | awk '/^Mem:/{print $2}')
  MEM_LIMIT=2g; [ "$TOTAL" -lt 3500 ] && MEM_LIMIT=1500m
fi
{
  printf 'DOMINIO=%s\nMODO=%s\nAPP_PORT=%s\nCPUS=%s\nMEM_LIMIT=%s\n' "$DOMINIO" "$MODO" "$APP_PORT" "$CPUS" "$MEM_LIMIT"
  if [ "$MODO" = https ]; then echo "COMPOSE_PROFILES=https"; fi
  if [ "$MODO" = caddy ]; then
    printf 'CADDY=%s\nPROXY_NET=%s\nCOMPOSE_FILE=compose.yaml:deploy/compose.caddy-existente.yaml\n' "$CADDY" "$PROXY_NET"
  fi
} > .env

LIVRE=$(df -Pm . | awk 'NR==2{print $4}')
[ "$LIVRE" -gt 6000 ] || sim "Há só ${LIVRE} MB livres no disco (recomendo 6000). Continuar mesmo assim?" || exit 1

mkdir -p data/tmp && chown -R 10001:10001 data && chmod 700 data
docker compose up -d --build

[ -f data/acesso.json ] || ./scripts/senha.sh

echo
case "$MODO" in
  https) echo "Pronto. Abra https://$DOMINIO (o certificado pode levar 1 minuto)." ;;
  caddy) ./scripts/ligar-caddy.sh ;;
  *)
    sed "s/SEU_DOMINIO/$DOMINIO/; s/APP_PORT/$APP_PORT/" deploy/nginx.conf.modelo > deploy/nginx-troca-fundo.conf
    echo "Já existe algo usando as portas 80/443, então NÃO mexi nele."
    echo "O sistema está rodando só dentro do servidor (porta $APP_PORT). Me envie o resultado de ./scripts/verificar.sh" ;;
esac
