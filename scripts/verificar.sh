#!/usr/bin/env bash
# Só LÊ informações do servidor. Não instala, não altera e não derruba nada.
echo "===== SISTEMA"; . /etc/os-release; echo "$PRETTY_NAME | $(uname -m)"
echo "===== PROCESSADOR"; echo "$(nproc) núcleo(s)"; uptime
echo "===== MEMÓRIA"; free -h
echo "===== DISCO"; df -h / | tail -1
echo "===== DOCKER"; command -v docker >/dev/null && { docker --version; docker ps --format '{{.Names}} | {{.Image}} | {{.Ports}}'; } || echo "não instalado"
echo "===== PORTAS ABERTAS"; ss -ltnp | awk 'NR>1{print $4, $6}' | sed 's/users:((//; s/,pid.*//; s/"//g' | sort -u
echo "===== SERVIÇOS"; systemctl list-units --type=service --state=running --no-legend 2>/dev/null | awk '{print $1}' | tr '\n' ' '; echo
echo "===== FIREWALL"; command -v ufw >/dev/null && ufw status || echo "ufw não instalado"
echo "===== IP"; hostname -I
