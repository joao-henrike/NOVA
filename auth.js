document.addEventListener("DOMContentLoaded",()=>{
  csApplyTheme();
  const $=s=>document.querySelector(s);
  $("#themeButton").onclick=()=>csToggleTheme();
  const toast=msg=>{const e=$("#toast");e.textContent=msg;e.classList.add("show");clearTimeout(toast.t);toast.t=setTimeout(()=>e.classList.remove("show"),3000)};
  const config=window.CLOUDSTART_CONFIG||{};
  let googleInitialized=false;
  async function handleGoogleCredential(response){
    const credential=response?.credential;
    if(!credential){toast("O Google não retornou uma credencial válida.");return;}
    try{
      const result=await CloudStartAPI.googleLogin(credential);
      if(!result || !(result.access_token || result.token || result.user)) throw new Error("Resposta de autenticação inválida do servidor.");
      if(result.access_token || result.token) sessionStorage.setItem("cloudstart_access_token",result.access_token||result.token);
      const user=result.user||{};
      localStorage.setItem("cloudstart_user",JSON.stringify({provider:"google",name:user.name||user.full_name||"Conta Google",email:user.email||"",id:user.id||""}));
      toast("Autenticação Google concluída.");
      setTimeout(()=>location.href="index.html",650);
    }catch(error){console.error("Google OAuth:",error);toast(error.message||"Não foi possível autenticar com Google.");}
  }
  $("#googleButton").onclick=()=>{
    if(!config.GOOGLE_CLIENT_ID){toast("Configure GOOGLE_CLIENT_ID em api-config.js para habilitar o Google.");return;}
    if(!window.google?.accounts?.id){toast("Não foi possível carregar o serviço de autenticação do Google.");return;}
    if(!googleInitialized){google.accounts.id.initialize({client_id:config.GOOGLE_CLIENT_ID,callback:handleGoogleCredential});googleInitialized=true;}
    google.accounts.id.prompt(notification=>{if(notification.isNotDisplayed()||notification.isSkippedMoment())toast("O Google não exibiu a janela de autenticação. Verifique o domínio autorizado no OAuth.");});
  };
  $("#loginForm")?.addEventListener("submit",e=>{e.preventDefault();const fd=new FormData(e.target);if(String(fd.get("password")||"").length<8){toast("A senha deve ter pelo menos 8 caracteres.");return;}toast("Login por e-mail ainda está em modo demonstrativo. Use Google após configurar o OAuth.");});
  $("#registerForm")?.addEventListener("submit",e=>{e.preventDefault();const fd=new FormData(e.target);if(String(fd.get("password")||"").length<8){toast("A senha deve ter pelo menos 8 caracteres.");return;}if(fd.get("password")!==fd.get("confirmPassword")){toast("As senhas não coincidem.");$("[name=confirmPassword]").focus();return;}toast("Cadastro por e-mail ainda está em modo demonstrativo. Use Google após configurar o OAuth.");});
});
