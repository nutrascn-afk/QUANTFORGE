(()=>{"use strict";
const $=s=>document.querySelector(s);
const main=$(".qf-main"),nav=$(".qf-nav");
if(!main||!nav||main.dataset.multipage==="1")return;
main.dataset.multipage="1";
const definitions=[
{id:"dashboard",label:"Dashboard",title:"Resumen ejecutivo"},
{id:"markets",label:"Mercados",title:"Mercados y análisis"},
{id:"portfolio",label:"Portfolio",title:"Cartera y posiciones"},
{id:"agents",label:"Agentes IA",title:"Agentes e inteligencia"},
{id:"risk",label:"Gestión de riesgo",title:"Riesgo y controles"},
{id:"research",label:"Research Lab",title:"Investigación cuantitativa"},
{id:"historical",label:"Backtest histórico",title:"Backtest histórico · 10 años"},
{id:"history",label:"Historial",title:"Historial de operaciones"},
{id:"reports",label:"Informes",title:"Informes y contexto"},
{id:"settings",label:"Configuración",title:"Sistema y configuración"}
];
const pages={};
definitions.forEach(d=>{const el=document.createElement("section");el.className="qf-page";el.id="page-"+d.id;el.dataset.page=d.id;el.hidden=d.id!=="dashboard";pages[d.id]=el;main.appendChild(el)});
const take=(node,page)=>{if(node&&pages[page])pages[page].appendChild(node)};
const takeSelector=(selector,page)=>take($(selector),page);
const topbar=$("#overview"),toolbar=$(".qf-toolbar"),ticker=$("#tickerStrip");
const kpis=$(".qf-kpis"),topGrid=$(".qf-grid-top"),markets=$("#markets"),agents=$("#agents"),risk=$("#risk");
take(kpis,"dashboard");
if(topGrid){const cards=[...topGrid.children];cards.forEach(card=>{if(card.querySelector("#livePortfolioChart"))take(card,"portfolio");else take(card,"dashboard")});topGrid.remove()}
take(markets,"markets");
take(agents,"agents");
take($("#ai-reviews"),"agents");
take(risk,"risk");
const positionCard=$("#openPositions")?.closest(".qf-card");take(positionCard,"risk");
const accountCard=$("#cash")?.closest(".qf-card");take(accountCard,"reports");
const activityCard=$("#activityLog")?.closest(".qf-card");take(activityCard,"history");
const scannerCard=$("#scan")?.closest(".qf-card");take(scannerCard,"research");
take($("#history"),"history");
take($("#research"),"research");
take($("#historicalResearch"),"historical");
take($("#settings"),"settings");
const footer=$(".qf-footer");take(footer,"settings");
[...main.querySelectorAll(".qf-bottom-grid,.qf-section-grid")].forEach(el=>{if(!el.children.length)el.remove()});
nav.innerHTML="";
definitions.forEach(d=>{const a=document.createElement("a");a.href="#"+d.id;a.dataset.page=d.id;a.innerHTML='<span class="nav-icon" aria-hidden="true">'+({dashboard:"⌂",markets:"▥",portfolio:"◈",agents:"▦",risk:"⬡",research:"⌬",historical:"⌁",history:"↶",reports:"▤",settings:"⚙"}[d.id])+'</span><span class="nav-label">'+d.label+'</span>';if(d.id==="agents"){const count=$("#agentNavCount");if(count){count.className="count";a.appendChild(count)}}nav.appendChild(a)});
const title=$(".qf-title"),subtitle=$(".qf-subtitle");
function activate(id,writeHash=true){if(!pages[id])id="dashboard";definitions.forEach(d=>{pages[d.id].hidden=d.id!==id;const a=nav.querySelector('[data-page="'+d.id+'"]');if(a){a.classList.toggle("active",d.id===id);if(d.id===id)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current")}});const d=definitions.find(x=>x.id===id);if(title)title.textContent=d.title;if(subtitle)subtitle.textContent="QUANTFORGE · "+d.label+" · PAPER TRADING";if(writeHash&&location.hash!=="#"+id)history.replaceState(null,"","#"+id);requestAnimationFrame(()=>window.dispatchEvent(new Event("resize")))}
nav.addEventListener("click",e=>{const a=e.target.closest("a[data-page]");if(!a)return;e.preventDefault();activate(a.dataset.page)});
window.addEventListener("hashchange",()=>activate(location.hash.slice(1),false));
activate(location.hash.slice(1)||"dashboard",false);
})();