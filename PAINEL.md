# Administração de PPCs da UNIR

## Como funciona

O chatbot público permanece em `appOllamaLocal.py`. A administração funciona
em outro processo Streamlit, com autenticação própria, na porta 8502.
`admin_servico.executar` valida a sessão no servidor antes de cada consulta,
prévia ou alteração. O processo local `worker_ppc.py` lê somente tarefas
predefinidas do SQLite em um diretório privado e confiável. Não existe uma
porta HTTP do worker. Quem pode escrever nesse diretório ou no Chroma tem
privilégios operacionais equivalentes aos do administrador.

O painel usa o catálogo inicial, o índice global e o manifesto de publicações
já existentes. O worker usa o extrator Docling, RapidOCR, o fragmentador e o
construtor de revisões individuais. Nenhum serviço de mensageria é necessário.
O chatbot não precisa montar o volume de documentos administrativos.

## Primeiro teste local isolado

Use a raiz do projeto com Python 3.12 e o ambiente virtual das fases anteriores.
Somente o terminal do painel precisa das credenciais. A geração do hash solicita
uma senha de 14 a 256 caracteres sem exibi-la. Use uma senha única gerada por
um gerenciador. Não grave a senha em arquivos, argumentos ou histórico do shell.

**Terminal 1 — painel**

```bash
source venv/bin/activate
export PPC_ADMIN_DIR="$HOME/.local/share/unir-painel-teste"
export PPC_CHROMA_DIR="$HOME/.local/share/unir-chroma-teste"
export PPC_ADMIN_USER="gestor"
export PPC_ADMIN_HASH="$(python admin_dados.py)"
python -m streamlit run painel_admin.py --server.address=127.0.0.1 --server.port=8502 --server.headless=true --client.showErrorDetails=none --theme.base=light --theme.primaryColor='#14569a'
```

