# Avaliação de recuperação e respostas do PPC

A referência em [avaliacao/referencia.json](avaliacao/referencia.json) usa o
[PDF de Ciência da Computação de Porto Velho](cursos/ciencia_computacao/ppc.pdf),
PPC 2014, SHA-256 `43519d2b04e81bd343c3c416659345df94de8b639e59f65ea3188e843c3b75ee`.
A revisão consultada foi `036157d84cff321ec7f8dd3e224f61e142ef904c005888c6a1f8beada5e943ba`.
As referências foram obtidas com `pdftotext -layout` diretamente do PDF antes das
alterações no chatbot. A página indicada é a inicial do excerto. Espaçamento
foi normalizado. Confirme no PDF as referências que atravessam páginas.
A ausência absoluta de informações nas quatro perguntas negativas está pendente
de validação humana. O comportamento esperado é reconhecer falta de evidência.

## Experimento

Foram executadas 39 consultas na versão 37972bc e na implementação atual.
Os casos 21, 27 e 33 recebem o turno indicado em `anterior`, produzido pela
respectiva versão. As outras consultas começam sem histórico. Os seis últimos
casos foram reservados para explorar generalização. Eles também passaram nas
rodadas intermediárias e não formam um teste cego independente.

A consulta usa a cópia local do índice individual, BGE-M3 em CPU e o Ollama
local com qwen3.5:2b Q8_0. A versão anterior da aplicação tinha llama3.1 como
padrão local. A comparação fixa o Qwen em ambos os lados conforme o Compose.
Os parâmetros anteriores são os do aplicativo, inclusive think=false.
O seletor atual utiliza saída estruturada, temperatura zero, seed 42, até
32 tokens de saída e janela de 4096 tokens. Não houve troca de embeddings,
nova fragmentação persistente ou indexação.

Em [antes.json](avaliacao/antes.json) e [final.json](avaliacao/final.json)
estão respostas, contextos, tempos e anotações dos ensaios, inclusive os erros.
Não use as respostas anteriores como fonte acadêmica. Os rótulos foram atribuídos
por inspeção das respostas e das fontes nesta implementação. Não houve
avaliador humano independente ou outro LLM como juiz. A agregação pode ser
repetida com `python avaliacao/resumo.py`. Não transfira os rótulos por ID para
outras execuções.

| Indicador | Antes | Final |
|---|---:|---:|
| Atendimento integral ao critério | 16/39 | 36/39 |
| Cobertura dos elementos pedidos | 20/39 | 38/39 |
| Resposta no assunto | 28/39 | 39/39 |
| Resposta com ao menos uma alegação acadêmica sem suporte identificado | 13/39 | 0/39 |
| Contexto com evidência suficiente nas questões documentais | 10/15 | 14/15 |
| Tratamento adequado da ausência | 2/4 | 4/4 |
| Conversas com turno anterior | 1/3 | 3/3 |
| Reserva | 3/6 | 6/6 |
| Atendimento integral com chamada ao Ollama | 5/23 | 14/16 |
| Atendimento integral sem chamada ao Ollama | 11/16 | 22/23 |

Cada indicador conta perguntas, sem ponderar pelo tamanho do texto. Atendimento
integral exige correção factual, completude, pertinência, fonte e texto legível.
Pedir esclarecimento ou recusar conta quando previsto na referência. Completude
aceita a presença dos itens mesmo com material extra. Relevância considera o
foco da resposta, incluindo uma recusa pertinente. Falta de suporte considera
fatos, valores, atribuições documentais e relações incorretas. A unidade é a
resposta com algum problema, não a proporção de afirmações individuais.
Evidência considera o conjunto entregue à etapa de resposta nos casos 2–8,
10–14 e 34–36, incluindo a lista determinística. Exige informação suficiente
para todos os elementos solicitados. Os grupos com e sem modelo mudam de
composição. Antes havia geração livre. Agora o modelo seleciona a evidência.

A média foi 1,892 s e depois 0,977 s, com medianas 1,571 s e 0,032 s.
Sem a primeira consulta vetorial de cada processo, as médias foram 1,494 s
e 0,540 s. A primeira busca demorou 17,00 s e 17,61 s aproximadamente.
Medição com relógio monotônico após abrir as fontes, incluindo carregamento
tardio dos embeddings, busca e chamada HTTP quando aplicáveis. Exclui interface
e inicialização do script. Uma execução por versão no comparativo, sem controle
de carga da máquina. Houve rodadas exploratórias adicionais da versão nova.

