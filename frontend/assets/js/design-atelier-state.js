// Temporary, tab-scoped UI state; never used as authority for checkout/catalog facts.
const PREFIX = "lumiere_atelier_return:";
const TTL = 2 * 60 * 60 * 1000;
export const validReturnToken = token => typeof token === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(token);
const DRAFT_PREFIX = 'lumiere_atelier_draft:v1:';
const draftKey = (customerId, token) => `${DRAFT_PREFIX}${customerId}:${token}`;
export function readDraft(token, customerId, binding) {
  if (!validReturnToken(token)) return null;
  try {
    const value = JSON.parse(sessionStorage.getItem(draftKey(customerId, token)));
    if (!value || value.version !== 1 || value.token !== token || value.customerId !== customerId ||
        value.epoch !== localStorage.getItem('lumiere_checkout_epoch') || value.binding !== binding ||
        !value.brief || Array.isArray(value.brief) || Object.keys(value.brief).length > 100 ||
        !Object.values(value.brief).every(v => typeof v === 'string' && v.length <= 2000) ||
        (value.brief.category && !['1','2','3','4'].includes(value.brief.category)) ||
        (value.referenceId != null && (!Number.isInteger(value.referenceId) || value.referenceId <= 0)) ||
        (value.designId != null && !validReturnToken(value.designId)) ||
        (value.pending != null && (!validReturnToken(value.pending.key) || !['content_generate','image_generate','image_regenerate'].includes(value.pending.operation)))) return null;
    return value;
  } catch { return null; }
}
export function latestDraft(customerId, binding) {
  try { return readDraft(sessionStorage.getItem(`${DRAFT_PREFIX}latest:${customerId}`), customerId, binding); }
  catch { return null; }
}
export function writeDraft(token, customerId, binding, value) {
  try {
    sessionStorage.setItem(draftKey(customerId, token), JSON.stringify({...value, version:1, token,
      customerId, binding, epoch:localStorage.getItem('lumiere_checkout_epoch')}));
    if (Object.values(value.brief).some(v => v.trim()) || value.designId || value.pending)
      sessionStorage.setItem(`${DRAFT_PREFIX}latest:${customerId}`, token);
    return true;
  } catch { return false; }
}
export function draftURL(token) {
  const url = new URL(location.href);
  for (const key of ['atelier_new','atelier_return','design_id']) url.searchParams.delete(key);
  url.searchParams.set('atelier_draft', token); history.replaceState(null, '', url);
}
function validProduct(product) {
  if (!product || !Number.isInteger(product.id) || product.id <= 0 ||
      !Number.isInteger(product.categoryId) || !Number.isInteger(product.stock) || product.stock < 0 ||
      !Number.isFinite(product.price) || product.price < 0 ||
      !["name", "category", "material", "gem", "image"].every(key => typeof product[key] === "string" && product[key].length <= 1000) ||
      !["is_visible", "is_available", "requiresSelection"].every(key => typeof product[key] === "boolean")) return false;
  if (!product.image) return true;
  const url = new URL(product.image, location.href);
  const api = new URL(window.LUMIERE_API.base, location.href);
  return ["http:", "https:"].includes(url.protocol) && [location.origin, api.origin].includes(url.origin);
}
export function readAtelierState(token, customerId) {
  if (!validReturnToken(token)) return null;
  try {
    const data = JSON.parse(sessionStorage.getItem(PREFIX + token));
    if (!data || data.version !== 2 || data.engine !== 'atelier-hybrid-3.2B' || data.customerId !== customerId ||
        data.epoch !== localStorage.getItem("lumiere_checkout_epoch") || !Number.isFinite(data.savedAt) ||
        Date.now() - data.savedAt > TTL || data.savedAt > Date.now() ||
        !data.brief || !["1", "2", "3", "4"].includes(data.brief.category) ||
        Object.keys(data.brief).length > 60 || !Object.values(data.brief).every(value => typeof value === "string" && value.length <= 2000) ||
        !Array.isArray(data.products) || data.products.length > 5 || !data.products.every(validProduct) ||
        (data.reference && !validProduct(data.reference)) || !["catalog", "exclusive"].includes(data.tab) ||
        typeof data.status !== "string" || data.status.length > 1000) return null;
    return data;
  } catch { return null; }
}
export function writeAtelierState(token, data, customerId) {
  try {
    sessionStorage.setItem(PREFIX + token, JSON.stringify({...data, version: 2, customerId,
      epoch: localStorage.getItem("lumiere_checkout_epoch"), savedAt: Date.now()}));
    return true;
  } catch { return false; }
}
export function mountDetailReturn(content, customerId) {
  const token = new URLSearchParams(location.search).get("atelier_return");
  const saved = readAtelierState(token, customerId);
  const productId = Number(new URLSearchParams(location.search).get("id"));
  if (!saved || !saved.products.some(product => product.id === productId) || content.querySelector("#atelier-return")) return;
  const url = new URL("design-atelier.html", location.href); url.searchParams.set("atelier_return", token);
  if (validReturnToken(saved.draftToken)) url.searchParams.set('atelier_draft', saved.draftToken);
  const toolbar = document.createElement("div"), link = document.createElement("a");
  toolbar.className = "toolbar"; link.className = "button button-outline"; link.id = "atelier-return";
  link.href = url.href; link.textContent = "← Quay lại kết quả thiết kế";
  toolbar.append(link); content.prepend(toolbar);
}
