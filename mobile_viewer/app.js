/* CrusherOS read-only PWA shell. Live API wiring is pending backend integration. */
const API_BASE = "/api/mobile/v1";
const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem("crusheros_viewer_token");

function setSignedIn(user) {
  $("login-panel").classList.add("hidden");
  $("app-panel").classList.remove("hidden");
  $("logout").classList.remove("hidden");
  if (user?.company_name) $("company-name").textContent = user.company_name;
}
function setSignedOut() {
  token = null;
  sessionStorage.removeItem("crusheros_viewer_token");
  $("login-panel").classList.remove("hidden");
  $("app-panel").classList.add("hidden");
  $("logout").classList.add("hidden");
}
async function api(path, options={}) {
  const response = await fetch(API_BASE + path, {
    ...options,
    headers: {"Content-Type":"application/json", ...(token ? {Authorization:"Bearer "+token}:{}), ...(options.headers||{})}
  });
  if (!response.ok) {
    if (response.status === 401) setSignedOut();
    const body = await response.json().catch(()=>({}));
    throw new Error(body.message || body.error || (response.status === 404 ? "The mobile viewer API is not connected yet." : "Request failed ("+response.status+")."));
  }
  return response.status === 204 ? null : response.json();
}
$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-error").textContent = "";
  try {
    const data = await api("/auth/login", {method:"POST",body:JSON.stringify({email:$("email").value.trim(),password:$("password").value})});
    token = data.access_token;
    sessionStorage.setItem("crusheros_viewer_token", token);
    setSignedIn(data.user);
    await refreshDashboard();
    await loadRecords();
  } catch (error) { $("login-error").textContent = error.message; }
});
$("logout").addEventListener("click", async () => {
  try { await api("/auth/logout",{method:"POST"}); } catch (_) {}
  setSignedOut();
});
async function refreshDashboard() {
  try {
    const d = await api("/dashboard");
    $("trips").textContent = d.trips ?? "—";
    $("tonnage").textContent = d.net_weight_mt == null ? "—" : Number(d.net_weight_mt).toLocaleString()+" MT";
    $("sales").textContent = d.sales == null ? "—" : "₹"+Number(d.sales).toLocaleString("en-IN");
    $("outstanding").textContent = d.outstanding == null ? "—" : "₹"+Number(d.outstanding).toLocaleString("en-IN");
    $("sync-label").textContent = d.last_synced_at ? "Cloud data last synced: "+new Date(d.last_synced_at).toLocaleString() : "No successful cloud sync reported yet";
  } catch (error) { $("sync-label").textContent = error.message; }
}
async function loadRecords() {
  const list=$("record-list"); list.innerHTML='<div class="empty">Loading records…</div>';
  try {
    const type=$("record-type").value, q=encodeURIComponent($("search").value.trim());
    const data=await api("/"+type+"?query="+q+"&page=1&page_size=30");
    const items=data.items||[];
    if(!items.length){list.innerHTML='<div class="empty">No records found.</div>';return;}
    list.innerHTML=items.map(item=>{
      const title=item.vehicle_number||item.invoice_number||item.party_name||item.material_name||item.description||item.name||"Record";
      const detail=[item.created_at,item.material,item.status,item.net_weight_mt!=null?item.net_weight_mt+" MT":null].filter(Boolean).join(" · ");
      return '<article class="record-item"><strong></strong><small></small></article>';
    }).join("");
    [...list.children].forEach((node,i)=>{const item=items[i];node.querySelector("strong").textContent=item.vehicle_number||item.invoice_number||item.party_name||item.material_name||item.description||item.name||"Record";node.querySelector("small").textContent=[item.created_at,item.material,item.status,item.net_weight_mt!=null?item.net_weight_mt+" MT":null].filter(Boolean).join(" · ");});
  } catch(error) { list.innerHTML='<div class="empty"></div>'; list.firstChild.textContent=error.message; }
}
$("search-button").addEventListener("click",loadRecords);
$("search").addEventListener("keydown",(e)=>{if(e.key==="Enter")loadRecords();});
$("record-type").addEventListener("change",loadRecords);
if ("serviceWorker" in navigator) window.addEventListener("load",()=>navigator.serviceWorker.register("./sw.js").catch(()=>{}));
if(token){setSignedIn({});refreshDashboard();loadRecords();}
