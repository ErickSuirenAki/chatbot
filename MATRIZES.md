# Correções e matrizes curriculares

## Atualização e armazenamento

Faça o backup descrito em [PAINEL.md](PAINEL.md) e reinicie painel e worker
com a mesma versão do código. A abertura do SQLite cria as tabelas adicionais
`edicoes`, `matrizes` e `vinculos`. Não há conversão automática de arquivos ou
reindexação. As tarefas de correção guardam relatórios completos. Dimensione
o armazenamento e proteja os backups, que incluem as versões anteriores,
os textos, as justificativas e a identidade de quem editou.

Em **Processamentos**, abra uma extração concluída. Compare o PDF e o texto
e examine os alertas, inclusive quando a confiança do OCR for alta. Eles
indicam padrões suspeitos e podem ter falsos positivos. Confira a diferença
com o texto bruto, justifique e salve. Mesmo uma conferência sem mudança
gera uma versão. A restauração também cria uma versão. Se outra sessão já
criou uma sucessora, abra a tarefa mais recente antes de editar.

Para repetir o OCR, informe as páginas originais em **Reprocessar páginas
específicas**. O worker preserva as demais. Confirme explicitamente a repetição
de páginas revisadas. As correções dessas páginas continuam disponíveis na
versão anterior. Confira e aprove o novo relatório completo.

## Matriz de uma ficha

Selecione a ficha do curso, campus e versão do PPC. Cadastre primeiro as
disciplinas referenciadas ou importe o conjunto. Sugestões de tabelas com
cabeçalhos reconhecidos preenchem apenas campos para conferência. Compare
cada linha com o PDF. A aprovação exige ao menos uma disciplina e página
original dentro do escopo para cada uma. Confira avisos de campos ausentes,
homônimos e divergências de horas. Remova referências antes de excluir uma
disciplina. Uma matriz em rascunho bloqueia novas indexações dessa ficha.

Em **Importar**, baixe o modelo CSV. Envie UTF-8, até 2 MiB e 2.000 registros.
No CSV use ponto e vírgula, cabeçalho completo, ponto decimal e campos vazios
para dados desconhecidos. No JSON envie uma lista de objetos. Exemplo sintético
para um documento com páginas 1 e 2 autorizadas, exclusivo para laboratório.

```json
[
  {"id":"a","codigo":"MAT01","nome":"Álgebra","periodo":1,"natureza":"obrigatoria","total":60,"pagina":1},
  {"id":"b","nome":"Cálculo","natureza":"optativa","pre":["a"],"outras":{"Extensão":10},"pagina":2}
]
```

| Campos | Conteúdo |
|---|---|
| id | Estável, obrigatório, até 80 caracteres ASCII. Comece com letra ou dígito. Também aceita ponto, hífen e sublinhado depois do primeiro caractere. |
| codigo, nome, natureza | Código do PPC se disponível, nome obrigatório e natureza obrigatoria ou optativa |
| periodo, pagina | Inteiros positivos quando presentes |
| total, teorica, pratica, creditos | Números não negativos. Zero representa valor explícito |
| outras | Objeto JSON associando categoria e horas, também no CSV |
| pre, alternativas, co, equivalentes | Listas de IDs, separados por barra vertical no CSV |
| observacoes | Condições acadêmicas em uma linha, até 1.500 caracteres |

Todos os IDs de `pre` são exigidos em conjunto. Quando houver `alternativas`,
uma delas também é exigida. Registre condições mais complexas nas observações.
Correquisitos e equivalências têm relações próprias, sem inferência de reciprocidade.
IDs e códigos duplicados, autorreferências, destinos inexistentes e ciclos
sem alternativa viável impedem salvar. Evite fórmulas de planilha e texto
iniciado por =, +, - ou @.

Um ID existente substitui a linha inteira, inclusive campos omitidos.
Linhas ausentes do arquivo permanecem. Confira alterações e confirme a prévia.
Exporte antes de editar em lote e preserve os IDs. Se outra pessoa alterar
a matriz, obtenha nova prévia. A opção de legado lê apenas os literais locais
de Ciência da Computação e Pedagogia. Confira relações por nome, períodos,
natureza e referências de página. Créditos estimados das optativas de
Pedagogia ficam em branco. Nenhum arquivo Python é enviado ou executado
pelo importador. Use a migração inicial sobre matriz vazia e depois edite
a exportação estruturada.

**Aprovar** cria uma versão da matriz. Volte à extração aprovada para indexar.
O worker fixa o relatório e a matriz vinculados à tarefa. O manifesto da
revisão registra `relatorio_sha256`, `matriz_id` e `tabela_sha256` quando há
matriz. Os registros curriculares acompanham os fragmentos no índice.
Publicar ou reverter seleciona o conjunto completo. O chatbot não consulta
os rascunhos no SQLite.

## Homologação local isolada

Em três terminais na raiz, use uma pasta nova e repita este bloco em cada um.

```bash
source venv/bin/activate
export PPC_ADMIN_DIR="$HOME/.local/share/unir-fase5-lab/admin"
export PPC_CHROMA_DIR="$HOME/.local/share/unir-fase5-lab/chroma"
```

No primeiro terminal gere uma senha local conforme [PAINEL.md](PAINEL.md).

```bash
export PPC_ADMIN_USER=gestor
export PPC_ADMIN_HASH="$(python admin_dados.py)"
python -m streamlit run painel_admin.py --server.address=127.0.0.1 --server.port=8502 --server.headless=true
```

No segundo terminal inicie a fila.

```bash
OMP_NUM_THREADS=2 python -u worker_ppc.py
```

No terceiro inicie o chatbot.

```bash
python -m streamlit run appOllamaLocal.py --server.address=127.0.0.1 --server.port=8501 --server.headless=true
```

Use os modelos locais descritos no README e em [OCR.md](OCR.md).
A pasta isolada não contém o banco global.

1. Em http://127.0.0.1:8502 cadastre um curso de laboratório com PDF sintético
   de três páginas, incluindo Álgebra e Cálculo. Extraia em automático.
2. Corrija uma ocorrência na página 1. Salve, confira o histórico, restaure e
   corrija novamente. Repita só a página 3 e confira a preservação da página 1.
3. Aprove o texto. Importe o JSON acima, confirme a prévia, aprove a matriz e
   indexe. Publique manualmente a revisão A e anote seu identificador.
4. Em http://127.0.0.1:8501 selecione o curso e pergunte “Qual a carga horária
   de MAT01?” e “Qual o pré-requisito de Cálculo?”. Verifique 60h e Álgebra.
5. Somente no laboratório, altere o total para 90h. Confira que o rascunho
   mantém 60h no chat. Aprove, indexe com a mesma extração e verifique que
   B difere de A. Publique B e confira 90h em nova pergunta.
6. Em **Revisões e publicações**, reverta para A, confirme e repita a consulta.
   Espere 60h sem enfileirar indexação. Confira o histórico.
