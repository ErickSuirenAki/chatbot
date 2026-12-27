# 🎓 Chatbot de PPCs — UNIR (multi-curso, Ollama local)

Assistente virtual para consulta a Projetos Pedagógicos de Curso (PPCs) da Universidade Federal de Rondônia (UNIR), usando arquitetura **RAG** (*Retrieval-Augmented Generation*) com modelo de linguagem rodando **100% localmente** via [Ollama](https://ollama.com/).

Suporta **múltiplos cursos ao mesmo tempo** no mesmo chatbot — atualmente:
* Ciência da Computação
* Pedagogia — Licenciatura

---

## O que ele faz

Permite consultar informações do PPC de um curso (disciplinas, pré-requisitos, carga horária, matriz curricular, eletivas etc.) em linguagem natural, por meio de um chat web feito com Streamlit. O usuário escolhe o curso desejado num seletor, e o chatbot responde apenas com base no PPC daquele curso.

O fluxo é:

1. Cada PDF de PPC é convertido em texto estruturado (Docling) e combinado com a matriz curricular escrita manualmente em Python, específica de cada curso.
2. Todo esse conteúdo é transformado em vetores (embeddings) e salvo em **um único banco vetorial** (ChromaDB), com cada trecho marcado com o metadado `curso`.
3. Quando o usuário pergunta algo:
   * primeiro o sistema tenta responder de forma **determinística**, direto pelas tabelas curriculares cadastradas (carga horária, créditos, pré-requisitos, listagem por período) — sem depender do LLM e sem geração de números pelo modelo; os dados cadastrados ainda precisam ser conferidos (`resposta_estruturada.py`);
   * se não for esse tipo de pergunta, busca os trechos mais relevantes **filtrando pelo curso selecionado** e monta um prompt com esse contexto para o LLM.
4. O prompt é enviado a um modelo de linguagem (Llama 3.1) rodando localmente via Ollama, que gera a resposta em streaming.
5. Cada sessão mantém conversas privadas, separadas por curso. É possível criar, trocar, excluir e exportar as conversas pela barra lateral. O arquivo antigo `historico_conversas.json` não é carregado automaticamente.

---

## Tecnologias utilizadas

| Componente         | Tecnologia                | Função                                                        |
| -------------------- | --------------------------- | ---------------------------------------------------------------- |
| Extração de PDF       | Docling (IBM)                | Converte o PPC em texto estruturado, preservando tabelas         |
| Dados estruturados    | `cursos/<curso>/tabela.py`    | Matriz curricular e eletivas de cada curso, escritas manualmente |
| Embeddings            | BAAI/bge-m3 (HuggingFace)     | Representação vetorial semântica dos textos                      |
| Banco Vetorial        | ChromaDB                      | Armazenamento e busca dos trechos relevantes, filtrável por curso |
| LLM                   | Llama 3.1 via Ollama          | Geração de respostas em linguagem natural, 100% local             |
| Interface Web         | Streamlit                     | Interface de chat, com seletor de curso                          |
| Framework de IA       | LangChain                     | Integração entre recuperação (retriever) e o banco Chroma         |
| Resposta determinística | `resposta_estruturada.py`   | Responde perguntas objetivas direto pelos metadados, sem LLM      |
| Histórico de conversas | `historico.py` (JSON local)  | Conversas privadas por sessão e curso, com exportação                |

---

## Estrutura do projeto

```text
├── cursos/
│   ├── ciencia_computacao/
│   │   ├── ppc.pdf         # PDF do PPC do curso
│   │   └── tabela.py       # matriz curricular e eletivas do curso
│   └── pedagogia/
│       ├── ppc.pdf
│       └── tabela.py
├── pendencia/             # PDFs digitalizados aguardando OCR, separados por campus
├── cursos_config.py        # registro central: quais cursos existem
├── tabela_utils.py         # lógica compartilhada entre todos os cursos
├── resposta_estruturada.py # resposta direta por metadados (sem LLM), identificação conservadora de disciplina
├── historico.py            # persistência de múltiplas conversas, isoladas por curso
├── processar_pdf.py        # gera o banco vetorial (chroma_db) a partir de todos os cursos
├── appOllamaLocal.py       # interface de chat (Streamlit), com seletor de curso
├── chroma_db/               # banco vetorial gerado (não vai pro Git)
├── banco_utils.py          # publicação segura e versionada do índice
├── requirements.txt        # versões das dependências do ambiente local
├── tests/                  # testes de regressão sem modelos ou PDFs
├── historico_conversas.json # histórico legado; não é carregado pelo app
├── .gitignore
└── README.md
```

> Cada curso é independente em `cursos/<id>/`. Os novos cadastros usam `curso.json`, sem precisar editar `cursos_config.py`.

---

## Como executar localmente

### Pré-requisitos

* Python 3.10 ou superior
* Git
* [Ollama](https://ollama.com/download) instalado na máquina

### 1. Clonar o repositório

```bash
git clone git@github.com:ErickSuirenAki/chatbot.git
cd chatbot
```

### 2. Criar e ativar um ambiente virtual

```bash
python3 -m venv venv
source venv/bin/activate      # Linux/Mac
venv\Scripts\activate         # Windows
```

### 3. Instalar as dependências

```bash
pip install -r requirements.txt
```

### 4. Instalar e preparar o Ollama

Baixe e instale o Ollama em https://ollama.com/download, depois baixe o modelo usado pelo projeto:

```bash
ollama pull llama3.1
```

Deixe o serviço do Ollama rodando (normalmente sobe automaticamente após a instalação, escutando em `http://localhost:11434`).

### 5. Gerar o banco vetorial a partir dos PPCs

Este passo lê **todos os cursos cadastrados em `cursos_config.py`**, processa os PDFs e as matrizes curriculares, gera os embeddings e cria a pasta `chroma_db/`. Execute para habilitar a busca semântica e sempre que algum PDF ou `tabela.py` for atualizado:

```bash
python processar_pdf.py
```

⚠️ Esse processo é pesado (OCR + embeddings) e pode consumir bastante RAM. Se sua máquina tiver pouca memória (8 GB ou menos), feche outros programas pesados (incluindo o próprio Ollama) enquanto ele roda, para evitar que o sistema operacional finalize o processo por falta de memória (OOM killer).

### 6. Executar o chatbot

```bash
streamlit run appOllamaLocal.py
```

Para usar o mesmo modelo testado no servidor público, instale-o e selecione-o ao iniciar o app:

```bash
ollama pull qwen3.5:2b
PPC_OLLAMA_MODEL=qwen3.5:2b streamlit run appOllamaLocal.py
```

O Streamlit abre automaticamente uma aba no navegador (geralmente em `http://localhost:8501`). Escolha o curso desejado no seletor no topo da página.

---

## Como funciona por dentro

### `cursos_config.py`
Lista central de todos os cursos disponíveis no sistema, mapeando um `id` curto (ex: `pedagogia`) para o nome legível do curso e a pasta onde estão seus arquivos.

### `cursos/<curso>/tabela.py`
Contém a matriz curricular completa (por período/semestre) e a lista de disciplinas eletivas de **um** curso, escritas manualmente como dicionários Python. Cada disciplina tem nome, pré-requisitos, créditos e carga horária.

> Os dados foram transcritos manualmente e precisam ser conferidos no PPC. Em Pedagogia, os créditos das optativas são estimados por equivalência de horas, e os pré-requisitos cadastrados nos estágios precisam de revisão. Um campo vazio não comprova ausência oficial de pré-requisitos.

### `tabela_utils.py`
Módulo compartilhado por todos os cursos. Transforma os dicionários de `tabela.py` em `Document`s do LangChain — tanto em formato de tabela (visão geral por período) quanto em fichas individuais por disciplina, além de gerar textos descritivos em linguagem natural (que ajudam a busca semântica a encontrar a disciplina certa mesmo quando a pergunta não usa o vocabulário exato da tabela). **Todo documento gerado aqui recebe `metadata["curso"]`**, que é a peça-chave que permite filtrar a busca por curso depois.

### `processar_pdf.py`
1. Percorre todos os cursos cadastrados em `cursos_config.py`.
2. Para cada curso, usa o **Docling** para converter o `ppc.pdf` em Markdown, preservando tabelas, e divide esse conteúdo em pedaços menores (chunks).
3. Junta os chunks do PDF com os documentos gerados por `tabela_utils.py` (tabelas + fichas + descritivos), todos marcados com o metadado do curso correspondente.
4. Gera os embeddings de tudo com o modelo `BAAI/bge-m3` e salva num **único** banco vetorial ChromaDB, na pasta `chroma_db/`.

### `resposta_estruturada.py`
Camada consultada antes do LLM. As consultas objetivas usam diretamente as tabelas dos cursos, preservando disciplinas repetidas em diferentes períodos. Créditos estimados são sinalizados. Nomes ou intenções ambíguos seguem para a busca semântica. O carregador de metadados do Chroma continua disponível para compatibilidade e ignora registros descritivos incompletos.

### `historico.py`
A interface mantém conversas em `st.session_state`, privadas para cada sessão. Elas podem ser exportadas pelo botão lateral e podem ser perdidas ao encerrar ou reiniciar a sessão. As funções de leitura e gravação em disco exigem caminho explícito; a gravação usa substituição atômica. Não há conta de usuário nem sincronização entre dispositivos. O histórico legado foi preservado, mas não é aberto automaticamente.

### `appOllamaLocal.py`
1. Carrega as fichas estruturadas diretamente das tabelas dos cursos e abre a base vetorial sob demanda.
2. Mostra um seletor para o usuário escolher o curso. Cada curso tem seu próprio conjunto de conversas, gerenciado na barra lateral (nova conversa, trocar, excluir).
3. Para cada pergunta, tenta primeiro `responder_estruturado()` (sem LLM). Se não houver resposta determinística, combina a busca textual do PPC com a busca semântica, quando disponível, sempre no curso selecionado. O prompt recebe os trechos encontrados e o histórico recente.
4. Envia esse prompt para o Ollama (`http://localhost:11434/api/generate`, modelo `llama3.1`) em modo *streaming*, exibindo a resposta token a token.
5. Responde com frases naturais, sem exibir fontes ou caminhos de arquivos. Se a geração pelo Ollama falhar, exibe os trechos recuperados e mantém essa resposta no histórico da sessão.

---

## Como adicionar um novo curso

Use apenas PDFs pesquisáveis em `cursos/`. Documentos digitalizados aguardando OCR ficam em `pendencia/`.

1. Criar a pasta `cursos/<id_do_curso>/`.
2. Colocar o PDF do PPC dentro, nomeado `ppc.pdf`.
3. Opcionalmente, criar `cursos/<id_do_curso>/tabela.py` com `MATRIZ_CURRICULAR` e `ELETIVAS` revisadas, para respostas estruturadas.
4. Criar `curso.json` com nome, campus e versão na pasta do curso (veja a seção de inclusão de cursos de todos os campi).
5. Indexar e publicar o curso conforme a seção de publicação individual.

Nenhum outro arquivo precisa ser alterado.

---

## Exemplos de perguntas

* "Quais são os pré-requisitos de Banco de Dados I?"
* "Qual a carga horária de Programação Orientada a Objetos?"
* "Em que período é ofertada Didática?"
* "Quais disciplinas fazem parte do 5º período?"
* "Quais são as disciplinas eletivas do curso?"

---

## Solução de problemas

* **Erro de conexão com o Ollama** (`ConnectionError`): verifique se o Ollama está instalado e rodando (`ollama list` deve funcionar no terminal).
* **Modelo não encontrado**: rode `ollama pull llama3.1` novamente.
* **Pasta `chroma_db` não existe / respostas vazias**: rode `python processar_pdf.py` antes de iniciar o Streamlit.
* **`processar_pdf.py` trava ou o processo é encerrado sozinho**: provavelmente falta de memória RAM (o sistema operacional finaliza o processo). Rode fora do VS Code, direto no terminal, feche programas pesados durante o processamento e monitore com `free -h`.
* **O modelo responde algo que não está no PPC (alucinação)**: confira a extração do PDF e os dados das tabelas para verificar se a informação correta está disponível. Se sim, é o modelo ignorando o contexto — o prompt já inclui instruções restritivas contra isso, mas modelos locais menores erram mais que modelos maiores.
* **Erro ao instalar `docling` ou `sentence-transformers`**: essas bibliotecas podem exigir mais RAM/tempo na primeira instalação; confira se seu Python é 3.10+.

---

## Limitações atuais

* A qualidade das respostas do fluxo LLM depende da recuperação correta dos trechos relevantes e da capacidade do modelo local de seguir instruções sem alucinar (a camada determinística em `resposta_estruturada.py` cobre apenas perguntas objetivas sobre créditos, carga horária, pré-requisitos e listagem por período).
* As conversas são privadas por sessão, sem autenticação ou persistência entre sessões. Exporte antes de fechar; o arquivo legado permanece no disco sem ser carregado pelo app.
* Respostas geradas dependem do Ollama. Consultas estruturadas e totais conferidos funcionam sem o modelo ou o índice vetorial. A busca textual usa o cache do Docling ou o comando `pdftotext` do Poppler.
* O curso é escolhido manualmente pelo usuário num seletor — o chat não tenta detectar automaticamente de qual curso a pergunta se trata.
* Não substitui a consulta oficial ao PPC.

---

## Objetivo do projeto

Projeto desenvolvido com fins acadêmicos e de pesquisa, explorando técnicas de Recuperação de Informação, Embeddings, Bancos Vetoriais, Modelos de Linguagem (LLMs) e arquitetura RAG aplicadas ao contexto educacional, rodando de forma totalmente local com Ollama e suportando múltiplos cursos simultaneamente.


## Atualização segura e verificação

A indexação cria uma versão nova em `chroma_db/versoes/` e publica `chroma_db/ativo.json` somente depois de conferir a quantidade de documentos. Falhas de conversão ou indexação preservam a base ativa. Bancos antigos diretamente em `chroma_db/` continuam compatíveis. Versões anteriores são mantidas e ocupam espaço em disco; não remova uma versão que esteja em uso pelo aplicativo.

As correções estruturadas passam a valer ao reiniciar o Streamlit. Para atualizar os textos usados pela busca semântica, execute novamente `python processar_pdf.py`. Isso pode ser demorado.

Execute os testes sem baixar modelos ou reprocessar os PDFs:

```bash
python -m unittest discover -s tests -v
```

As versões de `requirements.txt` correspondem ao ambiente local encontrado durante a revisão. O processamento completo dos PDFs e a geração real pelo Ollama precisam ser validados no ambiente de execução.

O arquivo legado de conversas já estava versionado. A inclusão no `.gitignore` impede novos arquivos, mas não remove versões já rastreadas nem o histórico anterior do Git.

Perguntas de continuação, como “e pra cursar essa daí?”, são resolvidas antes da busca usando a última resposta da conversa atual e o curso selecionado. Quando a resposta apresenta mais de uma disciplina possível, o chat pergunta a qual delas você se refere. A consulta explícita também é usada na busca semântica, evitando pesquisar apenas o pronome.

A consulta inversa de pré-requisitos reconhece perguntas como “ela tranca quais disciplinas?” e “quais disciplinas não posso fazer se reprovei nela?”. A resposta lista dependências diretas cadastradas para o curso, sem confundi-las com atrasos indiretos na cadeia curricular. Perguntas novas não herdam automaticamente a intenção da pergunta anterior; quando precisam da busca semântica, levam o nome da disciplina resolvida no contexto.


## Organização dos documentos

- `cursos/`: 62 cursos com PDFs pesquisáveis, disponíveis para indexação. Cada pasta contém seu próprio `ppc.pdf`; os novos cursos também possuem `curso.json`.
- `pendencia/`: 7 PDFs digitalizados, separados por campus, que precisam de OCR. Eles não entram no cadastro nem na indexação dos cursos.

Diferenças entre o ano do arquivo e o ano indicado no documento não impedem o cadastro. Cópias idênticas foram consolidadas, preservando o conteúdo dos documentos recebidos. Os arquivos auxiliares dos PDFs pendentes também ficam em `pendencia/`.

Para adicionar um curso pesquisável, crie uma pasta em `cursos/` com `ppc.pdf` e `curso.json`:

```json
{
  "nome": "Nome do curso e habilitação",
  "campus": "Nome do campus",
  "versao": "Identificação da matriz"
}
```

O indexador descobre o cadastro automaticamente. O seletor passa a exibir o novo curso após a publicação individual. `tabela.py` é opcional para consulta ao texto do PDF; respostas estruturadas sobre disciplinas e pré-requisitos exigem uma matriz revisada.

Confira os arquivos sem carregar modelos:

```bash
python processar_pdf.py --validar
```

Para reconstruir apenas o banco global legado com os cursos de `cursos/`, execute `python processar_pdf.py`. Os documentos de `pendencia/` ficam fora desse processamento. O banco atual só é substituído depois de concluir e validar a nova base. A organização das pastas, sozinha, não atualiza o banco.

As conversões concluídas ficam em `cache_ppcs/` e são reaproveitadas. Esse cache não é uma pasta de entrada de PDFs.

### Publicação individual

Execute na raiz do projeto, com o mesmo volume de dados e usuário do Streamlit.
Use uma pasta distinta para cada PPC que deva continuar disponível em paralelo.
Substitua os identificadores de revisão pelos hashes completos retornados pela listagem.

```bash
curso=ciencia_computacao
python processar_pdf.py --curso "$curso"
python administrar_ppcs.py listar --curso "$curso"
python administrar_ppcs.py status --curso "$curso"
python administrar_ppcs.py publicar --curso "$curso" --revisao REVISAO_ID
python administrar_ppcs.py historico --curso "$curso"
```

A primeira linha de processamento pode ser omitida se a revisão já existir.
A publicação valida os arquivos, os fragmentos e os vetores em uma cópia temporária.
O Streamlit lê a mudança na interação seguinte. O texto e as fichas de disciplinas
vêm dos registros da revisão. Editar o material de origem exige outra indexação
e publicação para alterar as respostas. Mantenha apenas código confiável em
`tabela.py`, executado pelo indexador e pela leitura de matrizes legadas.

Para restaurar uma revisão já publicada, consulte o histórico e use seu identificador.
Para ocultar o curso, use a desativação. As operações abaixo são independentes.

```bash
python administrar_ppcs.py reverter --curso "$curso" --revisao REVISAO_ANTERIOR
python administrar_ppcs.py desativar --curso "$curso"
```

Uma nova publicação reativa o curso. A desativação também pode ocultar um
curso legado sem publicação anterior. O painel permite restaurar esse estado
legado ou publicar uma revisão individual. As revisões permanecem em `chroma_db/cursos/<id>/versoes/`.
Preserve `chroma_db/publicacoes.json` junto com elas nos backups. Ele contém o
histórico e as desativações. Sua ausência seleciona o catálogo inicial de
`cursos_legados.json`, que identifica os 62 cursos da migração.

Use armazenamento local com suporte a `flock` e substituição atômica.
Reserve espaço temporário para uma cópia do índice por consulta semântica
simultânea. A CLI aceita `--raiz CAMINHO` antes do comando para operar em
um volume de testes.

### OCR e avaliação de PDFs

Consulte [OCR.md](OCR.md) para diagnosticar páginas, testar uma amostra sem
embeddings, interpretar os indicadores e indexar um PPC depois da conferência.

### Administração de PPCs

O [guia do painel administrativo](PAINEL.md) descreve o acesso restrito em
`painel_admin.py`, a fila persistente de `worker_ppc.py`, a seleção de páginas
de PDFs compartilhados, a conferência do OCR e a publicação manual. A aplicação
dos estudantes continua em `appOllamaLocal.py` e dispensa login. O perfil
Compose `administracao` é opcional. Configure as credenciais antes de usá-lo.

Para novos cadastros, consulte [Correções e matrizes curriculares](MATRIZES.md).
O painel permite revisar páginas, importar CSV ou JSON e aprovar uma matriz
antes da indexação individual. O fluxo legado com `tabela.py` permanece disponível.
