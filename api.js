/* Cliente HTTP: não simula sucesso quando a API não está configurada. */
(() => {
  const config = window.CLOUDSTART_CONFIG || {};
  const inferredBase = /^https?:$/.test(location.protocol) ? location.origin : "";
  const base = String(config.API_BASE_URL || inferredBase).replace(/\/$/, "");
  const api = {
    get enabled(){ return Boolean(base); },
    async request(path, options = {}) {
      if (!base) throw new Error("API não configurada. O catálogo permanece em modo demonstrativo.");
      const response = await fetch(`${base}${path}`, {
        ...options,
        headers: { "Accept":"application/json", ...(options.body ? {"Content-Type":"application/json"} : {}), ...(options.headers || {}) },
        credentials: "include"
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) {
        const error = new Error(body?.detail || body?.message || `Falha na API (${response.status}).`);
        error.status = response.status;
        throw error;
      }
      return body;
    },
    async getProducts() {
      const result = await this.request(config.PRODUCTS_PATH || "/api/products");
      const products = Array.isArray(result) ? result : (result?.items || result?.products);
      if (!Array.isArray(products)) throw new Error("Resposta inválida: a API não retornou uma lista de produtos.");
      return products;
    },
    async googleLogin(credential) {
      return this.request(config.GOOGLE_AUTH_PATH || "/api/auth/google", {
        method:"POST", body:JSON.stringify({ credential })
      });
    }
  };
  window.CloudStartAPI = api;
})();