Abra [o painel local](http://127.0.0.1:8502). Entre com o usuário e a senha
escolhidos. A credencial acima só permanece no ambiente desse terminal.
Para reutilizá-la em outra sessão, guarde o hash em um gerenciador de
segredos. Gerar outro hash invalida as sessões anteriores.

**Terminal 2 — worker**

```bash
source venv/bin/activate
export PPC_ADMIN_DIR="$HOME/.local/share/unir-painel-teste"
export PPC_CHROMA_DIR="$HOME/.local/share/unir-chroma-teste"
OMP_NUM_THREADS=2 python -u worker_ppc.py
```

Use `python worker_ppc.py --uma` para atender uma tarefa e sair. Sem worker,
o painel continua disponível e a fila permanece em disco.

**Terminal 3 — chatbot para verificar a publicação de teste**

```bash
source venv/bin/activate
export PPC_CHROMA_DIR="$HOME/.local/share/unir-chroma-teste"
python -m streamlit run appOllamaLocal.py --server.address=127.0.0.1 --server.port=8501 --server.headless=true
```

Abra [o chatbot local](http://127.0.0.1:8501). O catálogo inicial contém
62 cursos mesmo quando o diretório de teste ainda está vazio. A busca
semântica legada depende do banco global, ausente nesse diretório isolado.
A geração depende do Ollama e dos modelos configurados no ambiente.
O primeiro diagnóstico dispensa esses modelos. Para extração e indexação,
provisione os pesos conforme [OCR.md](OCR.md) e o README.

Para trabalhar com a base instalada, use um diretório administrativo
definitivo e a mesma raiz Chroma em todos os processos. O padrão é
`./chroma_db`. A CLI de publicação aceita `--raiz` antes do comando. Não
misture o ambiente de testes com o de produção. A CLI de processamento
preexistente mantém seus caminhos próprios.

## Fluxo de trabalho

1. **Visão geral** mostra os cursos por estado, tarefas, fichas aguardando
   extração, PDFs sem cadastro e revisões ainda sem publicação no histórico.
   As contagens indicam o catálogo e a fila. Não fazem uma verificação de
   saúde de cada banco vetorial.
2. **Cadastro de PPCs** recebe somente PDF. Valide o documento e confira o
   total, o hash e as prévias das páginas. Um PDF repetido é reutilizado.
   Escolha o documento por hash e data. O nome original nunca vira um caminho.
3. Para publicar dois currículos lado a lado, crie identificadores distintos,
   por exemplo `direito_cacoal_presencial_2018` e `direito_cacoal_presencial_2025`.
   Use letras ASCII, números, hífen ou sublinhado e inicie com letra ou número.
   Para corrigir um PPC sob o mesmo identificador, selecione **Atualizar
   curso existente** e crie uma ficha nova. A ficha anterior continua arquivada.
4. Selecione intencionalmente o PDF inteiro ou páginas como `3-14, 18, 21-32`.
   A numeração começa em 1 e segue as páginas físicas do PDF. Confira as
   capas, anexos e limites no original antes de confirmar. Em documento
   compartilhado, faça uma ficha por curso, reutilizando o mesmo PDF.
   Os intervalos devem estar em ordem, sem duplicações dentro da ficha.
5. **Gerenciamento de cursos** permite filtrar, escolher a ficha e solicitar
   diagnóstico ou extração. O modo automático preserva o texto nativo adequado.
   Sempre força reconhecimento nas páginas com conteúdo. Nunca sinaliza
   páginas que exigem OCR e impede a aprovação de saídas insuficientes.
6. **Processamentos** mostra a fila, as datas no fuso de Porto Velho (armazenadas em UTC), a etapa mais recente,
   os últimos 200 registros por tarefa e os resultados. Use **Atualizar dados**
   para acompanhar. A página pode ser fechada. A tarefa continua no worker.
   Se perder a sessão, autentique-se novamente.
7. Compare a prévia e o Markdown página a página. Verifique a classificação,
   avisos, caracteres, tabelas, números e créditos. A confiança do OCR não
   mede a precisão comprovada. Nem toda grade é recuperada. Nenhuma tabela OCR
   vira matriz curricular revisada. Corrija com justificativa ou rejeite resultados incorretos. Para
   repetir algumas páginas use **Reprocessar páginas específicas**. O worker
   mantém o conteúdo das demais, repete a validação de todo o escopo e produz
   outro relatório sem aprovação. Para trocar o modo, refaça o escopo inteiro.
   Repetir o mesmo OCR pode reproduzir o mesmo erro.
8. Após a conferência, aprove a extração. A decisão pertence a esse relatório
   e é permanente. **Indexar este curso** usa o conteúdo aprovado. Confira a
   contagem de fragmentos, o hash da revisão e o relatório. A tarefa não
   publica a revisão. Para atualizar material rejeitado use outra extração.
9. **Revisões e publicações** permite publicar, desativar, reativar ou reverter
   com confirmação explícita. A primeira publicação pelo painel exige a tarefa
   de indexação vinculada à aprovação. Revisões já publicadas antes da instalação
   podem ser restauradas pelo histórico. Uma revisão inédita feita pela CLI
   sem vínculo de aprovação exige passar pelo fluxo do painel. Desativar oculta
   o curso inclusive no legado. Um legado nunca migrado pode voltar ao estado
   legado. Para os demais escolha uma revisão. A mudança aparece na próxima
   interação do estudante. Não há exclusão automática de revisões.
10. **Histórico de operações** apresenta os últimos 500 eventos do painel.
    O banco preserva os registros anteriores. A CLI de manutenção é um canal
    separado e privilegiado, fora da autenticação e auditoria do painel.
    Suas publicações aparecem no histórico do manifesto. Limite o acesso ao host.

## Escopo e integridade

Amostras da CLI com `--paginas` continuam separadas dos escopos administrativos.
A aplicação confere o SHA-256 do PDF, a identidade do relatório, as páginas
autorizadas e sua ordem. Uma página em branco precisa constar no diagnóstico.
Cada outra página deve gerar fragmentos com `pagina_original`. A revisão inclui
o curso, a modalidade, o grau, a versão, o hash original, a seleção, a configuração
e o hash do relatório aprovado. O Chroma é validado em cópia antes de publicar.
Documentos administrativos não usam `tabela.py`, incluindo atualizações de
cursos antigos. Substituir uma revisão com matriz revisada por uma ficha
somente de PDF pode reduzir as respostas determinísticas. Use [Matrizes curriculares](MATRIZES.md) para importar, revisar e aprovar a matriz da ficha antes de indexar. A atualização também desabilita respostas fixas do PDF
integral quando só parte dele pertence ao curso.

## Segurança e configuração

| Variável | Finalidade e padrão |
|---|---|
| `PPC_ADMIN_USER` | Login obrigatório, até 120 caracteres ASCII |
| `PPC_ADMIN_HASH` | Sal e hash scrypt gerados por `python admin_dados.py` |
| `PPC_ADMIN_DIR` | `~/.local/share/unir-ppcs` no Linux e `/dados` no Compose |
| `PPC_CHROMA_DIR` | Banco do painel, worker e chatbot, normalmente `./chroma_db` |
| `PPC_MAX_MB` | 100 MiB por PDF por padrão |
| `PPC_MAX_PAGINAS` | Até 1.000 páginas por padrão |
| `PPC_ADMIN_BASE_PATH` | Prefixo Compose do painel, padrão `chatbot/admin` |
| `PPC_PUBLIC_BASE_PATH` | Prefixo Compose público, padrão preservado `chatbot-ppcs` |
| `HF_HOME`, `PPC_OCR_MODELOS` | Caches já usados pelos modelos do worker |

Sem credenciais válidas o acesso é negado. Use o gerenciador de segredos do
ambiente e forneça o hash apenas ao painel. O mecanismo atual atende uma conta
local. Atribuição individual exige credenciais individuais e integração futura
com o provedor institucional em `admin_dados.py`. Não há MFA ou SSO próprio.
A senha é verificada com scrypt (N=131072, r=8, p=1, sal aleatório de 16 bytes).
O SQLite armazena somente o resumo do token de sessão. A sessão expira por
30 minutos de inatividade ou 8 horas totais, com verificação em cada operação
e conferência periódica da tela. Use **Encerrar sessão** ao sair. Cinco falhas
em cinco minutos limitam novos logins globalmente. Esse limite pode ser usado
para bloquear temporariamente a conta. Aplique limitação adicional no proxy.

Em produção use HTTPS e WSS, controle de acesso à rede administrativa e
preferencialmente um domínio administrativo separado com autenticação
institucional e MFA no proxy. Não desative XSRF ou CORS. Encaminhe WebSockets,
preserve o prefixo e defina limites de upload e tempo no proxy. Configure
`PPC_PUBLIC_BASE_PATH=chatbot` e priorize a rota mais específica
`/chatbot/admin` antes de `/chatbot`. Fora do Compose use
`--server.baseUrlPath=chatbot/admin` no painel. No Coder, encaminhe a porta
8502 de forma privada. Em Dokploy, exponha internamente a porta do serviço
e configure TLS no proxy. Não exponha diretamente SQLite, volumes ou o worker.

A validação de assinatura, estrutura, dimensões e proteção usa PDFium.
Ela não equivale a antivírus nem isola vulnerabilidades dos parsers nativos.
Restrinja uploads a operadores confiáveis, mantenha os parsers atualizados e
limite recursos no host. Proteja PDFs, relatórios e caches como dados internos.
Use um diretório externo ao Git em disco local, com acesso exclusivo ao usuário
dos serviços. Arquivos de conteúdo são gravados sem sobrescrita, em modo
somente leitura. Esse mecanismo não protege contra administradores do host.

## Docker e recuperação

O perfil opcional `administracao` adiciona `painel` e `worker`. Confira a
configuração sem construir imagem nem inicializar serviços.

```bash
docker compose --profile administracao config --quiet
```

Após disponibilizar imagens compatíveis, a inicialização sem build é feita com
`docker compose --profile administracao up -d --no-build`. O painel fica em
`http://127.0.0.1:8502/chatbot/admin` no host. O Compose monta `ppc_admin`
em `/dados` nos dois serviços. Ambos acessam `chroma_data`. O worker compartilha
`ppc_cache` e `huggingface_data`. Não monte o volume administrativo no chatbot.
Se um override local substituir o volume Chroma por uma pasta do host, aplique
a mesma montagem a painel e worker. O painel não requer `pendencia/`.
Verifique a memória disponível para os 6 GiB do worker e os outros serviços.

Use um único host e armazenamento com SQLite, links físicos, `flock` e
substituição atômica. Uma trava de processo limita o trabalho pesado a uma
tarefa. O índice único do SQLite bloqueia tarefas simultâneas para a mesma
ficha. O cancelamento de fila é imediato. Em execução, ele é cooperativo
entre páginas, etapas e lotes. Um lote em andamento pode terminar. Uma
revisão já selada permanece no disco. Uma falha abrupta pode deixar temporários.
Na próxima passagem do worker, tarefas abandonadas passam a interrompidas.
Use **Tentar novamente** para criar outra tarefa. Nunca edite os estados
manualmente. Os registros de fila e publicação vivem em armazenamentos
distintos. Após queda durante uma publicação confira o manifesto, que é
a autoridade para a disponibilidade pública, e reconcilie a auditoria.

Para backup, pause novas alterações e espere o trabalho atual terminar.
Pare os escritores de forma controlada. Faça uma cópia consistente de
`ppc_admin` inteiro (SQLite, arquivos auxiliares e `pdfs/`), `chroma_data`
inteiro (manifestos e todas as revisões), fontes legadas e configuração.
Inclua os caches se precisar restaurar offline. Proteja e criptografe as
cópias. Guarde os segredos separadamente. Para restaurar, use volumes vazios,
a mesma versão da aplicação e permissões adequadas. Com os serviços parados,
valide `PRAGMA integrity_check` no SQLite e confira os hashes dos PDFs e
revisões. Gere outro hash de senha para invalidar sessões restauradas.
Confira a fila antes de ligar o worker, valide o catálogo e teste uma
consulta em ambiente isolado antes de liberar tráfego.
