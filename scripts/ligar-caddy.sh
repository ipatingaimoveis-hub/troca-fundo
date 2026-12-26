#!/usr/bin/env bash
# Acrescenta o endereço do Troca Fundo ao Caddy que já existe, com cópia de segurança.
# Os sites atuais continuam no ar: a configuração é testada antes e recarregada sem reiniciar.
set -euo pipefail
cd "$(dirname "$0")/.." && . ./.env
[ "$MODO" = caddy ] || { echo "Esta VPS não usa um Caddy já existente."; exit 1; }

manual() {
  echo "$1"
  echo "Não alterei nada no Caddy. Me mande um print desta mensagem."
  exit 1
}
ARQUIVO=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Source}}{{end}}{{end}}' "$CADDY")
if [ -z "$ARQUIVO" ]; then
  PASTA=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/etc/caddy"}}{{.Source}}{{end}}{{end}}' "$CADDY")
  [ -n "$PASTA" ] && ARQUIVO="$PASTA/Caddyfile"
fi
[ -f "$ARQUIVO" ] || manual "Não achei o arquivo de configuração do Caddy ($CADDY) no servidor."
docker exec "$CADDY" cat /etc/caddy/Caddyfile | cmp -s - "$ARQUIVO" \
  || manual "O Caddy está usando uma versão diferente do arquivo $ARQUIVO."

if grep -qF "# >>> troca-fundo" "$ARQUIVO"; then
  echo "O endereço já está ligado. Abra https://$DOMINIO"; exit 0
fi
grep -qiF "$DOMINIO" "$ARQUIVO" && manual "O endereço $DOMINIO já aparece na configuração. Use outro subdomínio."

MEU_IP=$(hostname -I | awk '{print $1}')
getent ahostsv4 "$DOMINIO" | grep -qF "$MEU_IP" \
  || echo "Aviso: o DNS de $DOMINIO ainda não aponta para $MEU_IP. O cadeado (HTTPS) só funciona depois disso."

echo
echo "Vou ACRESCENTAR estas linhas ao final de $ARQUIVO (usado pelo seu site):"
printf '\n%s {\n\treverse_proxy trocafundo:8787\n}\n\n' "$DOMINIO"
read -rp "Pode acrescentar? (s/N) " r
[ "${r,,}" = s ] || { echo "Ok, não mexi em nada."; exit 0; }

COPIA="$PWD/data/Caddyfile.antes-$(date +%Y%m%d-%H%M%S)"
cp "$ARQUIVO" "$COPIA"
# ">>" e "cat >" mantêm o mesmo arquivo, que o contêiner já está enxergando
desfazer() { cat "$COPIA" > "$ARQUIVO"; }
printf '\n# >>> troca-fundo\n%s {\n\treverse_proxy trocafundo:8787\n}\n# <<< troca-fundo\n' "$DOMINIO" >> "$ARQUIVO"
if ! docker exec "$CADDY" caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
  desfazer; manual "A configuração não passou no teste do Caddy, então desfiz."
fi
if ! docker exec "$CADDY" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
  desfazer; docker exec "$CADDY" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 || true
  manual "O Caddy recusou a nova configuração, então voltei para a anterior."
fi
echo "Pronto. Abra https://$DOMINIO (o certificado pode levar 1 minuto)."
echo "Cópia da configuração anterior: $COPIA"
