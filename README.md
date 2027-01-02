# Troca Fundo

Envie o link de um Reel (modelo) e um vídeo novo; receba o vídeo pronto com os mesmos textos,
tempos, posições e áudio, só com o fundo trocado.

## 1. Criar o endereço (DNS) na Hostinger
1. Entre no hPanel > **Domínios** > escolha o domínio > **DNS / Servidores de nomes**.
2. Em **Gerenciar registros DNS**, adicione: Tipo **A**, Nome **video** (o subdomínio que quiser),
   Aponta para **o IP da sua VPS** (aparece no painel da VPS), TTL padrão.
3. Não apague nem edite os registros que já existem. Espere de 5 a 30 minutos.

Se o domínio usa nameservers de outra empresa, o registro precisa ser criado lá.

## 2. Instalar
No terminal da VPS (hPanel > VPS > **Terminal do navegador**), dentro da pasta do projeto:

    ./scripts/verificar.sh     # só lê, não altera nada
    ./scripts/instalar.sh      # pede o endereço e cria sua senha

A senha é digitada no próprio servidor e não aparece na tela.

Se a VPS já tiver um **Caddy em Docker** atendendo outro site, o instalador entra nele em vez de abrir outro:
mostra as linhas que vai acrescentar, pede confirmação, faz cópia de segurança e desfaz se der erro.
Se você reinstalar o outro site e o endereço parar, rode `./scripts/ligar-caddy.sh`.

## 3. Usar no celular
1. Abra `https://seu-endereco` e entre. Dá para "Adicionar à tela de início".
2. Cole o **link do Reel**, toque em **Enviar vídeo novo** (um ou mais vídeos/fotos) e em **Criar vídeo**.
3. Se o Instagram bloquear o download: **Abrir SnapInsta**, baixe o MP4 e envie no campo que aparece.
4. Pronto: **Baixar vídeo**, **Copiar legenda**. Pode fechar o celular enquanto processa
   (mas espere o envio dos arquivos terminar).
5. **Ajustar** (opcional): corrigir, mover ou apagar textos, fonte, cor, tempo, música, enquadramento,
   logo, contato, seu **@ do Instagram** e **Manter faixa**.
   O @ também pode ser marcado já na tela principal, antes de criar o vídeo.
6. A tela inicial mostra os 10 últimos vídeos prontos, com botão **Baixar**. Dentro do vídeo, **Mudar o nome** ajuda a achar depois.
7. **Duplicar** usa o mesmo modelo com outro vídeo. **Excluir** libera espaço.

## Limites conhecidos
- Emojis parados sobre o fundo em movimento são recortados do modelo. Figurinhas animadas, logos e emojis
  sobre fundo parado podem não ser copiados: use "Manter faixa" ou digite o emoji no texto.
- A leitura de texto pode errar em fontes muito enfeitadas ou fundos muito poluídos: confira antes de publicar.
- Animações de entrada são aproximadas.
- O áudio e a música do modelo pertencem a quem os criou. Publique só o que você tem direito de usar.

## Manutenção
- `./scripts/atualizar.sh`: se o download do Reel parar de funcionar.
- `./scripts/senha.sh`: trocar a senha.
- `docker compose logs --tail 50 trocafundo`: ver erros.
- Arquivos ficam em `data/`. Temporários com mais de 7 dias são apagados sozinhos.
- Limites: 500 MB por arquivo, 1,5 GB por projeto, Reel de até 3 minutos.

## Leitura com IA (opcional, paga por uso)

Faz a IA (Claude) ler os textos do modelo em português e escolher a fonte mais parecida.

1. Entre em https://platform.claude.com, crie a conta e coloque créditos (Billing).
2. Em **API keys**, crie uma chave e copie (começa com `sk-ant-`).
3. No Troca Fundo, tela inicial, toque em **Leitura com IA**, cole a chave e salve.

A assinatura do aplicativo Claude não inclui esse uso. Quadros do modelo são enviados à Anthropic.
A chave fica só no servidor (`data/ia.key`). Sem chave, ou se a IA falhar, vale a leitura simples.
Vídeos antigos: **Ajustar > Ler o modelo de novo**.

## Só baixar o Reel (sem trocar o fundo)

Na tela inicial, cole o link e toque em **Só baixar o vídeo**. Em qualquer projeto há também
**Baixar o original**. Se o Instagram bloquear, o caminho é o SnapInsta, como na criação normal.

## @ de outras pessoas

Textos com @ ou marca-d'água de perfil não são copiados para o vídeo novo. Para mostrar o seu,
use o campo **Seu @ do Instagram**.

