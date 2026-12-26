#!/usr/bin/env bash
# Cria ou troca o usuário e a senha. A senha é digitada aqui no servidor.
cd "$(dirname "$0")/.." && docker compose run --rm --no-deps trocafundo python -m app.senha
