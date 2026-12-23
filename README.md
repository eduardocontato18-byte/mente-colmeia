# Mente Colmeia 🐝

App que reúne todo dia, às 8h, notícias, shows e estreias de:
Harry Styles, Jonas Brothers (Kevin, Joe e Nick), Joseph Quinn e Jamie Campbell Bower.

Tudo roda **de graça na nuvem do GitHub**. Não precisa de servidor nem de computador ligado.

```
 todo dia 08:07                                  qualquer hora
┌──────────────────┐   grava   ┌──────────────┐   abre   ┌──────────────┐
│  GitHub Actions  │ ────────▶ │ docs/dados/  │ ◀─────── │ celular dela │
│  roda monitor.py │           │ (JSON do dia)│          │ (GitHub Pages)│
└──────────────────┘           └──────────────┘          └──────────────┘
```

## Arquivos

| Arquivo | Para que serve |
|---|---|
| `monitor.py` | O "robô": busca no Google News e grava as notícias em `docs/dados/` |
| `config.json` | A lista de famosos e as palavras que contam como show ou estreia. Para adicionar alguém, mexa aqui |
| `docs/index.html` | O app: landing page e tela de notícias |
| `docs/manifest.webmanifest`, `docs/sw.js`, `docs/icones/` | Deixam o site instalável como app no celular |
| `.github/workflows/diario.yml` | A agenda: roda o robô todo dia e publica o site |

## Colocar no ar (uns 10 minutos)

1. Crie uma conta em github.com, se ainda não tiver.
2. Crie um repositório **público** com o nome `mente-colmeia`. O GitHub Pages grátis só funciona em repositório público, e isso não é problema, porque só tem notícias públicas ali.
3. Suba todos os arquivos desta pasta. Pode ser pelo botão *Add file → Upload files*, arrastando tudo, **incluindo a pasta `.github`**.
   - Pelo site, pastas que começam com ponto às vezes não sobem. Se a `.github` não aparecer, crie o arquivo na mão: *Add file → Create new file*, use o nome `.github/workflows/diario.yml` e cole o conteúdo.
4. Vá em **Settings → Pages** e, em *Source*, escolha **GitHub Actions**.
5. Vá em **Settings → Actions → General** e, em *Workflow permissions*, marque **Read and write permissions**.
6. Na aba **Actions**, abra "Mente Colmeia diária" e clique em **Run workflow**.
7. Uns 2 minutos depois, o app vai estar em:
   **`https://SEU-USUARIO.github.io/mente-colmeia/`**

Mande esse link para ela. No celular:
- **iPhone (Safari):** Compartilhar → *Adicionar à Tela de Início*
- **Android (Chrome):** botão *Instalar no celular* da página, ou menu ⋮ → *Instalar app*

Daí em diante ele atualiza sozinho todo dia às 08:07.

## Testar no seu computador

```bash
python3 monitor.py --teste         # busca e grava em docs/dados/, sem enviar nada
cd docs && python3 -m http.server  # abra http://localhost:8000
```

## Novidades da versão 2.0

| O quê | Onde mexer |
|---|---|
| **Filtro melhor:** só entra notícia com o nome no TÍTULO | `config.json` → `no_titulo` de cada famoso |
| **Sites bloqueados / confiáveis** | `config.json` → `fontes_bloqueadas` e `fontes_confiaveis` |
| **Rumor Control:** "Parece rumor", "Desmentido", "Anúncio" | `config.json` → `rumor` (listas de palavras) |
| **Radar:** Comic Con, ingressos, turnê, América Latina | `config.json` → `radar` |
| **Agenda oficial com contagem regressiva** | `docs/agenda.json` (copie o `exemplo` para dentro de `eventos`) |
| Aniversários dos ídolos, temas, Now Playing, assinatura | começo do script em `docs/index.html` |

O que é só dela fica **no celular dela**: salvos, notícias escondidas, eventos que ela adiciona, cores e aniversário.

**Segredo:** 5 toques rápidos no hexágono do topo abrem o tema *Upside Down*. No dia 6/11 ele aparece sozinho.

### Rumor Control: como funciona
É por **palavras do título**: "teria", "segundo fontes", "reportedly" = parece rumor; "nega", "denies" = desmentido; "anuncia", "confirms" = anúncio.
**Não é checagem de fatos.** Uma manchete pode dizer "confirmado" e estar errada. A ideia é só ajudar a separar.

### Projetos (filmes e séries), opcional
1. Crie uma conta grátis em themoviedb.org.
2. Vá em *Settings → API*, peça uma chave de uso pessoal e copie o **API Read Access Token** (o token longo).
3. No GitHub: *Settings → Secrets and variables → Actions → New repository secret*, com o nome `TMDB_TOKEN`.
Sem isso, o app só esconde a aba Projetos.

## Tradução dos títulos
O robô traduz para o português **só os títulos** que vierem em outra língua. A notícia no site original continua igual. O título original fica guardado, e no app dá para ver ele desligando "Mostrar em português" nos Ajustes.
- Usa o Google Tradutor (endereço gratuito e **não oficial**) e, se ele falhar, o MyMemory (gratuito, com cerca de 5 mil caracteres por dia).
- Se os dois falharem, o título aparece no idioma original. Nada quebra.
- Para desligar a tradução: `"traduzir_titulos": false` no `config.json`.

## Cores (Ajustes)
No app, o botão de ajustes no canto de cima abre os temas prontos (Colmeia, Olho grego, Noite de show, Cereja, Menta) e também deixa escolher as próprias cores. Se a combinação ficar ilegível, o app corrige o tom sozinho. A escolha fica salva **no celular dela**.

## Aviso no Telegram (opcional)
Se ela também quiser receber uma mensagem todo dia, crie um bot com o **@BotFather**. Depois, no repositório, vá em *Settings → Secrets and variables → Actions* e crie os secrets `TELEGRAM_TOKEN` e `TELEGRAM_CHAT_ID`.

## Limitações
- A busca usa o RSS do Google News, que não é uma API oficial e pode mudar.
- "Show ou estreia" é só uma notícia com palavras como *show*, *turnê* ou *estreia* no título. Não é uma agenda oficial.
- O app guarda os últimos 30 dias.
- A agenda do GitHub pode atrasar alguns minutos. E se o repositório ficar **60 dias sem nenhuma mudança**, o GitHub pausa a agenda. Como o robô salva as notícias todo dia, isso não deve acontecer.
