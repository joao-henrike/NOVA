# Backend Integration — CloudStart Commerce

## Situação confirmada na documentação NOVA (main)
O README de `apps/frontend` declara que o catálogo, carrinho, filtros, comparação e orçamento ainda usam dados no cliente e que não existem APIs backend de produtos, pedidos ou pagamento. O backend documentado suporta OAuth Google/Apple configurado; não autenticação por usuário/senha. O frontend pode consultar `/api/health` e `/api/health/db` no ambiente integrado.

## O que esta versão prepara
- `api-config.js`: URL base e caminhos configuráveis.
- `api.js`: cliente HTTP, validação de resposta de produtos e tratamento de erros.
- `app.js`: loading, erro e atualização do catálogo quando `GET /api/products` estiver disponível.
- `auth.js`: Google Identity Services; envia a credencial para o endpoint de autenticação configurado e só cria sessão após resposta válida.

## Bloqueios para concluir FE-08
BE-16 precisa entregar os contratos oficiais, no mínimo:
- Listagem/detalhe de produtos e filtros, incluindo IDs/SKUs estáveis, preço, disponibilidade, imagens e paginação.
- Cotação: criação, consulta, atualização e regras de validade/preço.
- Carrinho: criação/consulta/alteração/remoção, usuário/sessão, preço calculado no servidor.
- Pedido: confirmação e consulta de status, idempotência e regras de autorização.
- Formato de erros, autenticação/autorização, CORS (se aplicável) e exemplos de payload.

Não presumir esses contratos nem criar pedidos fictícios. Até BE-16 estar pronto, o carrinho e orçamento locais permanecem identificados como demonstração.

## OAuth Google
Configurar `GOOGLE_CLIENT_ID` em `api-config.js`, autorizar as origens HTTPS no Google Cloud e confirmar a rota `GOOGLE_AUTH_PATH`. O backend deve validar assinatura, emissor, audiência, expiração e nonce quando aplicável; não confiar em dados de perfil enviados pelo browser. Tokens de sessão devem seguir a política segura definida pelo backend.

## Definition of Done
- Contratos BE-16 publicados e implementados.
- Produtos, cotação, carrinho e pedido persistidos e consistentes no backend.
- Estados loading/vazio/erro/autorização tratados.
- Testes E2E positivos e negativos registrados.
- Comparação API/UI e evidências vinculadas ao PR/commit/ambiente.
- Nenhum segredo no frontend e nenhuma compra simulada apresentada como real.