## Reprodução local

Use Python 3.12, dependências do projeto, embeddings já em cache e Ollama
ativo com o modelo instalado. Confira a revisão em `chroma_db/publicacoes.json`.
O bloco abaixo cria uma pasta temporária e copia apenas a publicação e a
árvore do curso. O código antigo é extraído do Git sem alterar o checkout.
Execute na raiz do projeto.

```bash
source venv/bin/activate
export HF_HUB_OFFLINE=1 OMP_NUM_THREADS=3
export OLLAMA_URL=http://127.0.0.1:11434/api/generate
lab=$(mktemp -d)
export PPC_CHROMA_DIR="$lab/db"
mkdir -p "$lab/base" "$PPC_CHROMA_DIR/cursos"
cp chroma_db/publicacoes.json "$PPC_CHROMA_DIR/"
cp -r chroma_db/cursos/ciencia_computacao "$PPC_CHROMA_DIR/cursos/"
git archive 37972bc -- '*.py' cursos_legados.json | tar -x -C "$lab/base"
cp avaliar_rag.py "$lab/base/"
python "$lab/base/avaliar_rag.py" "$lab/antes.jsonl" --anterior
python avaliar_rag.py "$lab/final.jsonl"
printf 'Resultados em %s\n' "$lab"
python avaliacao/resumo.py
python -m unittest discover -s tests -v
```

A execução anterior carrega somente as funções de prompt e transmissão do
arquivo local do commit de referência via AST e importa os módulos daquela
versão. Use apenas um checkout confiável. Os JSONL novos são diagnósticos
para conferência individual. A aplicação não grava esses arquivos.
A versão anterior pode variar entre execuções por usar amostragem padrão.

## Limitações

- Os objetivos específicos e o perfil recuperam a seção apropriada, mas
  contêm palavras quebradas e linhas deslocadas herdadas da extração.
  Foram classificados como parciais. O regulamento de estágio informa 50%
  no PDF. A revisão contém “5 0%”, portanto a resposta foi recusada.
- O seletor só pode indicar uma fonte ou abster-se. Isso limita sínteses,
  comparações e questões que exijam combinar seções. A ordenação não garante
  que o trecho escolhido responda a todos os detalhes de perguntas inéditas.
- O diagnóstico retornado por `rag_ppc.consultar` permanece em memória. Inclui
  consulta, intenção, entidade, revisão, ficha quando disponível, candidatos,
  escores de ordenação, contexto, prompt quando houver, seleção, motivos e tempos.
  Os escores são heurísticos, não probabilidades nem distâncias vetoriais.
  O chatbot mantém o histórico privado existente, sem persistir diagnósticos.
- A ausência de erros sem suporte observados no ensaio final não demonstra
  ausência de alucinações em outros PPCs. Valide em cursos e perguntas novos
  com revisores acadêmicos antes de generalizar as métricas.

## Conferência após a homologação da fase 6

A [reexecução das 39 perguntas](avaliacao/ajustes.json) registra os tempos,
os caminhos e a comparação literal das respostas com `final.json`. O caminho
de cada consulta permaneceu igual. As 38 respostas idênticas conservam os
resultados da análise anterior. No caso 6, conferimos o texto completo com
as páginas 13–14 do PDF original, normalizando espaços, ligaturas e o número
de página. A seção contém sete itens e termina antes de 2.5.1. Essa resposta
passou de parcial para integral, levando o total a 37/39 pela mesma rubrica.
Os casos 5 e 10 mantêm as ressalvas anteriores. Não houve avaliação cega.

As correções de transcrição se aplicam somente ao perfil da revisão identificada
acima e preservam a evidência original no diagnóstico. Em uma nova revisão,
confira a extração novamente. A página 105 do mesmo PDF usa o cabeçalho
de Licenciatura na ficha de Programação II, reproduzido no fragmento 358.
A causa editorial dessa divergência não foi determinada. O filtro de grau
depende de cabeçalhos explícitos e de um grau inequívoco no nome do curso.

A seleção de Programação II depois do esclarecimento foi verificada em um
turno adicional fora das 39 perguntas. A matriz retornou 100h sem busca vetorial.
