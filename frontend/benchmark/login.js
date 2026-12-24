const $ = (id) => document.getElementById(id);
let register = false;
$("toggle").onclick = () => {
  register = !register;
  $("loginTitle").textContent = register ? "创建独立工作区" : "登录工作区";
  $("toggle").textContent = register ? "已有账号" : "创建账号";
  $("submit").textContent = register ? "注册并登录" : "登录";
  $("password").autocomplete = register ? "new-password" : "current-password";
  $("problem").textContent = "";
};
$("loginForm").onsubmit = async (e) => {
  e.preventDefault();
  $("submit").disabled = $("toggle").disabled = true;
  try {
    const r = await fetch(register ? "/register" : "/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("username").value,
        password: $("password").value,
      }),
    });
    if (r.ok) {
      new BroadcastChannel("benchmark-workspace").postMessage("changed");
      location.replace("/");
    } else $("problem").textContent = (await r.json()).detail;
  } catch {
    $("problem").textContent = "服务不可用，请重试。";
  } finally {
    $("password").value = "";
    $("submit").disabled = $("toggle").disabled = false;
  }
};
