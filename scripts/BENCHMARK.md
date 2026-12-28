# Homologação de concorrência em laboratório

Somente após concluir o OCR institucional e reservar a máquina. Os comandos são para uma cópia de laboratório. Não executar no projeto Compose em uso. Não misturar os resultados do gerador interno com sessões WebSocket.

## Preparação

Requer código da fase 8, imagens locais da aplicação compatíveis e do Ollama já provisionadas e um backup consistente. Use Bash. Confira a quota pessoal e de sistema, CPU efetiva, swap, base path e disponibilidade da porta 18501. A criação de volumes adicionais pode não caber na quota. Se o espaço estiver baixo, adie. Os seis PPCs em processamento não são material de ensaio.

Exemplo para Coder com serviços novos e volumes descartáveis de laboratório em projeto separado, sem usar o override institucional. A pasta de origem abaixo deve ser uma restauração independente com diretórios chroma_db, cache_ppcs, huggingface e ollama. O Chroma precisa conter o manifesto e a árvore completa da revisão de Computação da avaliação. Para testes legados, também a versão global correspondente. Não usar cópia do SQLite administrativo institucional.

```bash
cd /home/coder/chatbot
df -h / /tmp /home/coder
free -h
docker system df
docker compose ls
export LAB=/home/coder/chatbot-dados/laboratorio-f8
export PPC_PUBLIC_BASE_PATH=chatbot-ppcs
export PROJETO=unir-f8-laboratorio
f8() {
  docker compose -p "$PROJETO" -f docker-compose.yml -f docker-compose.benchmark.yml "$@"
}
f8 --profile administracao config --quiet
f8 --profile administracao config --images
docker volume ls --filter "label=com.docker.compose.project=$PROJETO"
docker ps -a --filter "label=com.docker.compose.project=$PROJETO"
du -sh "$LAB"/{chroma_db,cache_ppcs,huggingface,ollama}
```

Em primeira instalação só prossiga se os nomes de volumes e projeto estiverem livres, houver espaço e a restauração tiver sido verificada. A imagem esperada para o serviço chatbot é `unir-f8-laboratorio-chatbot`. Se o laboratório ainda não tiver essa imagem, forneça uma imagem revisada desta versão, sem substituir imagens institucionais. Exemplo com imagem já carregada e identificada pelo operador.

```bash
read -r -p 'ID local da imagem validada da fase 8: ' imagem
docker image tag "$imagem" "$PROJETO-chatbot"
f8 create --no-build --pull never chatbot ollama
app=$(f8 ps -aq chatbot)
llm=$(f8 ps -aq ollama)
docker inspect -f '{{.Name}} {{range .Mounts}}{{.Name}} {{.Destination}} {{end}}' "$app" "$llm"
```

Conferir que todos os volumes pertencem ao projeto privado. Cópia inicial somente para volumes novos. Interromper em qualquer erro.

```bash
(
  set -eu
  for d in chroma_db cache_ppcs huggingface; do
    docker cp "$LAB/$d/." "$app:/app/$d/"
  done
  docker cp "$LAB/ollama/." "$llm:/root/.ollama/"
  f8 start ollama
  f8 exec -T ollama ollama list
  f8 start chatbot
)
curl -fsS http://127.0.0.1:18501/chatbot-ppcs/_stcore/health
```

Se o Docker não permitir cópia em volumes de contêiner parado, faça a restauração com um contêiner auxiliar de laboratório usando a mesma imagem e apenas os volumes privados conferidos. Espere o Ollama responder antes de avançar. Registre commit, digest das imagens, quantização, revisão, limites, perfil térmico e atividade do host.

## Ensaio interno

Usar o terminal no qual f8 foi definido. O ensaio cria uma segunda cópia apenas do curso de referência e um processo Python próprio. Não enviar tráfego de navegador em paralelo. Se o Streamlit já tiver carregado o BGE, usar uma instância fria do laboratório para não somar dois modelos no mesmo cgroup.

