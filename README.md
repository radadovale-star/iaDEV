# iaDEV

Projeto de integração e experimentação com ferramentas de IA.

## RadaAI Gateway

O RadaAI Gateway expõe uma API com formato semelhante ao Ollama e encaminha solicitações para modelos disponibilizados pelo servidor OpenCode. Os modelos são executados pelo provedor configurado no OpenCode; o gateway não baixa nem executa os modelos localmente.

```text
Aplicativo compatível com Ollama
            |
            v
 RadaAI Gateway (127.0.0.1:11435)
            |
            v
 OpenCode Server (127.0.0.1:4096)
            |
            v
 Provedor / modelo remoto
```

### Requisitos

- Python 3.10 ou superior
- OpenCode instalado, configurado e disponível no PATH
- Servidor OpenCode ativo
- Nenhuma dependência Python externa (somente biblioteca padrão)

### Iniciar no Windows

1. Em um terminal, inicie o servidor OpenCode:

   ```powershell
   opencode serve --hostname 127.0.0.1 --port 4096
   ```

2. Em outro terminal, na pasta do repositório, execute:

   ```powershell
   python bridge.py
   ```

3. O gateway ficará disponível em `http://127.0.0.1:11435`.

### Configuração opcional

| Variável | Padrão | Descrição |
|---|---|---|
| `RADAAI_HOST` | `127.0.0.1` | Interface de rede |
| `RADAAI_PORT` | `11435` | Porta HTTP |
| `OPENCODE_URL` | `http://127.0.0.1:4096` | URL do servidor OpenCode |
| `RADAAI_DEFAULT_MODEL` | `opencode/mimo-v2.6-flash-free` | Modelo padrão |
| `OPENCODE_AGENT` | `build` | Agente usado nas sessões |
| `RADAAI_MODEL_CACHE_SECONDS` | `30` | Cache da lista de modelos |

Exemplo:

```powershell
$env:RADAAI_DEFAULT_MODEL = "opencode/mimo-v2.6-flash-free"
$env:OPENCODE_AGENT = "build"
python bridge.py
```

### Endpoints

| Método | Rota | Descrição |
|---|---|---|
| GET | `/` | Estado e versão |
| GET | `/api/version` | Versão da API |
| GET | `/api/tags` | Modelos detectados pelo comando `opencode models` |
| GET | `/api/ps` | Modelos em execução (lista vazia para modelos remotos) |
| POST | `/api/show` | Metadados básicos do modelo |
| POST | `/api/chat` | Conversa no formato Ollama |
| POST | `/api/generate` | Geração no formato Ollama |

### Testar modelos

```powershell
Invoke-RestMethod http://127.0.0.1:11435/api/tags
```

### Testar chat

```powershell
$body = @{
    model = "opencode/mimo-v2.6-flash-free"
    stream = $false
    messages = @(
        @{ role = "user"; content = "Olá! Responda em português." }
    )
} | ConvertTo-Json -Depth 5

Invoke-RestMethod `
    -Uri "http://127.0.0.1:11435/api/chat" `
    -Method POST `
    -ContentType "application/json" `
    -Body $body
```

### Testar generate

```powershell
$body = @{
    model = "opencode/mimo-v2.6-flash-free"
    prompt = "Explique Python em uma frase."
    stream = $false
} | ConvertTo-Json -Depth 5

Invoke-RestMethod `
    -Uri "http://127.0.0.1:11435/api/generate" `
    -Method POST `
    -ContentType "application/json" `
    -Body $body
```

### Compatibilidade e limitações

- A API implementa endpoints comuns do formato Ollama, mas ainda não oferece compatibilidade integral com todos os clientes.
- O OpenCode conclui a resposta antes de o gateway enviá-la. Com `stream=true`, o texto já concluído é dividido em eventos NDJSON. Isso **não** é geração token a token.
- Modelos remotos aparecem com tamanho zero; eles não são instalados no Ollama.
- Embeddings, imagens, áudio, ferramentas e gerenciamento de modelos ainda não estão implementados.
- Uma nova sessão OpenCode é criada para cada solicitação.

### Segurança

Por padrão, o servidor escuta somente em `127.0.0.1`. Mantenha esse padrão para uso local. Não exponha o gateway à internet: esta versão ainda não implementa autenticação ou autorização.

### Desenvolvimento

O servidor principal está em `bridge.py` e usa apenas módulos da biblioteca padrão do Python.
