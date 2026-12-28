# Carga inicial no Coder

Use o terminal interativo do workspace e uma cópia revisada dos três arquivos desta alteração em /home/coder/chatbot. Se não estiverem no Coder, transfira admin_documentos.py, admin_servico.py e scripts/importar_pendentes.py mantendo esses caminhos. Confira o backup e o espaço antes da carga. Não execute a partir de uma base de testes apontada para o Chroma institucional.

## Preparar o painel já em execução

Em Bash, confirme que a seleção encontra exatamente o painel do projeto. Compare as origens dos volumes /dados e /app/chroma_db com as do worker. Se houver mais de um projeto, selecione o ID correto manualmente. A cópia temporária evita recriar o contêiner e não substitui os módulos do Streamlit em execução.

```bash
cd /home/coder/chatbot
origem=/home/coder/chatbot-dados/transferencia/extraido/pendencia
docker ps --filter label=com.docker.compose.service=painel
painel=$(docker ps -q --filter label=com.docker.compose.service=painel)
docker inspect -f '{{.Name}} {{range .Mounts}}{{.Source}} → {{.Destination}} {{end}}' "$painel"
docker ps -q --filter label=com.docker.compose.service=worker | xargs -r docker inspect -f '{{.Name}} {{range .Mounts}}{{.Source}} → {{.Destination}} {{end}}'
du -sh "$origem"
docker exec "$painel" df -h /tmp /dados /app/chroma_db
```

Após conferir os volumes, execute o bloco abaixo. A pasta aleatória é privada. Confira previamente todo o conteúdo da pasta que será copiada. Os módulos ficam separados dos documentos. O pacote usa as demais bibliotecas da aplicação em /app.

```bash
preparar_carga() {
  docker exec "$painel" test -f /dados/painel.sqlite3 || return 1
  lote=$(docker exec "$painel" mktemp -d /tmp/ppcs.XXXXXXXX) || return 1
  echo "Guarde este caminho para retomar: $lote"
  docker exec "$painel" mkdir "$lote/scripts" "$lote/pendencia" || return 1
  for arquivo in admin_documentos.py admin_servico.py scripts/importar_pendentes.py; do
    docker cp "$arquivo" "$painel:$lote/$arquivo" || return 1
  done
  docker cp "$origem/." "$painel:$lote/pendencia/" || return 1
  docker exec "$painel" chmod -R a-w "$lote/pendencia"
}
preparar_carga
```

Prosseguir somente se o bloco terminar sem erro. Usar uma árvore de entrada confiável contendo apenas os sete pares curso.json e ppc.pdf em suas respectivas pastas, sem links. O diretório original permanece no host. A cópia consome cerca de 198 MiB adicionais e fica no contêiner até sua remoção ou recriação. O modo de leitura é uma precaução adicional, não impede gravação por root. A cópia persistente dos seis originais será criada pela API em /dados.

## Importar e acompanhar

```bash
carga_ppc() {
  docker exec -it -w /app -e PYTHONPATH=/app "$painel" python -B -u \
    "$lote/scripts/importar_pendentes.py" "$@" "$lote/pendencia"
}
carga_ppc --simular
carga_ppc --acompanhar --intervalo 0
```

A simulação é offline, sem sessão ou gravação. Confere os sete pares, os identificadores, o catálogo legado, as publicações e as revisões. O segundo comando verifica também os registros privados com login e logout auditados. Conferir seis fichas planejadas, 1.010 páginas, História excluída e ausência de conflitos. Qualquer conflito deve ser resolvido antes de prosseguir. A descrição de versão é literal, inclusive a referência à Resolução 255/2020.

```bash
carga_ppc --executar
carga_ppc --continuar
```

O primeiro comando grava originais, cadastra fichas e solicita diagnósticos. O segundo completa cadastros interrompidos, acompanha a fila a cada 15 segundos e solicita extrações automáticas somente após diagnóstico bem-sucedido. Deixe este comando aberto até concluir ou use `--continuar --intervalo 0` para uma única rodada. O worker contínuo atende a fila normal. Não inicie outro. A ferramenta não altera decisões de revisão.

Para apenas observar, sem solicitar tarefas, use `carga_ppc --acompanhar`. Para uma fotografia use `carga_ppc --acompanhar --intervalo 0`. Cada processo pede credenciais. Interromper com Ctrl+C preserva as tarefas já solicitadas. Após expiração ou desconexão, redefina painel e lote no novo terminal, repita a definição de carga_ppc e execute `carga_ppc --continuar`. Se a cópia temporária tiver desaparecido, repita a preparação. O estado persistente vem da API. Não há transação única para o lote.

Falhas, interrupções do worker ou cancelamentos não disparam repetição automática. Verifique Processamentos, corrija a causa e use **Tentar novamente** na tarefa correspondente antes de continuar. Evite edição concorrente de fichas durante a carga. Uma ficha com outro escopo, metadados diferentes ou SHA associado a outro curso bloqueia a carga para conferência. A automação é para a carga inicial, antes de criar revisões individuais.

Antes de aprovar qualquer conteúdo, revisar os textos, as matrizes, as páginas administrativas, a modalidade provisória e eventuais divergências de versões. O escopo integral solicitado não certifica a pertinência de toda página para publicação. História precisa de delimitação própria.