```bash
f8 exec -T chatbot sh -ec '
  mkdir -p /tmp/f8/db/cursos /tmp/f8/resultados
  cp chroma_db/publicacoes.json /tmp/f8/db/
  cp -r chroma_db/cursos/ciencia_computacao /tmp/f8/db/cursos/
  touch /tmp/f8/db/.laboratorio
'
ensaio_f8() {
  f8 exec -T -e HF_HUB_OFFLINE=1 chatbot python scripts/benchmark_ppc.py \
    --copia /tmp/f8/db --usuarios "$1" --rota "$2" --tentativas "$3" \
    --rodadas 3 --pausa "${4:-0}" --saida "/tmp/f8/resultados/$1-$2-$3-${4:-0}"
}
ensaio_f8 1 D 100
ensaio_f8 1 V 100
ensaio_f8 1 O 100
ensaio_f8 1 mista 117 2
```

Depois de examinar cada resultado, substituir 1 por 5, 10, 20 e 50, uma etapa por vez. Na rota mista use múltiplos de 39 por usuário, por exemplo `ensaio_f8 5 mista 195 2`. Escolher saídas novas em repetições. D tenta respostas diretas, V recupera sem seletor, O solicita seleção. O CSV indica a rota efetiva. A classe mista preserva relações de continuidade por usuário. Uma barreira sincroniza a largada. O primeiro atendimento de aquecimento é separado e a aplicação não descarrega pesos entre rodadas. O JSON contém média, mediana, p95 e p99 em segundos das conclusões, contagens, taxa de erros, vazão em conclusões por segundo, CPU média em núcleos e pico RSS cumulativo do processo Linux em KiB. Recusas documentais são conclusões e precisam de avaliação de qualidade separada. Os tempos CSV são aninhados, não somar todas as colunas. O seletor guarda a vaga até o transporte terminar mesmo quando o prazo do usuário expira.

```bash
mkdir -p "$LAB/resultados"
docker cp "$app:/tmp/f8/resultados/." "$LAB/resultados/"
```

## Navegador, monitoramento e convivência

Em outro terminal com a mesma função f8, registrar limites e acompanhar os contêineres durante os ensaios. Para o gerador externo, encaminhar privadamente a porta 18501 do workspace. A URL deve incluir o prefixo real do Streamlit.

```bash
docker stats $(f8 ps -q)
f8 exec -T ollama ollama ps
f8 logs --tail=60 chatbot
```

Na máquina geradora com Python 3.12, Playwright e Chromium já disponíveis, usar o comando abaixo. Playwright é opcional, apenas para controlar navegador real fora do servidor. Não faz parte da imagem nem dos testes unitários. A página deve iniciar em Ciência da Computação. Verificar os seletores com uma sessão antes de subir o nível.

```bash
python scripts/benchmark_navegador.py --url http://127.0.0.1:18501/chatbot-ppcs/ \
  --usuarios 1 --saida navegador-1.json
```

Repetir com saídas distintas e outros níveis. Verificar os marcadores nas conversas e exportações, tempo até o primeiro conteúdo visível e conclusão. A automação é um teste de isolamento e continuidade, não substitui avaliação das 39 perguntas. Testar manualmente mudança de campus, duas conversas, exclusão, curso legado e desativação em dados sintéticos separados.

Para convivência, usar somente um banco administrativo sintético novo e o mesmo projeto de laboratório. A porta local 8502 do painel base precisa estar livre. Se estiver em uso, não interromper o painel institucional. Reservar outra janela. Provisionar credenciais de laboratório conforme PAINEL.md.

```bash
docker image tag "$imagem" "$PROJETO-worker"
docker image tag "$imagem" "$PROJETO-painel"
f8 --profile administracao up --no-build --pull never -d --no-deps worker painel
f8 --profile administracao ps
```

No painel privado, usar documento sintético digitalizado completo. Comparar OCR sozinho, consultas com worker ocioso e consultas sobrepostas a uma nova extração sem cache. Anotar páginas/minuto, intervalo efetivo, CPU, memória e picos de disco. Não aprovar nem publicar. Não usar o importador das pendências.

Parar o gerador ao primeiro vazamento, alteração da origem, OOM ou reinício. Suspender a progressão com mais de 5% de erros técnicos, 90% de memória por 30 s ou CPU acima de 95% por 60 s com fila crescente. As metas propostas de p95 para D/V/O são 1/3/10 s, com menos de 1% de falhas, nenhuma mistura de sessões e preservação das respostas de referência. Três repetições e pelo menos 1.000 conclusões por cenário para análise da cauda. Nunca inferir usuários suportados a partir do teste interno.

Após concluir as tarefas sintéticas, parar apenas os serviços do laboratório com `f8 --profile administracao stop`. Preservar resultados e volumes.
